# Backend Guide — Person 3 (Download Queue, `yt-dlp` Runner & `ffmpeg` Processor)

> **Role:** You own executing `DownloadRequest[]`, managing the priority queue (`pause`, `resume`, `cancel`, `retry`, `prioritize`, `dismiss`, `remove`), live progress hooks, and all `ffmpeg` post-processing (`trim`, `frameSize`, captions, audio conversion).  
> **Independence:** You do **not** need Person 2 at all. You receive `DownloadRequest` + `AppSettings` from Person 1 and report `DownloadItem` state changes back via a callback + SQLite `db.py`.

---

## 1. Files You Own

```text
backend/
├── resolver.py        # Per-video DownloadSettings fallback (quality, bitrate, format, captions)
├── processor.py       # ffmpeg pipeline: trim concat, frameSize crop/blur/black, captions, filename collision
├── runner.py          # Single-job yt-dlp download + progress_hooks + .part handling
└── queue_manager.py   # Priority worker pool (maxConcurrent 1..5) + all 7 control actions
```

---

## 2. Per-Video Settings Resolver (`resolver.py`)

Before starting a job, resolve `req.settings` against `req.item.catalog` (fallback to standard catalog if `item.catalog` is `None`) and save the result into `DownloadItem.settings`:
1. **`quality`** (when `mode != 'audio-only'`):
   - If requested quality is in `catalog.qualities`, keep it.
   - Otherwise pick the **nearest lower** quality (e.g. asked `2160p`, video only has `1080p` -> `1080p`); if none lower, pick the lowest available above.
2. **`bitrate`** (when `mode != 'video-only'`):
   - Pick `catalog.bitrates` value closest to `settings.bitrate`.
3. **`format`:**
   - Pick `settings.format` if in `audioFormats` (for `audio-only`) or `videoFormats`; else first valid format.
4. **`captions`:**
   - If `!enabled`: `{ enabled: false, separateFile: false }`.
   - If `enabled` and `catalog.captions` exists:
     1. Exact `(lang, auto)` match -> keep.
     2. Same `lang` with opposite `auto` (`manual <-> auto`) -> use it and update `auto`.
     3. Not found at all -> `{ enabled: false, separateFile: false }` (**do NOT fail the download**).
   - If `mode == 'audio-only'` and `enabled`: force `separateFile = True`.

---

## 3. Queue Manager & Control Actions (`queue_manager.py`)

Maintain a priority worker pool respecting `settings.maxConcurrent` (`1..5`, default `3`):
- **Priority ordering:** Pick `status == 'queued'` with the lowest `priority` integer first.
- **Throttled progress:** Emit `DownloadItem` updates when status changes or every ~250ms during active download.

### Exact Behavior of All 7 `DownloadAction`s
1. **`pause`:** Signal active `yt-dlp` worker to abort cleanly (via a per-job `threading.Event` checked inside `progress_hook` raising a custom `DownloadPaused` exception). **KEEP `.part` file on disk!** Set `status = 'paused'`, `speedBps = None`, `etaSec = None`.
2. **`resume`:** Set `paused` -> `queued` and notify worker pool. `runner.py` runs `yt-dlp` with `continuedl=True` so it resumes from `.part`.
3. **`cancel`:** Abort active/queued/paused job, **delete `.part` temp files**, set `status = 'failed'`, `error = 'Cancelled'`, `finishedAt = now_iso()`.
4. **`retry`:** For `failed` items (from Downloads or History): **KEEP `.part` if present**, reset `status = 'queued'`, `progress = 0`, `error = None`, `finishedAt = None`, `dismissed = 0`, and re-enqueue.
5. **`remove`:** Permanently delete entry from SQLite `downloads` table and clean any leftover `.part` temp files.
6. **`prioritize`:** Set `priority` of target IDs lower than the current minimum queued/paused priority so they run next.
7. **`dismiss`:** Mark `dismissed = 1` in SQLite (only for `done`/`failed`) so it disappears from `downloads$()` while staying in `history()`.

### `AppSettings` Fields You Must Respect
- `downloadDir`: destination folder for finished files.
- `maxConcurrent` (`1..5`): active worker pool limit (update live on `update_settings()`).
- `autoRetries` (`0..5`, default `3`): automatic retry count with exponential backoff on transient/429 errors before marking `failed`.
- `speedLimitKbps` (`int | None`): when set, pass `ratelimit = speedLimitKbps * 1024` (bytes/sec) to `yt-dlp`.
- `collisionMode` (`'rename' | 'overwrite'`): auto-rename `Name (1).ext` vs overwrite existing file.
- `keepPartOnFail` (`bool`, default `True`): keep `.part` on `failed` when `True`; delete `.part` on `failed` when `False`.
- `cookiesBrowser` (`'none' | 'chrome' | 'firefox' | 'edge'`): v2 hook (skip when `'none'`).

---

## 4. `yt-dlp` Runner (`runner.py`)

For each job:
1. Build `ydl_opts` using `continuedl=True` and a job-specific temp directory/prefix so `.part` files never collide across jobs.
2. **Format selector (`-f`):**
   - `video+audio`: `bestvideo[height<=H]+bestaudio/best[height<=H]`
   - `video-only`: `bestvideo[height<=H]`
   - `audio-only`: `bestaudio/best` + `FFmpegExtractAudio` postprocessor (`preferredcodec=format`, `preferredquality=str(bitrate)`)
3. **Trim (`extras.trim`):**
   - First **sort** `trim[]` by `startSec` and **merge overlapping intervals**.
   - Pass `download_ranges` (`yt_dlp.utils.download_range_func(None, [(s.startSec, s.endSec) for s in merged])`) and `force_keyframes_at_cuts=True` so `yt-dlp` only downloads the trimmed parts!
4. **Captions (`resolved.captions.enabled`):**
   - Set `writesubtitles=(not auto)`, `writeautomaticsub=auto`, `subtitleslangs=[lang]`, `subtitlesformat='srt/vtt/best'`.
5. **Progress hook:**
   - Check `pause_event` / `cancel_event` at the top of every hook call.
   - Update `downloadedBytes`, `totalBytes`, `progress` (`0..100`), `speedBps`, `etaSec`.
   - When `yt-dlp` enters post-processing (`finished` downloading -> running `ffmpeg`), set `status = 'processing'`.

---

## 5. `ffmpeg` Post-Processing (`processor.py`)

Run `ffmpeg` during `'processing'` stage when needed:
1. **Multi-segment trim concat:** If `len(merged_trim) > 1`, `yt-dlp` produces multiple section files (or a single merged file depending on version) — normalize/concat cleanly with `ffmpeg` concat demuxer/filter.
2. **Frame Size (`extras.frameSize`, ignored when `mode == 'audio-only'`):**
   - Probe source `videoW, videoH` via `ffprobe`.
   - Convert normalized `crop` (`x, y, width, height` in `0..1`) to pixels:
     - `cx = max(0, round(crop.x * videoW))`
     - `cy = max(0, round(crop.y * videoH))`
     - `cw = min(videoW - cx, round(crop.width * videoW)) & ~1` *(even integer!)*
     - `ch = min(videoH - cy, round(crop.height * videoH)) & ~1` *(even integer!)*
     - Guard `cw >= 2` and `ch >= 2`.
   - **`fill == 'crop'`:** `-vf "crop={cw}:{ch}:{cx}:{cy}"`
   - **`fill == 'black'`:** Crop `{cw}:{ch}:{cx}:{cy}` first, then `scale` + `pad` to target `aspect` (even dimensions) with black background.
   - **`fill == 'blur'`:** Crop `{cw}:{ch}:{cx}:{cy}` first, then split stream -> background `scale` to target `aspect` + `boxblur=20:5`, foreground `scale` to fit inside target `aspect`, `overlay=(W-w)/2:(H-h)/2`.
3. **Captions:**
   - If `separateFile == True`: convert/save sidecar `.srt` matching the final video filename (e.g. `My Video.en.srt`).
   - If `separateFile == False`: mux `.srt` into `mp4` (`-c:s mov_text`) or `mkv`/`webm` (`-c:s srt`/`webvtt`).
4. **Output Filename & Collision Auto-Rename:**
   - Take `extras.fileName` (or `"{item.title}.{format}"` for playlists), strip `\/:*?"<>|` and control chars, ensure extension matches `resolved.format`.
   - If `target_path` already exists in `settings.downloadDir`, auto-rename: `Name (1).ext`, `Name (2).ext`, etc.
5. **Completion:**
   - Move final file(s) to `settings.downloadDir`, delete temp files, set `status = 'done'`, `progress = 100`, `finishedAt = now_iso()`.

---

## 6. Edge Cases You Must Handle

- **Odd pixel crop crash:** Always `& ~1` on `cw`, `ch`, and target canvas `W`, `H` before `libx264`.
- **Float rounding (`1.0001`):** Always clamp `cw <= videoW - cx` and `ch <= videoH - cy`.
- **Failed download cleanup:** On error, **keep `.part`** for `retry`, set `status = 'failed'`, `error = short_readable_message`, `finishedAt = now_iso()`.
- **HTTP 429 / transient errors:** Retry 2–3 times with exponential backoff before marking `failed`.
- **Missing `ffmpeg` / corrupt temp file:** Catch `subprocess.CalledProcessError`, capture `stderr` tail for logs, and fail cleanly with a user-readable `error` string.
