# Backend Guide — Person 1 (Main / Lead: App, DB, API & Integration)

> **Role:** Project lead & integrator. You own the FastAPI server, SQLite database, shared Pydantic schemas, all HTTP/SSE routes, startup recovery, and wiring **Person 2** (Extractor) and **Person 3** (Downloader/FFmpeg) together.  
> **Independence:** Person 2 and Person 3 **never import each other**. You define the shared `schemas.py` and call both of their modules from your FastAPI routes.

---

## 1. Files You Own

```text
backend/
├── main.py              # FastAPI app, CORS, lifespan (DB init + startup recovery + queue start)
├── schemas.py           # Pydantic v2 models matching Angular src/app/core/models/*.ts verbatim
├── db.py                # SQLite connection, tables (downloads, settings), queries & recovery
├── routes_fetch.py      # POST /api/fetch, GET /api/fetch/enrich
├── routes_downloads.py  # POST /api/downloads, GET /api/downloads/stream (SSE), POST /api/downloads/control
├── routes_history.py    # GET /api/history?q=...
└── routes_settings.py   # GET /api/settings, PUT /api/settings
```

---

## 2. Shared Schemas (`schemas.py`) — Exact JSON Names

Match the Angular models verbatim (camelCase in JSON):

- **`FetchResult`:** `{ kind: 'single' | 'playlist', items: MediaItem[], catalog: DownloadOptionsCatalog, failed: FetchFailure[], title?: string }`
- **`MediaItem`:** `{ id, url, title, thumbnailUrl, durationSec, channelName?, sizeBytes?, videoSizes?, audioSizes?, aspectRatio?, catalog? }`
- **`DownloadOptionsCatalog`:** `{ qualities: string[], videoFormats: string[], audioFormats: string[], bitrates: number[], captions?: CaptionTrack[] }`
- **`CaptionTrack`:** `{ lang: string, label: string, auto: boolean }`
- **`DownloadSettings`:** `{ mode: 'video+audio' | 'audio-only' | 'video-only', quality: string | null, format: string, bitrate: number | null, captions: { enabled, separateFile, lang?, auto? } }`
- **`DownloadRequest`:** `{ item: MediaItem, settings: DownloadSettings, extras?: { fileName, trim?, frameSize? } }`
- **`DownloadItem`:** extends `MediaItem` with `{ status, progress, downloadedBytes, totalBytes, speedBps, etaSec, settings, priority, error?, startedAt?, finishedAt? }`
- **`DownloadAction`:** `'pause' | 'resume' | 'cancel' | 'retry' | 'remove' | 'prioritize' | 'dismiss'`
- **`AppSettings`:** `{ downloadDir: string, maxConcurrent: number, defaultQuality: string, defaultFormat: string }`

---

## 3. SQLite Database (`db.py`)

Use Python's built-in `sqlite3` (so it also works inside Android Chaquopy later). Enable WAL mode (`PRAGMA journal_mode=WAL;`) for safe concurrent reads/writes.

### Tables
1. **`downloads` table** (holds active queue, dismissed items, and history in one table):
   - `id TEXT PRIMARY KEY`
   - `status TEXT NOT NULL` (`queued | downloading | paused | processing | done | failed`)
   - `priority INTEGER NOT NULL`
   - `dismissed INTEGER NOT NULL DEFAULT 0` (`1` when user clicks `dismiss` on Downloads; still stays in History!)
   - `part_path TEXT` (path to `.part` / temp dir so `retry`/`resume` can continue and `cancel`/`remove` can delete)
   - `output_path TEXT` (final saved file path)
   - `title TEXT NOT NULL` (indexed/used for `history?q=...`)
   - `payload_json TEXT NOT NULL` (full serialized `DownloadItem` + original `DownloadRequest` extras for `retry`)
   - `started_at TEXT`, `finished_at TEXT`
2. **`settings` table** (single-row config `id = 1`):
   - `download_dir TEXT` (default `~/Downloads/Down4More`)
   - `max_concurrent INTEGER` (default `3`, clamped `1..5`)
   - `default_quality TEXT` (default `'1080p'`)
   - `default_format TEXT` (default `'mp4'`)

### Startup Recovery (in FastAPI `lifespan`)
- On boot, update any rows with `status IN ('queued', 'downloading', 'processing')` to `status = 'paused'`, `speedBps = null`, `etaSec = null`.
- Never auto-start interrupted downloads without user action.

---

## 4. Endpoints & Wiring

1. **`POST /api/fetch` (`routes_fetch.py`):**
   - Calls Person 2's `extractor.fetch_info(body.urls)` -> returns `FetchResult`.
   - If `FetchResult.kind == 'playlist'`, schedules Person 2's background enrichment for `items`.
2. **`GET /api/fetch/enrich` (`routes_fetch.py`):**
   - Optional SSE stream (or `POST /api/fetch/prioritize` with `chosenIds`) forwarding Person 2's enriched `{ id, patch }` events to the frontend.
3. **`POST /api/downloads` (`routes_downloads.py`):**
   - Reads current `AppSettings` from `db.py`.
   - Passes `body.requests` + `settings` to Person 3's `queue_manager.enqueue(requests, settings)` -> returns `204`.
4. **`GET /api/downloads/stream` (`routes_downloads.py`):**
   - SSE (`text/event-stream`) streaming `DownloadItem[]` (all rows where `dismissed == 0`, sorted cleanly) whenever Person 3's `queue_manager` emits a change (throttled ~250ms–1s).
5. **`POST /api/downloads/control` (`routes_downloads.py`):**
   - Forwards `{ action, ids }` to Person 3's `queue_manager.control(action, ids)` -> returns `204`.
6. **`GET /api/history?q=...` (`routes_history.py`):**
   - Queries `downloads` where `status IN ('done', 'failed')` (regardless of `dismissed`), filtered by `LOWER(title) LIKE '%' || LOWER(?) || '%'`, ordered by `finished_at DESC`.
7. **`GET / PUT /api/settings` (`routes_settings.py`):**
   - Reads/validates (`maxConcurrent` 1..5) and persists `AppSettings` in SQLite; notifies `queue_manager` if `maxConcurrent` changed.

---

## 5. Edge Cases to Handle at the API Layer

- **CORS:** Allow `http://localhost:4200` (Angular dev server) and Capacitor origins (`capacitor://localhost`, `http://localhost`).
- **Empty `urls` or `requests`:** Return `400` on empty `urls`, `204` no-op on empty `requests`.
- **SSE Disconnects:** Use `request.is_disconnected()` in the SSE generator to unsubscribe cleanly without leaking listeners.
- **Invalid `control` IDs:** Ignore unknown/already-finished IDs gracefully instead of throwing `500`.
- **Android readiness:** Keep all FastAPI routes thin wrappers over `db.py`, `extractor.py`, and `queue_manager.py` so Android (Chaquopy) can call the exact same Python functions directly without HTTP.
