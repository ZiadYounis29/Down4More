"""Person 2: yt-dlp extraction & background playlist enrichment service.

Implements `backend.schemas.ExtractorService`.
See `docs/backend-person-2-extractor.md` for full edge-case requirements.
"""

from __future__ import annotations

import asyncio
from collections import deque
import threading
import time
from typing import Any, AsyncIterator

import httpx
import yt_dlp

from ..schemas import (
    CaptionTrack,
    DownloadOptionsCatalog,
    EnrichmentPatch,
    FetchFailure,
    FetchResult,
    MediaItem,
)
from .ydl_options import build_ydl_opts

DEFAULT_QUALITIES = ['2160p', '1440p', '1080p', '720p', '480p', '360p', '240p', '144p']
VIDEO_FORMATS = ['mp4', 'mkv', 'webm']
AUDIO_FORMATS = ['mp3', 'm4a', 'opus', 'wav']
STANDARD_BITRATES = [96, 128, 160, 192, 256, 320]

_LANG_NAMES: dict[str, str] = {
    'ar': 'Arabic',
    'de': 'German',
    'en': 'English',
    'es': 'Spanish',
    'fr': 'French',
    'hi': 'Hindi',
    'it': 'Italian',
    'ja': 'Japanese',
    'ko': 'Korean',
    'pt': 'Portuguese',
    'ru': 'Russian',
    'tr': 'Turkish',
    'zh': 'Chinese',
}

_TRANSIENT_MARKERS = (
    '429',
    'too many requests',
    'timed out',
    'timeout',
    'temporarily unavailable',
    'connection reset',
    'http error 5',
    'remote end closed',
)


class _LiveStreamError(Exception):
    """Raised when a URL resolves to a live or upcoming stream."""


def default_playlist_catalog(captions: list[CaptionTrack] | None = None) -> DownloadOptionsCatalog:
    """Return the default catalog used for flat-extracted playlists."""
    return DownloadOptionsCatalog(
        qualities=list(DEFAULT_QUALITIES),
        videoFormats=list(VIDEO_FORMATS),
        audioFormats=list(AUDIO_FORMATS),
        bitrates=list(STANDARD_BITRATES),
        captions=captions if captions is not None else [],
    )


def _estimate_size(fmt: dict[str, Any], duration_sec: float | None, fallback_kbps: float | None = None) -> int | None:
    """Estimate stream byte size from filesize, filesize_approx, or bitrate * duration."""
    size = fmt.get('filesize') or fmt.get('filesize_approx')
    if isinstance(size, (int, float)) and size > 0:
        return int(size)
    rate = fmt.get('tbr') or fallback_kbps
    if isinstance(rate, (int, float)) and rate > 0 and duration_sec and duration_sec > 0:
        return int((rate * 1000 / 8) * duration_sec)
    return None


def _extract_captions(info: dict[str, Any]) -> list[CaptionTrack]:
    """Extract deduplicated CaptionTrack list, placing manual tracks before auto.

    Within automatic captions, prioritize original spoken-language tracks
    (``*-orig`` or matching ``info['language']``) before auto-translated ones,
    since YouTube heavily rate-limits auto-translated subtitle endpoints.
    """
    tracks: list[CaptionTrack] = []
    seen: set[tuple[str, bool]] = set()
    video_lang = str(info.get('language') or '').strip().lower()
    video_lang_base = video_lang.split('-')[0] if video_lang else ''

    for auto, key in ((False, 'subtitles'), (True, 'automatic_captions')):
        raw_map = info.get(key) or {}
        if not isinstance(raw_map, dict):
            continue
        items = list(raw_map.items())
        if auto:
            def _auto_priority(entry: tuple[str, Any]) -> tuple[int, str]:
                lang_code = str(entry[0] or '').lower()
                base = lang_code.split('-')[0]
                if lang_code.endswith('-orig'):
                    return (0, lang_code)
                if video_lang and lang_code == video_lang:
                    return (1, lang_code)
                if video_lang_base and base == video_lang_base:
                    return (2, lang_code)
                return (3, lang_code)

            items.sort(key=_auto_priority)

        for lang, variants in items:
            if not lang or lang == 'live_chat':
                continue
            pair = (lang, auto)
            if pair in seen:
                continue
            seen.add(pair)
            label = None
            if isinstance(variants, list) and variants and isinstance(variants[0], dict):
                label = variants[0].get('name')
            if not label:
                base_lang = lang.split('-')[0].lower()
                label = _LANG_NAMES.get(lang.lower()) or _LANG_NAMES.get(base_lang) or lang
            tracks.append(CaptionTrack(lang=lang, label=str(label), auto=auto))
    return tracks


def _compute_aspect_ratio(info: dict[str, Any]) -> float | None:
    width = info.get('width')
    height = info.get('height')
    if isinstance(width, (int, float)) and isinstance(height, (int, float)) and width > 0 and height > 0:
        return round(float(width) / float(height), 4)
    ratio = info.get('aspect_ratio')
    if isinstance(ratio, (int, float)) and ratio > 0:
        return round(float(ratio), 4)
    return None


def _is_live_stream(info: dict[str, Any]) -> bool:
    return bool(info.get('is_live')) or info.get('live_status') in ('is_live', 'is_upcoming')


def _is_transient_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(marker in msg for marker in _TRANSIENT_MARKERS)


def _clean_error_reason(exc: Exception) -> str:
    if isinstance(exc, _LiveStreamError):
        return 'Live streams are not supported'
    msg = str(exc).strip()
    lower = msg.lower()
    if any(k in lower for k in ('private video', 'sign in', 'age', 'members-only', 'login required')):
        return 'Private or age-restricted video'
    if '429' in lower or 'too many requests' in lower:
        return 'Rate limited by source (HTTP 429)'
    if 'timed out' in lower or 'timeout' in lower:
        return 'Request timed out'
    first_line = msg.splitlines()[0] if msg else 'Failed to extract metadata'
    if first_line.startswith('ERROR:'):
        first_line = first_line[len('ERROR:'):].strip()
    return first_line[:160] or 'Failed to extract metadata'


def _pick_thumbnail(info: dict[str, Any]) -> str | None:
    if info.get('thumbnail'):
        return str(info['thumbnail'])
    thumbs = info.get('thumbnails')
    if isinstance(thumbs, list) and thumbs:
        last = thumbs[-1]
        if isinstance(last, dict) and last.get('url'):
            return str(last['url'])
    return None


def _resolve_entry_url(entry: dict[str, Any]) -> str | None:
    for key in ('webpage_url', 'original_url', 'url'):
        val = entry.get(key)
        if isinstance(val, str) and val.startswith(('http://', 'https://')):
            return val
    vid = entry.get('id')
    if vid:
        return f'https://www.youtube.com/watch?v={vid}'
    return None


def parse_video_info(info: dict[str, Any]) -> tuple[MediaItem, DownloadOptionsCatalog]:
    """Parse a full yt-dlp info dict into ``(MediaItem, DownloadOptionsCatalog)``."""
    if _is_live_stream(info):
        raise _LiveStreamError('Live streams are not supported')

    duration = info.get('duration')
    duration_sec = float(duration) if isinstance(duration, (int, float)) and duration > 0 else None
    formats = info.get('formats') or []

    # 1. Video qualities & videoSizes (grouped by height descending).
    by_height: dict[int, dict[str, Any]] = {}
    for fmt in formats:
        if not isinstance(fmt, dict):
            continue
        if fmt.get('vcodec') in (None, 'none'):
            continue
        height = fmt.get('height')
        if not isinstance(height, (int, float)) or height <= 0:
            continue
        h = int(height)
        prev = by_height.get(h)
        # Prefer streams with an actual filesize/filesize_approx over manifest-only
        # streams (e.g. HLS) whose tbr is often inflated, then mp4 and higher tbr.
        has_exact_size = bool(fmt.get('filesize') or fmt.get('filesize_approx'))
        score = (
            1 if has_exact_size else 0,
            1 if fmt.get('ext') == 'mp4' else 0,
            float(fmt.get('tbr') or 0),
        )
        prev_score = (
            (
                1 if (prev.get('filesize') or prev.get('filesize_approx')) else 0,
                1 if prev.get('ext') == 'mp4' else 0,
                float(prev.get('tbr') or 0),
            )
            if prev is not None
            else (-1, -1, -1.0)
        )
        if score > prev_score:
            by_height[h] = fmt

    sorted_heights = sorted(by_height.keys(), reverse=True)
    qualities = [f'{h}p' for h in sorted_heights] or list(DEFAULT_QUALITIES)
    video_sizes: dict[str, int] = {}
    for h in sorted_heights:
        est = _estimate_size(by_height[h], duration_sec)
        if est is not None:
            video_sizes[f'{h}p'] = est

    # 2. Audio bitrates & audioSizes.
    audio_streams = [
        fmt for fmt in formats
        if isinstance(fmt, dict) and fmt.get('acodec') not in (None, 'none') and fmt.get('vcodec') in (None, 'none')
    ]
    audio_sizes: dict[int, int] = {}
    for bitrate in STANDARD_BITRATES:
        best_audio = None
        if audio_streams:
            best_audio = min(
                audio_streams,
                key=lambda f: (
                    0 if (f.get('filesize') or f.get('filesize_approx')) else 1,
                    abs(float(f.get('abr') or f.get('tbr') or bitrate) - bitrate),
                ),
            )
        if best_audio is not None:
            est = _estimate_size(best_audio, duration_sec, fallback_kbps=bitrate)
        elif duration_sec is not None:
            est = int((bitrate * 1000 / 8) * duration_sec)
        else:
            est = None
        if est is not None:
            audio_sizes[bitrate] = est

    # 3. Captions & aspect ratio.
    captions = _extract_captions(info)
    aspect_ratio = _compute_aspect_ratio(info)

    # 4. Baseline sizeBytes (prefer 1080p + 192kbps, else nearest available).
    v_size: int | None = None
    if video_sizes:
        v_size = video_sizes.get('1080p') or next(iter(video_sizes.values()))
    a_size: int | None = None
    if audio_sizes:
        a_size = audio_sizes.get(192) or next(iter(audio_sizes.values()))
    if v_size is not None and a_size is not None:
        size_bytes: int | None = v_size + a_size
    elif v_size is not None:
        size_bytes = v_size
    else:
        size_bytes = a_size

    catalog = DownloadOptionsCatalog(
        qualities=qualities,
        videoFormats=list(VIDEO_FORMATS),
        audioFormats=list(AUDIO_FORMATS),
        bitrates=list(STANDARD_BITRATES),
        captions=captions,
    )

    url = _resolve_entry_url(info) or ''
    item_id = str(info.get('id') or url)
    item = MediaItem(
        id=item_id,
        url=url,
        title=str(info.get('title') or 'Untitled'),
        thumbnailUrl=_pick_thumbnail(info),
        durationSec=duration_sec,
        channelName=info.get('channel') or info.get('uploader'),
        sizeBytes=size_bytes,
        videoSizes=video_sizes or None,
        audioSizes=audio_sizes or None,
        aspectRatio=aspect_ratio,
        catalog=catalog,
    )
    return item, catalog


class YtDlpExtractorService:
    """Extracts video/playlist metadata, stream sizes, aspectRatio, and captions."""

    def __init__(
        self,
        *,
        cache_ttl_sec: float = 600.0,
        max_workers: int = 3,
        auto_retries: int = 3,
        backoff_base_sec: float = 1.0,
        cookies_from_browser: str | None = None,
    ) -> None:
        self._cache_ttl_sec = cache_ttl_sec
        self._max_workers = max(1, min(max_workers, 3))
        self._auto_retries = max(0, auto_retries)
        self._backoff_base_sec = max(0.0, backoff_base_sec)
        self._cookies_from_browser = cookies_from_browser

        self._lock = threading.RLock()
        self._cache: dict[str, tuple[float, MediaItem, DownloadOptionsCatalog]] = {}
        self._preview_cache: dict[str, tuple[float, str, dict[str, str]]] = {}

        # Background enrichment pool state.
        self._pending: deque[tuple[str, str]] = deque()
        self._active_count = 0
        self._workers: list[threading.Thread] = []
        self._patches: list[EnrichmentPatch] = []
        self._subscribers: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue[EnrichmentPatch | None]]] = set()

    # ------------------------------------------------------------------ cache

    def _get_cached(self, url: str) -> tuple[MediaItem, DownloadOptionsCatalog] | None:
        with self._lock:
            entry = self._cache.get(url)
            if entry is None:
                return None
            expires_at, item, catalog = entry
            if time.monotonic() > expires_at:
                del self._cache[url]
                return None
            return item.model_copy(deep=True), catalog.model_copy(deep=True)

    def _put_cached(self, url: str, item: MediaItem, catalog: DownloadOptionsCatalog) -> None:
        with self._lock:
            self._cache[url] = (
                time.monotonic() + self._cache_ttl_sec,
                item.model_copy(deep=True),
                catalog.model_copy(deep=True),
            )

    @staticmethod
    def _select_preview_stream(
        info: dict[str, Any],
        *,
        require_audio: bool = False,
        video_only_fallback: bool = False,
    ) -> tuple[str, dict[str, str]]:
        """Pick the lowest-bandwidth muxed (or video) stream from an extracted info dict.

        YouTube sometimes only exposes adaptive video/audio formats to the default
        player client.  A video-only preview plays silently, so callers can require
        a muxed stream and retry extraction with a client that still provides one.
        """
        if _is_live_stream(info):
            raise _LiveStreamError('Live streams are not supported')

        formats = [f for f in (info.get('formats') or []) if isinstance(f, dict) and f.get('url')]
        muxed = [
            f for f in formats
            if f.get('vcodec') not in (None, 'none') and f.get('acodec') not in (None, 'none')
        ]
        video_only = [f for f in formats if f.get('vcodec') not in (None, 'none')]
        if video_only_fallback:
            candidates = video_only
        else:
            candidates = muxed if require_audio else (muxed or video_only)
        if not candidates:
            reason = 'No preview stream with audio found' if require_audio else 'No playable preview stream found'
            raise yt_dlp.utils.DownloadError(reason)

        best = min(
            candidates,
            key=lambda f: (
                0 if f.get('protocol') in (None, 'https', 'http') else 1,
                0 if f.get('ext') == 'mp4' else 1,
                int(f.get('height') or 9999),
                float(f.get('tbr') or 99999.0),
            ),
        )
        stream_url = str(best['url'])
        headers = {
            str(k): str(v)
            for k, v in (best.get('http_headers') or info.get('http_headers') or {}).items()
        }
        return stream_url, headers

    def _cache_preview_from_info(self, url: str, info: dict[str, Any]) -> tuple[str, dict[str, str]] | None:
        """Best-effort populate ``_preview_cache`` from an already-extracted info dict."""
        try:
            # Never poison the preview cache with a silent video-only stream.
            stream_url, headers = self._select_preview_stream(info, require_audio=True)
        except Exception:
            return None
        with self._lock:
            if len(self._preview_cache) > 256:
                now = time.monotonic()
                self._preview_cache = {k: v for k, v in self._preview_cache.items() if now <= v[0]}
            self._preview_cache[url] = (time.monotonic() + self._cache_ttl_sec, stream_url, headers)
        return stream_url, dict(headers)

    @staticmethod
    def _is_stream_forbidden(stream_url: str, headers: dict[str, str]) -> bool:
        """Return True only if an upstream Range probe explicitly returns 403 or 410."""
        req_headers = {**headers, 'Range': 'bytes=0-0'}
        try:
            with httpx.Client(follow_redirects=True, timeout=5.0) as client:
                with client.stream('GET', stream_url, headers=req_headers) as resp:
                    return resp.status_code in (403, 410)
        except httpx.HTTPError:
            return False

    def resolve_preview_stream(self, url: str, *, refresh: bool = False) -> tuple[str, dict[str, str]]:
        """Return ``(stream_url, http_headers)`` for the lowest-bandwidth playable preview."""
        with self._lock:
            if refresh:
                self._preview_cache.pop(url, None)
            else:
                cached = self._preview_cache.get(url)
                if cached is not None and time.monotonic() <= cached[0]:
                    return cached[1], dict(cached[2])

        info = self._extract_raw(url, extract_flat=False)
        stream_url: str | None = None
        headers: dict[str, str] = {}

        try:
            cand_url, cand_headers = self._select_preview_stream(info, require_audio=True)
            if not self._is_stream_forbidden(cand_url, cand_headers):
                stream_url, headers = cand_url, cand_headers
        except yt_dlp.utils.DownloadError:
            pass

        if stream_url is None:
            # Default YouTube clients sometimes return only adaptive formats or a
            # 403-gated muxed URL.  Try android/android_vr for a working muxed stream
            # first; if those also fail or 403, fall back to a playable video-only
            # stream rather than returning 403 and breaking the preview player.
            try:
                fallback_info = self._extract_raw(url, extract_flat=False, preview_audio=True)
                cand_url, cand_headers = self._select_preview_stream(
                    fallback_info, require_audio=True
                )
                if not self._is_stream_forbidden(cand_url, cand_headers):
                    stream_url, headers = cand_url, cand_headers
            except Exception:
                pass

        if stream_url is None:
            stream_url, headers = self._select_preview_stream(info, video_only_fallback=True)
        with self._lock:
            if len(self._preview_cache) > 256:
                now = time.monotonic()
                self._preview_cache = {k: v for k, v in self._preview_cache.items() if now <= v[0]}
            self._preview_cache[url] = (time.monotonic() + self._cache_ttl_sec, stream_url, headers)
        return stream_url, dict(headers)

    # ----------------------------------------------------------------- yt-dlp

    def _extract_raw(
        self,
        url: str,
        *,
        extract_flat: str | bool = False,
        preview_audio: bool = False,
    ) -> dict[str, Any]:
        extra = None
        if preview_audio:
            extra = {'extractor_args': {'youtube': {'player_client': ['android', 'android_vr']}}}
        opts = build_ydl_opts(
            extract_flat=extract_flat,
            cookies_from_browser=self._cookies_from_browser,
            extra=extra,
        )
        last_exc: Exception | None = None
        for attempt in range(self._auto_retries + 1):
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                if not isinstance(info, dict):
                    raise yt_dlp.utils.DownloadError('No metadata returned')
                return info
            except Exception as exc:
                last_exc = exc
                if attempt < self._auto_retries and _is_transient_error(exc):
                    delay = self._backoff_base_sec * (2 ** attempt)
                    if delay > 0:
                        time.sleep(delay)
                    continue
                raise
        assert last_exc is not None
        raise last_exc

    # ------------------------------------------------------------- fetch_info

    def fetch_info(self, urls: list[str]) -> FetchResult:
        """Extract single/playlist/batch FetchResult via yt-dlp."""
        items: list[MediaItem] = []
        failed: list[FetchFailure] = []
        any_playlist = False
        playlist_title: str | None = None
        pending_enrich: list[tuple[str, str]] = []
        all_captions: dict[tuple[str, bool], CaptionTrack] = {}
        first_single_catalog: DownloadOptionsCatalog | None = None

        for url in urls:
            cached = self._get_cached(url)
            if cached is not None:
                c_item, c_cat = cached
                items.append(c_item)
                if first_single_catalog is None:
                    first_single_catalog = c_cat
                for cap in c_cat.captions or []:
                    all_captions.setdefault((cap.lang, cap.auto), cap)
                continue

            try:
                info = self._extract_raw(url, extract_flat='in_playlist')
            except Exception as exc:
                failed.append(FetchFailure(url=url, reason=_clean_error_reason(exc)))
                continue

            entries = info.get('entries')
            if entries is not None:
                any_playlist = True
                if len(urls) == 1 and info.get('title'):
                    playlist_title = str(info['title'])
                for entry in entries:
                    if not isinstance(entry, dict):
                        continue
                    if _is_live_stream(entry):
                        entry_url = _resolve_entry_url(entry) or url
                        failed.append(FetchFailure(url=entry_url, reason='Live streams are not supported'))
                        continue
                    entry_url = _resolve_entry_url(entry)
                    if not entry_url:
                        continue
                    entry_id = str(entry.get('id') or entry_url)
                    dur = entry.get('duration')
                    duration_sec = float(dur) if isinstance(dur, (int, float)) and dur > 0 else None
                    media = MediaItem(
                        id=entry_id,
                        url=entry_url,
                        title=str(entry.get('title') or 'Untitled'),
                        thumbnailUrl=_pick_thumbnail(entry),
                        durationSec=duration_sec,
                        channelName=entry.get('channel') or entry.get('uploader'),
                        sizeBytes=None,
                    )
                    items.append(media)
                    pending_enrich.append((media.id, media.url))
            else:
                try:
                    item, catalog = parse_video_info(info)
                except Exception as exc:
                    failed.append(FetchFailure(url=url, reason=_clean_error_reason(exc)))
                    continue
                if not item.url:
                    item = item.model_copy(update={'url': url})
                self._put_cached(url, item, catalog)
                self._cache_preview_from_info(url, info)
                if item.url != url:
                    self._put_cached(item.url, item, catalog)
                    self._cache_preview_from_info(item.url, info)
                items.append(item)
                if first_single_catalog is None:
                    first_single_catalog = catalog
                for cap in catalog.captions or []:
                    all_captions.setdefault((cap.lang, cap.auto), cap)

        kind = 'playlist' if (any_playlist or len(items) > 1) else 'single'
        if kind == 'single' and first_single_catalog is not None:
            result_catalog = first_single_catalog
        else:
            merged_captions = sorted(all_captions.values(), key=lambda c: (c.auto, c.lang))
            result_catalog = default_playlist_catalog(captions=merged_captions)

        if pending_enrich:
            self._start_enrichment(pending_enrich)

        return FetchResult(
            kind=kind,
            items=items,
            catalog=result_catalog,
            failed=failed,
            title=playlist_title,
        )

    # ---------------------------------------------------- background enrich

    def _start_enrichment(self, tasks: list[tuple[str, str]]) -> None:
        with self._lock:
            self._workers = [t for t in self._workers if t.is_alive()]
            self._pending.clear()
            self._patches.clear()
            for task in tasks:
                self._pending.append(task)
            needed = min(self._max_workers, len(self._pending))
            for _ in range(needed):
                t = threading.Thread(target=self._enrichment_worker, daemon=True)
                self._workers.append(t)
                t.start()

    def _enrichment_worker(self) -> None:
        while True:
            with self._lock:
                if not self._pending:
                    if self._active_count == 0:
                        self._notify_done()
                    return
                item_id, url = self._pending.popleft()
                self._active_count += 1

            try:
                cached = self._get_cached(url)
                if cached is not None:
                    item, catalog = cached
                else:
                    info = self._extract_raw(url, extract_flat=False)
                    item, catalog = parse_video_info(info)
                    self._put_cached(url, item, catalog)
                    self._cache_preview_from_info(url, info)

                patch = EnrichmentPatch(
                    id=item_id,
                    sizeBytes=item.sizeBytes,
                    videoSizes=item.videoSizes,
                    audioSizes=item.audioSizes,
                    aspectRatio=item.aspectRatio,
                    catalog=catalog,
                )
                with self._lock:
                    self._patches.append(patch)
                    self._broadcast_patch(patch)
            except Exception:
                # Best-effort background enrichment; skip failing item.
                pass
            finally:
                with self._lock:
                    self._active_count -= 1
                    if not self._pending and self._active_count == 0:
                        self._notify_done()

    def _broadcast_patch(self, patch: EnrichmentPatch) -> None:
        for loop, q in list(self._subscribers):
            if loop.is_running():
                loop.call_soon_threadsafe(q.put_nowait, patch)

    def _notify_done(self) -> None:
        for loop, q in list(self._subscribers):
            if loop.is_running():
                loop.call_soon_threadsafe(q.put_nowait, None)

    def prioritize_enrichment(self, ids: list[str]) -> None:
        """Move chosen item IDs to the front and skip unchosen pending IDs."""
        if not ids:
            return
        chosen_set = set(ids)
        with self._lock:
            by_id = {item_id: url for item_id, url in self._pending if item_id in chosen_set}
            reordered = deque((i, by_id[i]) for i in ids if i in by_id)
            self._pending = reordered

    async def stream_enrichment(self) -> AsyncIterator[EnrichmentPatch]:
        """Yield EnrichmentPatch updates as background workers finish items."""
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[EnrichmentPatch | None] = asyncio.Queue()
        sub = (loop, q)

        with self._lock:
            backlog = list(self._patches)
            is_idle = not self._pending and self._active_count == 0
            if not is_idle:
                self._subscribers.add(sub)

        try:
            for patch in backlog:
                yield patch
            if is_idle:
                return
            while True:
                item = await q.get()
                if item is None:
                    break
                yield item
        finally:
            with self._lock:
                self._subscribers.discard(sub)
