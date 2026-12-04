# Backend Guide — Person 2 (Extraction: `yt-dlp` Info, Playlists, Sizes & Captions)

> **Role:** You own everything from pasted URLs -> `FetchResult` + background playlist enrichment.  
> **Independence:** You do **not** need Person 3 at all. You only import `schemas.py` from Person 1 (or use plain dicts matching it during standalone testing).

---

## 1. Files You Own

```text
backend/
├── ydl_options.py   # Shared build_ydl_opts(...) helper (v1 clean, v2 cookies-ready)
└── extractor.py     # fetch_info(urls), playlist flat extract, stream sizes, captions, enrichment pool
```

---

## 2. Core Function: `fetch_info(urls: list[str]) -> FetchResult`

### Step A — Shared `build_ydl_opts(...)` (`ydl_options.py`)
Create one centralized helper for all `yt_dlp.YoutubeDL` calls:
- Set `quiet=True`, `no_warnings=True`, `ignoreerrors=False`, `socket_timeout=15`.
- **v2 Auth readiness:** Leave a single optional parameter `cookies_from_browser: str | None = None` in `build_ydl_opts(...)` (unused in v1) so adding browser cookies later requires zero refactoring.

### Step B — Classify & Extract Each Input URL
For each URL in `urls`:
1. **Single video vs. Playlist:**
   - First try `extract_info(url, download=False)` with `extract_flat='in_playlist'`.
   - If the result has `entries` (it's a playlist):
     - Collect each valid entry into `MediaItem` (`id`, `url` = `webpage_url` or constructed `https://www.youtube.com/watch?v={id}`, `title`, `thumbnailUrl`, `durationSec`, `channelName`, `sizeBytes=None`).
     - Record playlist `title` if `len(urls) == 1`.
   - If it's a single video (no `entries`):
     - Build full `MediaItem` with `catalog`, `videoSizes`, `audioSizes`, `aspectRatio`, and `sizeBytes`.
2. **Mixed batch (e.g. 2 videos + 1 playlist):**
   - Flatten all extracted `MediaItem`s into one `items` list.
   - Set `kind = 'playlist'` if `len(items) > 1` or any input was a playlist; otherwise `kind = 'single'`.
3. **Failed URLs:**
   - Catch `yt_dlp.utils.DownloadError` / timeouts per URL and append `{ url, reason }` to `failed[]` (never crash the whole batch because 1 link failed).

---

## 3. Extracting Options, Stream Sizes, Aspect Ratio & Captions

Write a pure helper `parse_video_info(info: dict) -> tuple[MediaItem, DownloadOptionsCatalog]`:

1. **`qualities` & `videoSizes`:**
   - Scan `info['formats']` where `vcodec != 'none'` and `height` is present.
   - Group by `f"{height}p"` (keep standard labels e.g. `2160p`, `1440p`, `1080p`, `720p`, `480p`, `360p`, sorted descending by height).
   - For each quality, pick the best stream (prefer `mp4`/H.264 or highest `tbr`) and compute its byte size:
     - `filesize` -> else `filesize_approx` -> else `int((tbr * 1000 / 8) * durationSec)` if both `tbr` and `durationSec` exist.
   - Store in `videoSizes: Record<string, number>`.
2. **`bitrates` & `audioSizes`:**
   - Scan `info['formats']` where `acodec != 'none'` and `vcodec == 'none'` (audio-only streams).
   - Collect available `abr` values (or snap/map to standard targets `[96, 128, 160, 192, 256, 320]` sorted ascending, since `ffmpeg` can re-encode to any target bitrate).
   - Estimate `audioSizes[bitrate]` from matching stream `filesize`/`filesize_approx` or `int((bitrate * 1000 / 8) * durationSec)`.
3. **`videoFormats` & `audioFormats`:**
   - Video containers supported with `ffmpeg` muxing: `['mp4', 'mkv', 'webm']`.
   - Audio formats supported with `ffmpeg`: `['mp3', 'm4a', 'opus', 'wav']`.
4. **`aspectRatio`:**
   - `width = info.get('width')`, `height = info.get('height')`.
   - If both > 0: `aspectRatio = round(width / height, 4)` (else `info.get('aspect_ratio')` or omit so frontend defaults to `16/9`).
5. **`captions: CaptionTrack[]`:**
   - Manual/written: iterate `info.get('subtitles', {})` (skip `'live_chat'`), `auto = False`.
   - Auto-generated: iterate `info.get('automatic_captions', {})`, `auto = True`.
   - Use human-readable `label` (e.g. from track's `name` field or language code map like `'en' -> 'English'`, `'ar' -> 'Arabic'`).
   - Deduplicate by `(lang, auto)`, placing manual tracks before auto tracks.
6. **Baseline `sizeBytes`:**
   - Set to `videoSizes.get('1080p') + audioSizes.get(192)` (or nearest available default) so `MediaItem.sizeBytes` is always populated for single videos.

---

## 4. Playlist Catalog & Background Enrichment Pool

1. **Main `FetchResult.catalog` for playlists:**
   - While flat-extracted (before enrichment finishes), return sensible defaults (`qualities: ['2160p', '1440p', '1080p', '720p', '480p', '360p']`, `videoFormats`, `audioFormats`, `bitrates: [96..320]`, `captions: []`).
   - As items enrich, `FetchResult.catalog.captions` is the **deduplicated union** of all caption tracks across enriched items.
2. **Background enrichment worker pool:**
   - Run **at most 2–3 concurrent** `extract_info(item.url, download=False)` workers (never 300 at once — avoids YouTube `HTTP 429`).
   - Expose `prioritize_enrichment(ids: list[str])` so when the user clicks **Next** with `chosenIds`, those IDs jump to the front and unchosen IDs are skipped.
   - Emit `{ id, patch }` updates (`videoSizes`, `audioSizes`, `aspectRatio`, `catalog`, `sizeBytes`) via an async queue/callback for Person 1's SSE stream.

---

## 5. Edge Cases You Must Handle

- **Live / upcoming streams:** Check `info.get('is_live')` or `info.get('live_status') in ('is_live', 'is_upcoming')`. Reject with `FetchFailure(url, "Live streams are not supported")`.
- **Private / age-restricted videos:** Catch `DownloadError` and return a clean short reason (e.g. `"Private or age-restricted video"`).
- **HTTP 429 / transient network error:** Respect `AppSettings.autoRetries` (default `3`, `0` = no retry) with exponential backoff (`1s`, `2s`, `4s`) before failing.
- **Browser cookies (v2 hook):** Keep `cookies_from_browser` wired in `build_ydl_opts(...)` (unused when `cookiesBrowser == 'none'` in v1).
- **In-memory TTL cache:** Cache parsed `(MediaItem, DownloadOptionsCatalog)` by URL for ~5–10 minutes so re-fetching or background enrichment doesn't duplicate `yt-dlp` calls.
- **Missing `filesize` / `durationSec`:** Never crash on `None` — omit missing keys from `videoSizes`/`audioSizes` and set `sizeBytes = None`.
