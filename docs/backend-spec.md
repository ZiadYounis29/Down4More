# Down4More — Finalized Backend Specification & Team Guide

> **Status:** All architecture decisions locked.  
> **Team:** 1 Frontend (Angular 19) · 2 Backend (Python FastAPI + `yt-dlp` + `ffmpeg` + SQLite).  
> **Rule:** All JSON field names match `src/app/core/models/*.ts` verbatim so the Angular app only swaps `MockApiService` for `HttpApiService` (Desktop) or `CapacitorApiService` (Android) with zero UI rewrites.

---

## 1. Locked Architecture Decisions

| # | Area | Locked Decision |
|---|---|---|
| 1 | **Desktop Stack & Progress** | Python **FastAPI** + `yt_dlp` Python library + **SSE** (`GET /api/downloads/stream`) |
| 2 | **Android Rollout** | **Desktop first**, then **Capacitor + Chaquopy (`yt-dlp`) + `ffmpeg-kit`** in an Android `ForegroundService` (`CapacitorApiService extends ApiService`) |
| 3 | **Playlist Fetching** | `extract_flat: 'in_playlist'` first (~1–2s), then bounded **background worker pool (2–3 concurrent)** enriching `videoSizes`, `audioSizes`, `aspectRatio`, and per-video `catalog` (prioritizing `chosenIds` when user advances) |
| 4 | **Size Calculation** | Return `videoSizes: Record<string, number>` + `audioSizes: Record<number, number>` from `yt-dlp` streams (frontend sums `video + audio` and scales by trim; `estimateSizeBytes()` remains fallback) |
| 5 | **Separate Captions** | Output **`.srt`** when `captions.separateFile === true` (always true in `audio-only`) |
| 6 | **Pause / Resume & Failed** | Keep `.part` temp files on **both** `paused` and `failed`; **Resume** / **Retry** re-runs `yt-dlp` with `continuedl=True`. Only `cancel` and `remove` delete `.part` files |
| 7 | **Trim Video** | Download trimmed time ranges via `yt-dlp` `download_ranges` (`--download-sections`) + `--force-keyframes-at-cuts`, then `ffmpeg` concat/crop if multiple segments or `frameSize` are set |
| 8 | **Frame Size (`blur`/`black`)** | Crop source to `frameSize.crop` first (`crop=w:h:x:y`), then blur (`boxblur`) or black (`pad`) to target `aspect` canvas |
| 9 | **Persistence** | **SQLite** (`sqlite3` stdlib — works on both Desktop and Android/Chaquopy) for `history`, interrupted queue recovery, and `settings` |
| 10 | **Collisions & Restart** | Auto-rename duplicate files (`My Video (1).mp4`); on app restart, restore interrupted `queued`/`downloading`/`processing` jobs as **`paused`** |
| 11 | **Live Streams** | Reject `is_live: true` / upcoming streams in `fetchInfo` with a clear `FetchFailure` reason (`"Live streams are not supported"`) |
| 12 | **Auth / Cookies (v1 -> v2)** | Not supported in v1 (return clear error for private/age-restricted). **Design note:** build a centralized `build_ydl_opts(...)` helper so `cookiesfrombrowser` can be added in 1 place later without refactoring |
| 13 | **Settings API** | Persist `AppSettings` in SQLite (`GET /api/settings`, `PUT /api/settings`) for `downloadDir`, `maxConcurrent` (`1–5`, default `3`), `defaultQuality`, `defaultFormat` |
| 14 | **Playlist Captions** | `FetchResult.catalog.captions` is the **deduplicated union** across playlist items (1 selected row still shows that video's exact `item.catalog.captions`). At download time: exact `lang`+`auto` -> fallback same `lang` (`manual <-> auto`) -> skip captions without failing the download |

---

## 2. Exact API & Data Contract

### 2.1 Endpoints

| Method & Path | Request | Response | Notes |
|---|---|---|---|
| `POST /api/fetch` | `{ "urls": string[] }` | `FetchResult` | Fast `extract_flat` for playlists; full `extract_info` for single/small batches; caches info 5–10 min |
| `GET /api/fetch/enrich?ids=...` | SSE or polling | Stream of `{ id, patch }` | Background enrichment patches (`videoSizes`, `audioSizes`, `aspectRatio`, `catalog`) |
| `POST /api/downloads` | `{ "requests": DownloadRequest[] }` | `204 No Content` | Resolves per-video settings fallback and enqueues jobs |
| `GET /api/downloads/stream` | — | SSE `DownloadItem[]` | Pushes active/visible queue snapshot on change / ~250ms–1s throttle |
| `POST /api/downloads/control` | `{ "action": DownloadAction, "ids": string[] }` | `204 No Content` | Handles `pause`, `resume`, `cancel`, `retry`, `remove`, `prioritize`, `dismiss` |
| `GET /api/history?q=...` | optional `q` string | `HistoryEntry[]` | Case-insensitive title search in SQLite, newest `finishedAt` first |
| `GET /api/settings` | — | `AppSettings` | Returns saved user settings (or defaults) |
| `PUT /api/settings` | `Partial<AppSettings>` | `AppSettings` | Updates and persists settings in SQLite |

---

### 2.2 JSON Models (Verbatim Frontend Names)

#### `FetchResult` & `MediaItem`
```ts
export interface FetchFailure {
  url: string;
  reason: string;
}

export interface FetchResult {
  kind: 'single' | 'playlist'; // 'playlist' also covers multi-link batches
  items: MediaItem[];          // 1 item for 'single'
  catalog: DownloadOptionsCatalog;
  failed: FetchFailure[];
  title?: string;
}

export interface MediaItem {
  id: string;
  url: string;
  title: string;
  thumbnailUrl: string | null;
  durationSec: number | null;  // null = unknown
  channelName?: string;
  sizeBytes?: number | null;
  videoSizes?: Record<string, number>; // e.g. { "1080p": 48000000 }
  audioSizes?: Record<number, number>; // e.g. { 192: 4800000 }
  aspectRatio?: number;                // width / height (e.g. 16/9, 9/16); missing = 16/9
  catalog?: DownloadOptionsCatalog;    // per-video options; missing = FetchResult.catalog
}
```

#### `DownloadOptionsCatalog`, `CaptionTrack` & `DownloadSettings`
```ts
export type MediaMode = 'video+audio' | 'audio-only' | 'video-only';

export interface CaptionTrack {
  lang: string;   // e.g. 'en', 'ar'
  label: string;  // e.g. 'English', 'Arabic'
  auto: boolean;  // false = 'subtitles', true = 'automatic_captions'
}

export interface CaptionSettings {
  enabled: boolean;
  separateFile: boolean; // forced false when !enabled; forced true when enabled && audio-only
  lang?: string;
  auto?: boolean;
}

export interface DownloadSettings {
  mode: MediaMode;
  quality: string | null; // null when mode === 'audio-only'
  format: string;         // 'mp4' | 'mkv' | 'webm' | 'mp3' | 'm4a' | 'opus' | 'wav'
  bitrate: number | null; // kbps; null when mode === 'video-only'
  captions: CaptionSettings;
}

export interface DownloadOptionsCatalog {
  qualities: string[];       // descending, e.g. ['2160p', '1440p', '1080p', '720p', '480p', '360p']
  videoFormats: string[];    // ['mp4', 'mkv', 'webm']
  audioFormats: string[];    // ['mp3', 'm4a', 'opus', 'wav']
  bitrates: number[];        // ascending, e.g. [96, 128, 160, 192, 256, 320]
  captions?: CaptionTrack[];
}
```

#### `DownloadRequest` & `SingleExtras`
```ts
export interface TrimSegment {
  startSec: number;
  endSec: number;
}

export interface FrameCropRegion {
  x: number;      // normalized 0..1 from left
  y: number;      // normalized 0..1 from top
  width: number;  // normalized 0..1
  height: number; // normalized 0..1
}

export interface FrameSizeSettings {
  fill: 'crop' | 'blur' | 'black';
  aspect: 'original' | '16:9' | '21:9' | '4:5' | '9:16' | '1:1' | '4:3' | 'custom';
  customW?: number;
  customH?: number;
  crop?: FrameCropRegion;
}

export interface SingleExtras {
  fileName: string; // full filename with extension
  trim?: TrimSegment[] | null;
  frameSize?: FrameSizeSettings | null; // always null for audio-only
}

export interface DownloadRequest {
  item: MediaItem;
  settings: DownloadSettings;
  extras?: SingleExtras;
}
```

#### `DownloadItem`, `DownloadStatus`, `DownloadAction` & `HistoryEntry`
```ts
export type DownloadStatus =
  | 'queued'
  | 'downloading'
  | 'paused'
  | 'processing'
  | 'done'
  | 'failed';

export interface DownloadItem extends MediaItem {
  status: DownloadStatus;
  progress: number;        // 0..100
  downloadedBytes: number;
  totalBytes: number | null;
  speedBps: number | null;
  etaSec: number | null;
  settings: DownloadSettings; // RESOLVED settings actually used
  priority: number;        // lower = runs sooner
  error?: string;
  startedAt?: string;      // ISO-8601
  finishedAt?: string;     // ISO-8601, set when done/failed
}

export type DownloadAction =
  | 'pause'
  | 'resume'
  | 'cancel'
  | 'retry'
  | 'remove'
  | 'prioritize'
  | 'dismiss';

export type HistoryEntry = DownloadItem & { finishedAt: string };
```

#### `AppSettings` (SQLite `settings` table)
```ts
export interface AppSettings {
  downloadDir: string;    // default: ~/Downloads/Down4More
  maxConcurrent: number;  // 1..5, default: 3
  defaultQuality: string; // default: '1080p'
  defaultFormat: string;  // default: 'mp4'
}
```

---

## 3. Mandatory `yt-dlp` & `ffmpeg` Implementation Rules

1. **Centralized `build_ydl_opts(...)`:** Keep all `yt-dlp` option building in one function so adding `cookiesfrombrowser` in v2 is a 2-line change.
2. **Per-video settings fallback:** Resolve requested `DownloadSettings` against the video's actual catalog (quality: nearest lower, else lowest above; bitrate: nearest; format: first valid; captions: exact `lang`+`auto`, else same `lang` with `manual <-> auto`, else `{ enabled: false, separateFile: false }` without failing the download) and store the resolved result in `DownloadItem.settings`.
3. **Filename sanitization & collision:** Sanitize `extras.fileName` and titles against OS-invalid chars (`\/:*?"<>|`), and auto-rename collisions (`Name (1).ext`).
4. **Trim merging:** Sort `trim[]` by `startSec` and merge overlapping ranges before passing to `yt-dlp` `download_ranges` + `--force-keyframes-at-cuts` (and `ffmpeg` concat if `len > 1`).
5. **`ffmpeg` even dimensions & clamping:** Clamp `x_px + w_px <= videoW`, `y_px + h_px <= videoH`, and round `w_px` / `h_px` down to even integers (`w & ~1`, `h & ~1`) so `libx264` (`mp4`) never fails.
6. **Rate-limit resilience:** Retry transient `HTTP 429` / network errors with exponential backoff (2–3 retries) before marking `failed`.

---

## 4. Clean Team Split (2 Backend Developers)

- **Backend Dev 1 — Extraction, Persistence & Settings:**
  - `db.py` (SQLite schema for `downloads`/`history` and `settings`, startup recovery setting interrupted jobs to `paused`)
  - `extractor.py` (`fetchInfo`, `extract_flat` playlists, `videoSizes`/`audioSizes`, `aspectRatio`, `CaptionTrack[]`, live-stream rejection, TTL cache, background enrichment worker pool)
  - `routes_fetch.py`, `routes_history.py`, `routes_settings.py`
- **Backend Dev 2 — Queue, `yt-dlp` Runner, `ffmpeg` & SSE:**
  - `ydl_options.py` (centralized `build_ydl_opts` + per-video settings fallback resolver)
  - `processor.py` (`ffmpeg` pipeline for `trim` concat, `frameSize` `crop`/`blur`/`black` with even-pixel clamping, `.srt` embedding/sidecar, collision auto-rename)
  - `queue_manager.py` (priority worker pool respecting `maxConcurrent`, `.part`-preserving `pause`/`resume`/`retry`, `cancel`/`prioritize`/`dismiss`, SSE `downloads$()` broadcaster)
  - `routes_downloads.py`
