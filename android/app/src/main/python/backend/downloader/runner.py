"""Person 3: Single-job yt-dlp download runner with progress_hooks and .part support.

See `docs/backend-person-3-downloader.md` §4 for exact options and trim rules.
"""

from __future__ import annotations

import functools
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Callable

import yt_dlp
from yt_dlp.utils import download_range_func

from ..extractor.ydl_options import build_ydl_opts
from ..schemas import AppSettings, DownloadItem, SingleExtras, TrimSegment


class DownloadPaused(Exception):
    """Raised inside ``progress_hook`` when ``pause_event`` is set.

    The caller (queue manager) catches this and persists ``status = 'paused'``
    while keeping the ``.part`` file on disk for later resume.
    """


class DownloadCancelled(Exception):
    """Raised inside ``progress_hook`` when ``cancel_event`` is set.

    The caller deletes ``.part`` files and persists ``status = 'failed'``.
    """


_QUALITY_RE = re.compile(r'^(\d+)')

VALID_COOKIE_BROWSERS = frozenset({
    'chrome',
    'firefox',
    'edge',
    'brave',
    'chromium',
    'opera',
    'vivaldi',
    'safari',
})

_INSTALLED_BROWSER_BINS: tuple[tuple[str, str], ...] = (
    ('firefox', 'firefox'),
    ('google-chrome', 'chrome'),
    ('google-chrome-stable', 'chrome'),
    ('brave-browser', 'brave'),
    ('brave', 'brave'),
    ('chromium', 'chromium'),
    ('chromium-browser', 'chromium'),
    ('microsoft-edge', 'edge'),
    ('opera', 'opera'),
    ('vivaldi', 'vivaldi'),
)


def detect_browser_from_headers(
    client_browser: str | None,
    user_agent: str | None,
) -> str | None:
    """Resolve a yt-dlp browser name from X-Client-Browser or User-Agent headers."""
    if client_browser:
        cleaned = client_browser.strip().lower()
        if cleaned in VALID_COOKIE_BROWSERS:
            return cleaned
    if not user_agent:
        return None
    ua = user_agent.lower()
    if 'firefox/' in ua:
        return 'firefox'
    if 'edg/' in ua or 'edge/' in ua:
        return 'edge'
    if 'opr/' in ua or 'opera/' in ua:
        return 'opera'
    if 'vivaldi/' in ua:
        return 'vivaldi'
    if 'brave' in ua:
        return 'brave'
    if 'chromium/' in ua:
        return 'chromium'
    if 'chrome/' in ua or 'crios/' in ua:
        return 'chrome'
    if 'safari/' in ua:
        return 'safari'
    return None


@functools.lru_cache(maxsize=1)
def _detect_installed_browser() -> str | None:
    """Fallback browser detection from binaries available on PATH (cached)."""
    for binary, name in _INSTALLED_BROWSER_BINS:
        if shutil.which(binary):
            return name
    return None


def _resolve_cookies_browser(setting: str | None, detected_browser: str | None) -> str | None:
    """Resolve AppSettings.cookiesBrowser ('auto', 'none', or explicit) to a yt-dlp browser."""
    if not setting or setting == 'none':
        return None
    if setting == 'auto':
        return detected_browser or _detect_installed_browser()
    return setting if setting in VALID_COOKIE_BROWSERS else None


def _quality_height(quality: str | None) -> int | None:
    """Extract the pixel height from a quality string like '1080p'."""
    if not quality:
        return None
    m = _QUALITY_RE.match(quality.strip())
    return int(m.group(1)) if m else None


def _format_selector(settings_mode: str, quality: str | None) -> str:
    """Build the yt-dlp ``-f`` format selector for the given mode/quality."""
    height = _quality_height(quality)
    is_android = os.environ.get('DOWN4MORE_SHELL') == 'android'
    if is_android:
        if settings_mode == 'video+audio':
            if height:
                return (
                    f'bestvideo[height<={height}][vcodec!^=av01]+bestaudio/'
                    f'bestvideo[height<={height}]+bestaudio/'
                    f'best[height<={height}]/worstvideo+bestaudio/worst'
                )
            return 'bestvideo[vcodec!^=av01]+bestaudio/bestvideo+bestaudio/best'
        if settings_mode == 'video-only':
            if height:
                return f'bestvideo[height<={height}][vcodec!^=av01]/bestvideo[height<={height}]/worstvideo'
            return 'bestvideo[vcodec!^=av01]/bestvideo'
        return 'bestaudio/best'

    if settings_mode == 'video+audio':
        if height:
            return f'bestvideo[height<={height}]+bestaudio/best[height<={height}]/worstvideo+bestaudio/worst'
        return 'bestvideo+bestaudio/best'
    if settings_mode == 'video-only':
        if height:
            return f'bestvideo[height<={height}]/worstvideo'
        return 'bestvideo'
    # audio-only
    return 'bestaudio/best'


def _merge_trim_segments(segments: list[TrimSegment]) -> list[TrimSegment]:
    """Sort ``trim[]`` by ``startSec`` and merge overlapping intervals."""
    if not segments:
        return []
    ordered = sorted(segments, key=lambda s: s.startSec)
    merged: list[TrimSegment] = [ordered[0]]
    for seg in ordered[1:]:
        last = merged[-1]
        if seg.startSec <= last.endSec:
            merged[-1] = TrimSegment(
                startSec=last.startSec,
                endSec=max(last.endSec, seg.endSec),
            )
        else:
            merged.append(seg)
    return merged


def _progress(pct_obj: dict) -> float:
    """Compute a 0..100 progress value from a yt-dlp progress hook dict."""
    downloaded = pct_obj.get('downloaded_bytes') or 0
    total = pct_obj.get('total_bytes') or pct_obj.get('total_bytes_estimate') or 0
    if total > 0:
        return round(min(100.0, (downloaded / total) * 100.0), 2)
    direct = pct_obj.get('progress')
    if direct is not None:
        return round(min(100.0, max(0.0, float(direct))), 2)
    return 0.0


def run_download(
    item: DownloadItem,
    extras: SingleExtras | None,
    settings: AppSettings,
    temp_dir: Path,
    pause_event: threading.Event,
    cancel_event: threading.Event,
    on_progress: Callable[[DownloadItem], None],
    detected_browser: str | None = None,
) -> list[Path]:
    """Execute yt-dlp for one item, returning downloaded temp file path(s).

    Rules:
    - Sort & merge overlapping `extras.trim` segments before `download_ranges` + `force_keyframes_at_cuts`
    - Always enable `continuedl=True` so paused/failed jobs resume from `.part`
    - Check `pause_event` and `cancel_event` inside `progress_hooks`
    - Apply `speedLimitKbps` as `ratelimit = speedLimitKbps * 1024`
    - Apply `cookiesBrowser` v2 hook (`cookiesfrombrowser`) when not `'none'`
    - Retry transient / HTTP 429 errors with exponential backoff up to `autoRetries`
    """
    temp_dir.mkdir(parents=True, exist_ok=True)

    # --- Trim: sort & merge overlapping segments ---------------------------
    trim_segments: list[TrimSegment] = []
    if extras and extras.trim:
        trim_segments = _merge_trim_segments(extras.trim)

    # --- yt-dlp options ------------------------------------------------------
    outtmpl = (
        str(temp_dir / '%(id)s_%(section_start)s_%(section_end)s.%(ext)s')
        if trim_segments
        else str(temp_dir / '%(id)s.%(ext)s')
    )
    cookies_browser = _resolve_cookies_browser(settings.cookiesBrowser, detected_browser)
    ydl_opts: dict = build_ydl_opts(
        cookies_from_browser=cookies_browser,
        extra={
            'outtmpl': outtmpl,
            'format': _format_selector(item.settings.mode, item.settings.quality),
            'continuedl': True,
            'noplaylist': True,
            'concurrent_fragment_downloads': 4,
            'http_chunk_size': 10_485_760,
            'buffersize': 65_536,
        },
    )

    # Rate limit: speedLimitKbps (kbps) -> ratelimit (bytes/sec)
    if settings.speedLimitKbps is not None and settings.speedLimitKbps > 0:
        ydl_opts['ratelimit'] = settings.speedLimitKbps * 1024

    if trim_segments and os.environ.get('DOWN4MORE_SHELL') != 'android':
        ranges = [(s.startSec, s.endSec) for s in trim_segments]
        ydl_opts['download_ranges'] = download_range_func(None, ranges)
        ydl_opts['force_keyframes_at_cuts'] = True

    # Captions: exact lang+auto resolved upstream by resolver.py; here we just
    # instruct yt-dlp to write the selected track(s).
    if item.settings.captions.enabled and item.settings.captions.lang:
        auto = bool(item.settings.captions.auto)
        ydl_opts['writesubtitles'] = not auto
        ydl_opts['writeautomaticsub'] = auto
        ydl_opts['subtitleslangs'] = [item.settings.captions.lang]
        ydl_opts['subtitlesformat'] = 'srt/vtt/best'

    # Audio-only: extract audio with ffmpeg after download.
    if item.settings.mode == 'audio-only':
        ydl_opts['postprocessors'] = [
            {
                'key': 'FFmpegExtractAudio',
                'preferredcodec': item.settings.format or 'mp3',
                'preferredquality': str(item.settings.bitrate or 192),
            }
        ]

    downloaded_files: list[str] = []
    postprocessed_files: list[str] = []
    current: DownloadItem = item
    completed_bytes = 0
    active_file: str | None = None
    active_downloaded = 0
    active_total = 0
    expected_streams = 1
    last_hook_at = [0.0]

    def _overall_totals(d: dict) -> tuple[int, int]:
        info = d.get('info_dict') or {}
        req_formats = info.get('requested_formats')
        fmt_sum = 0
        if isinstance(req_formats, list) and req_formats:
            sizes = [int(f.get('filesize') or f.get('filesize_approx') or 0) for f in req_formats]
            if all(s > 0 for s in sizes):
                fmt_sum = sum(sizes)
        base_total = fmt_sum or max(item.totalBytes or 0, completed_bytes + active_total)
        if trim_segments and item.durationSec and item.durationSec > 0 and base_total > 0:
            trim_dur = sum(max(0.0, s.endSec - s.startSec) for s in trim_segments)
            ratio = min(1.0, max(0.01, trim_dur / item.durationSec))
            base_total = max(completed_bytes + active_downloaded, int(base_total * ratio))
        overall_dl = completed_bytes + active_downloaded
        return overall_dl, base_total

    def progress_hook(d: dict) -> None:
        nonlocal current, completed_bytes, active_file, active_downloaded, active_total, expected_streams
        if pause_event.is_set():
            raise DownloadPaused()
        if cancel_event.is_set():
            raise DownloadCancelled()

        fname = d.get('filename')
        info = d.get('info_dict') or {}
        req_formats = info.get('requested_formats')
        if isinstance(req_formats, list) and len(req_formats) > expected_streams:
            expected_streams = len(req_formats)

        if fname and fname != active_file:
            if active_file is not None:
                completed_bytes += max(active_downloaded, active_total)
            active_file = fname
            active_downloaded = 0
            active_total = 0

        status = d.get('status')
        if status == 'downloading':
            last_hook_at[0] = time.monotonic()
            stream_total = int(d.get('total_bytes') or d.get('total_bytes_estimate') or 0)
            stream_dl = int(d.get('downloaded_bytes') or 0)
            active_downloaded = max(active_downloaded, stream_dl)
            if stream_total > 0:
                active_total = stream_total

            overall_dl, overall_total = _overall_totals(d)
            pct = (
                round(min(100.0, (overall_dl / overall_total) * 100.0), 2)
                if overall_total > 0
                else _progress(d)
            )
            speed = int(d.get('speed') or 0) if d.get('speed') else None
            if speed and overall_total > overall_dl:
                eta = int((overall_total - overall_dl) / speed)
            else:
                eta = int(d.get('eta') or 0) if d.get('eta') is not None else None

            current = current.model_copy(
                update={
                    'status': 'downloading',
                    'downloadedBytes': overall_dl,
                    'totalBytes': overall_total if overall_total > 0 else None,
                    'speedBps': speed,
                    'etaSec': eta,
                    'progress': pct,
                }
            )
            on_progress(current)
        elif status == 'finished':
            stream_total = int(d.get('total_bytes') or d.get('total_bytes_estimate') or 0)
            stream_dl = int(d.get('downloaded_bytes') or stream_total or 0)
            active_downloaded = max(active_downloaded, stream_dl)
            if stream_total > 0:
                active_total = stream_total
            if fname and fname not in downloaded_files:
                downloaded_files.append(fname)

            # Stay in 'downloading' until postprocessor_hook('started') or process_media
            # so switching between video and audio streams never flickers to 'processing'.
            overall_dl, overall_total = _overall_totals(d)
            pct = (
                round(min(100.0, (overall_dl / overall_total) * 100.0), 2)
                if overall_total > 0
                else current.progress
            )
            current = current.model_copy(
                update={
                    'status': 'downloading',
                    'downloadedBytes': overall_dl,
                    'totalBytes': overall_total if overall_total > 0 else current.totalBytes,
                    'progress': pct,
                }
            )
            on_progress(current)

    def postprocessor_hook(d: dict) -> None:
        nonlocal current
        st = d.get('status')
        if st == 'started':
            if len(trim_segments) <= 1:
                current = current.model_copy(update={'status': 'processing', 'progress': 100.0})
                on_progress(current)
            return
        if st != 'finished':
            return
        info = d.get('info_dict') or {}
        fpath = info.get('filepath') or d.get('filepath')
        if fpath and fpath not in postprocessed_files:
            postprocessed_files.append(fpath)

    ydl_opts['progress_hooks'] = [progress_hook]
    ydl_opts['postprocessor_hooks'] = [postprocessor_hook]

    stop_poll = threading.Event()
    poll_thread: threading.Thread | None = None
    if trim_segments:
        est_total = item.totalBytes or 0
        if est_total > 0 and item.durationSec and item.durationSec > 0:
            trim_dur = sum(max(0.0, s.endSec - s.startSec) for s in trim_segments)
            ratio = min(1.0, max(0.01, trim_dur / item.durationSec))
            est_total = max(1, int(est_total * ratio))

        def _poll_trim_progress() -> None:
            prev_bytes = 0
            prev_ts = time.monotonic()
            while not stop_poll.wait(0.5):
                if pause_event.is_set() or cancel_event.is_set():
                    break
                now = time.monotonic()
                if now - last_hook_at[0] < 1.0:
                    continue
                try:
                    total_written = sum(
                        p.stat().st_size for p in temp_dir.iterdir() if p.is_file()
                    )
                except OSError:
                    continue
                if total_written <= prev_bytes:
                    continue
                dt = max(0.1, now - prev_ts)
                speed = int((total_written - prev_bytes) / dt)
                prev_bytes = total_written
                prev_ts = now
                pct = (
                    round(min(99.0, (total_written / est_total) * 100.0), 2)
                    if est_total > 0
                    else 0.0
                )
                eta = (
                    int((est_total - total_written) / speed)
                    if speed > 0 and est_total > total_written
                    else None
                )
                on_progress(
                    current.model_copy(
                        update={
                            'status': 'downloading',
                            'downloadedBytes': total_written,
                            'totalBytes': est_total if est_total > 0 else current.totalBytes,
                            'speedBps': speed,
                            'etaSec': eta,
                            'progress': pct,
                        }
                    )
                )

        poll_thread = threading.Thread(target=_poll_trim_progress, daemon=True)
        poll_thread.start()

    # Retry loop with exponential backoff for transient / HTTP 429 errors.
    max_retries = settings.autoRetries if settings.autoRetries is not None else 0
    attempt = 0
    try:
        while True:
            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    ydl.download([item.url])
                break
            except (FileNotFoundError, PermissionError) as exc:
                if settings.cookiesBrowser == 'auto' and 'cookiesfrombrowser' in ydl_opts:
                    ydl_opts.pop('cookiesfrombrowser', None)
                    continue
                raise
            except yt_dlp.utils.DownloadError as exc:
                err_lower = str(exc).lower()
                if (
                    settings.cookiesBrowser == 'auto'
                    and 'cookiesfrombrowser' in ydl_opts
                    and 'cookie' in err_lower
                ):
                    ydl_opts.pop('cookiesfrombrowser', None)
                    continue
                if (
                    'subtitle' in err_lower
                    and (ydl_opts.get('writesubtitles') or ydl_opts.get('writeautomaticsub'))
                ):
                    ydl_opts.pop('writesubtitles', None)
                    ydl_opts.pop('writeautomaticsub', None)
                    ydl_opts.pop('subtitleslangs', None)
                    ydl_opts.pop('subtitlesformat', None)
                    continue
                if attempt >= max_retries:
                    raise
                # Only retry on transient / 429-like errors; re-raise others.
                msg = str(exc).lower()
                is_transient = (
                    '429' in msg
                    or 'temporary' in msg
                    or 'timeout' in msg
                    or 'network' in msg
                    or 'http error 429' in msg
                    or 'too many requests' in msg
                )
                if not is_transient:
                    raise
                attempt += 1
                backoff = min(30, 2 ** attempt)
                time.sleep(backoff)
    finally:
        stop_poll.set()
        if poll_thread is not None:
            poll_thread.join(timeout=1.0)

    existing_post = [Path(p) for p in postprocessed_files if p and Path(p).exists()]
    if existing_post:
        return existing_post
    existing_dl = [Path(p) for p in downloaded_files if p and Path(p).exists()]
    if existing_dl:
        return existing_dl
    return [Path(p) for p in downloaded_files if p]
