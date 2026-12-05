"""Person 3: Single-job yt-dlp download runner with progress_hooks and .part support.

See `docs/backend-person-3-downloader.md` §4 for exact options and trim rules.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Callable

import yt_dlp
from yt_dlp.utils import download_range_func

from ..schemas import DownloadItem, SingleExtras, TrimSegment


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


def _quality_height(quality: str | None) -> int | None:
    """Extract the pixel height from a quality string like '1080p'."""
    if not quality:
        return None
    m = _QUALITY_RE.match(quality.strip())
    return int(m.group(1)) if m else None


def _format_selector(settings_mode: str, quality: str | None) -> str:
    """Build the yt-dlp ``-f`` format selector for the given mode/quality."""
    height = _quality_height(quality)
    h_clause = f'[height<={height}]' if height else ''
    if settings_mode == 'video+audio':
        return f'bestvideo{h_clause}+bestaudio/best{h_clause}'
    if settings_mode == 'video-only':
        return f'bestvideo{h_clause}'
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
        return min(100.0, (downloaded / total) * 100.0)
    direct = pct_obj.get('progress')
    if direct is not None:
        return min(100.0, max(0.0, float(direct)))
    return 0.0


def run_download(
    item: DownloadItem,
    extras: SingleExtras | None,
    temp_dir: Path,
    pause_event: threading.Event,
    cancel_event: threading.Event,
    on_progress: Callable[[DownloadItem], None],
) -> list[Path]:
    """Execute yt-dlp for one item, returning downloaded temp file path(s).

    Rules:
    - Sort & merge overlapping `extras.trim` segments before `download_ranges` + `force_keyframes_at_cuts`
    - Always enable `continuedl=True` so paused/failed jobs resume from `.part`
    - Check `pause_event` and `cancel_event` inside `progress_hooks`
    """
    temp_dir.mkdir(parents=True, exist_ok=True)

    # --- Trim: sort & merge overlapping segments ---------------------------
    trim_segments: list[TrimSegment] = []
    if extras and extras.trim:
        trim_segments = _merge_trim_segments(extras.trim)

    # --- yt-dlp options ------------------------------------------------------
    ydl_opts: dict = {
        'outtmpl': str(temp_dir / '%(id)s.%(ext)s'),
        'format': _format_selector(item.settings.mode, item.settings.quality),
        'continuedl': True,
        'quiet': True,
        'no_warnings': True,
        'noplaylist': True,
    }

    if trim_segments:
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
    current: DownloadItem = item

    def progress_hook(d: dict) -> None:
        nonlocal current
        if pause_event.is_set():
            raise DownloadPaused()
        if cancel_event.is_set():
            raise DownloadCancelled()

        status = d.get('status')
        if status == 'downloading':
            total_bytes = d.get('total_bytes') or d.get('total_bytes_estimate')
            current = current.model_copy(
                update={
                    'status': 'downloading',
                    'downloadedBytes': int(d.get('downloaded_bytes') or 0),
                    'totalBytes': int(total_bytes) if total_bytes else None,
                    'speedBps': int(d.get('speed') or 0) if d.get('speed') else None,
                    'etaSec': int(d.get('eta') or 0) if d.get('eta') is not None else None,
                    'progress': _progress(d),
                }
            )
            on_progress(current)
        elif status == 'finished':
            fname = d.get('filename')
            if fname:
                downloaded_files.append(fname)
            current = current.model_copy(update={'status': 'processing', 'progress': 100.0})
            on_progress(current)

    ydl_opts['progress_hooks'] = [progress_hook]

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([item.url])

    return [Path(p) for p in downloaded_files if p]
