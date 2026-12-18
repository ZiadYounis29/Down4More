"""Person 3: Priority download worker pool and 7 control actions.

Implements `backend.schemas.QueueManagerService`.
See `docs/backend-person-3-downloader.md` §3 for exact action semantics.
"""

from __future__ import annotations

import shutil
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from ..core.db import Database
from ..downloader.processor import process_media
from ..downloader.runner import (
    DownloadCancelled,
    DownloadPaused,
    run_download,
)
from ..downloader.resolver import resolve_settings
from ..schemas import (
    AppSettings,
    DownloadAction,
    DownloadItem,
    DownloadRequest,
    DownloadOptionsCatalog,
    model_dump_compat,
)

# Fallback catalog used when a DownloadRequest's item carries no per-video catalog.
DEFAULT_CATALOG = DownloadOptionsCatalog(
    qualities=['2160p', '1440p', '1080p', '720p', '480p', '360p', '240p', '144p'],
    videoFormats=['mp4', 'mkv', 'webm'],
    audioFormats=['mp3', 'm4a', 'opus', 'wav'],
    bitrates=[96, 128, 160, 192, 256, 320],
)

TEMP_ROOT = Path(tempfile.gettempdir()) / 'down4more'


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _estimate_total_bytes(item, settings) -> int | None:
    """Compute initial totalBytes from per-stream sizes matching ``settings``."""
    v_sizes = item.videoSizes or {}
    a_sizes = item.audioSizes or {}
    if settings.mode == 'audio-only':
        if settings.bitrate and settings.bitrate in a_sizes:
            return a_sizes[settings.bitrate]
        return next(iter(a_sizes.values()), item.sizeBytes)
    if settings.mode == 'video-only':
        if settings.quality and settings.quality in v_sizes:
            return v_sizes[settings.quality]
        return item.sizeBytes
    # video+audio
    if settings.quality and settings.quality in v_sizes:
        v_bytes = v_sizes[settings.quality]
        a_bytes = a_sizes.get(settings.bitrate or 192) or next(iter(a_sizes.values()), 0)
        return v_bytes + a_bytes
    return item.sizeBytes


class DownloadQueueManager:
    """Manages concurrent downloads, priority scheduling, and control actions.

    A bounding semaphore limits the number of active yt-dlp workers to
    ``AppSettings.maxConcurrent``. Each enqueued job runs in its own daemon
    thread; workers react to per-job pause/cancel events raised inside the
    yt-dlp progress hook.
    """

    def __init__(self, db: Database, on_change: Callable[[], None]) -> None:
        self._db = db
        self._on_change = on_change
        self._settings: AppSettings | None = None
        self._semaphore: threading.Semaphore | None = None
        self._current_max_concurrent: int | None = None
        self._lock = threading.RLock()
        self._pause_events: dict[str, threading.Event] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._last_progress_emit: dict[str, tuple[float, str]] = {}
        self._detected_browser: str | None = None

    def set_detected_browser(self, browser: str | None) -> None:
        """Store the client browser detected from the request headers for 'auto' cookies."""
        if browser:
            self._detected_browser = browser

    # ------------------------------------------------------------------ setup

    def _reconfigure_semaphore(self, max_concurrent: int) -> None:
        """Resize the worker-pool semaphore when maxConcurrent changes."""
        if self._current_max_concurrent != max_concurrent:
            self._semaphore = threading.Semaphore(max_concurrent)
            self._current_max_concurrent = max_concurrent

    # ---------------------------------------------------------------- enqueue

    def enqueue(self, requests: list[DownloadRequest], settings: AppSettings) -> None:
        """Resolve per-video settings, persist as queued, and start workers."""
        self._settings = settings
        self._reconfigure_semaphore(settings.maxConcurrent)

        with self._lock:
            for req in requests:
                catalog = req.item.catalog or DEFAULT_CATALOG
                resolved = resolve_settings(req.settings, catalog)

                job_id = req.item.id
                if self._db.get_download_record(job_id) is not None:
                    suffix = 2
                    while self._db.get_download_record(f'{req.item.id}_{suffix}') is not None:
                        suffix += 1
                    job_id = f'{req.item.id}_{suffix}'

                item_data = model_dump_compat(req.item)
                item_data['id'] = job_id
                item = DownloadItem(
                    **item_data,
                    status='queued',
                    progress=0,
                    downloadedBytes=0,
                    totalBytes=_estimate_total_bytes(req.item, resolved),
                    speedBps=None,
                    etaSec=None,
                    settings=resolved,
                    priority=0,
                    error=None,
                    startedAt=None,
                    finishedAt=None,
                )
                self._db.upsert_download(item, extras=req.extras, dismissed=False)

                self._pause_events[item.id] = threading.Event()
                self._cancel_events[item.id] = threading.Event()

                thread = threading.Thread(target=self._run_job, args=(item.id,), daemon=True)
                self._threads[item.id] = thread
                thread.start()

        self._on_change()

    # ---------------------------------------------------------------- control

    def control(self, action: DownloadAction, ids: list[str]) -> None:
        """Handle pause, resume, cancel, retry, remove, prioritize, dismiss.

        - Keep `.part` on BOTH `pause` and `failed`
        - Delete `.part` on `cancel` and `remove`
        - Call ``self._on_change()`` after state updates so SSE clients refresh
        """
        if not ids:
            return

        with self._lock:
            # Bulk actions handled outside the per-id loop.
            if action == 'remove':
                deleted_parts = self._db.delete_downloads(ids)
                for part_path in deleted_parts:
                    Path(part_path).unlink(missing_ok=True)
                for job_id in ids:
                    self._pause_events.pop(job_id, None)
                    self._cancel_events.pop(job_id, None)
                    self._threads.pop(job_id, None)
                    shutil.rmtree(TEMP_ROOT / job_id, ignore_errors=True)
                self._on_change()
                return

            if action == 'dismiss':
                self._db.set_dismissed(ids, dismissed=True)
                self._on_change()
                return

            if action == 'prioritize':
                self._prioritize(ids)
                self._on_change()
                return

            # Per-id actions.
            for job_id in ids:
                record = self._db.get_download_record(job_id)
                if record is None:
                    continue
                item, _extras, part_path = record

                if action == 'pause':
                    if item.status in ('downloading', 'queued'):
                        self._pause_events.setdefault(job_id, threading.Event()).set()
                        item = item.model_copy(
                            update={
                                'status': 'paused',
                                'speedBps': None,
                                'etaSec': None,
                            }
                        )
                        self._db.upsert_download(item, part_path=part_path)

                elif action == 'resume':
                    if item.status == 'paused':
                        item = item.model_copy(
                            update={
                                'status': 'queued',
                                'speedBps': None,
                                'etaSec': None,
                            }
                        )
                        self._db.upsert_download(item, part_path=part_path)
                        # (Re)start a worker; run_download uses continuedl=True
                        # so it resumes from any existing .part file.
                        self._pause_events[job_id] = threading.Event()
                        self._cancel_events[job_id] = threading.Event()
                        thread = threading.Thread(
                            target=self._run_job, args=(job_id,), daemon=True
                        )
                        self._threads[job_id] = thread
                        thread.start()

                elif action == 'cancel':
                    self._cancel_events.setdefault(job_id, threading.Event()).set()
                    if part_path:
                        Path(part_path).unlink(missing_ok=True)
                    shutil.rmtree(TEMP_ROOT / job_id, ignore_errors=True)
                    item = item.model_copy(
                        update={
                            'status': 'failed',
                            'error': 'Cancelled',
                            'speedBps': None,
                            'etaSec': None,
                            'finishedAt': _now_iso(),
                        }
                    )
                    self._db.upsert_download(item, part_path=None)

                elif action == 'retry':
                    if item.status == 'failed':
                        item = item.model_copy(
                            update={
                                'status': 'queued',
                                'progress': 0,
                                'downloadedBytes': 0,
                                'error': None,
                                'finishedAt': None,
                            }
                        )
                        self._db.upsert_download(item, part_path=part_path)
                        # Restart worker; run_download uses continuedl=True so
                        # it resumes from any existing .part file.
                        self._pause_events[job_id] = threading.Event()
                        self._cancel_events[job_id] = threading.Event()
                        thread = threading.Thread(
                            target=self._run_job, args=(job_id,), daemon=True
                        )
                        self._threads[job_id] = thread
                        thread.start()

        self._on_change()

    def _prioritize(self, ids: list[str]) -> None:
        """Set target IDs' priority lower than the current minimum visible priority."""
        visible = self._db.list_visible_downloads()
        if not visible:
            return
        min_priority = min(i.priority for i in visible)
        next_prio = min_priority - len(ids)
        for job_id in ids:
            record = self._db.get_download_record(job_id)
            if record is None:
                continue
            item, _extras, _part = record
            item = item.model_copy(update={'priority': next_prio})
            next_prio += 1
            self._db.upsert_download(item)

    # ------------------------------------------------------------ settings

    def update_settings(self, settings: AppSettings) -> None:
        """Update active worker pool settings (e.g. maxConcurrent) live."""
        with self._lock:
            self._settings = settings
            self._reconfigure_semaphore(settings.maxConcurrent)
        self._on_change()

    # --------------------------------------------------------------- worker

    def _run_job(self, job_id: str) -> None:
        """Run one download job end-to-end: download -> ffmpeg process -> done."""
        semaphore = self._semaphore
        if semaphore is None:
            return
        with semaphore:
            self._process_job(job_id)

    def _process_job(self, job_id: str) -> None:
        """Core job logic. Runs while holding a semaphore slot."""
        settings = self._settings
        if settings is None:
            return

        record = self._db.get_download_record(job_id)
        if record is None:
            return
        item, extras, part_path = record

        # Skip if the job is no longer queued (paused/cancelled/removed while waiting).
        if item.status != 'queued':
            return

        # Mark started.
        item = item.model_copy(
            update={
                'startedAt': _now_iso(),
                'status': 'downloading',
            }
        )
        self._db.upsert_download(item, part_path=part_path)
        self._on_change()

        temp_dir = TEMP_ROOT / job_id
        keep_temp = False

        try:
            input_paths = run_download(
                item=item,
                extras=extras,
                settings=settings,
                temp_dir=temp_dir,
                pause_event=self._pause_events[job_id],
                cancel_event=self._cancel_events[job_id],
                on_progress=lambda updated: self._on_progress(job_id, updated),
                detected_browser=self._detected_browser,
            )

            # FFmpeg post-processing (trim concat, frameSize, captions).
            self._on_progress(
                job_id,
                item.model_copy(
                    update={
                        'status': 'processing',
                        'progress': 100.0,
                        'speedBps': None,
                        'etaSec': None,
                    }
                ),
            )
            output_dir = Path(settings.downloadDir)
            final_path = process_media(
                input_paths=input_paths,
                output_dir=output_dir,
                base_name=item.title,
                settings=item.settings,
                extras=extras,
            )

            item = item.model_copy(
                update={
                    'status': 'done',
                    'progress': 100,
                    'speedBps': None,
                    'etaSec': None,
                    'finishedAt': _now_iso(),
                }
            )
            self._db.upsert_download(item, output_path=str(final_path), part_path=None)

        except DownloadPaused:
            keep_temp = True
            item = item.model_copy(
                update={
                    'status': 'paused',
                    'speedBps': None,
                    'etaSec': None,
                }
            )
            self._db.upsert_download(item, part_path=part_path)

        except DownloadCancelled:
            if part_path:
                Path(part_path).unlink(missing_ok=True)
            item = item.model_copy(
                update={
                    'status': 'failed',
                    'error': 'Cancelled',
                    'speedBps': None,
                    'etaSec': None,
                    'finishedAt': _now_iso(),
                }
            )
            self._db.upsert_download(item, part_path=None)

        except Exception as exc:  # noqa: BLE001 — any download/processing error fails the job
            keep_part = settings.keepPartOnFail
            keep_temp = keep_part
            if not keep_part and part_path:
                Path(part_path).unlink(missing_ok=True)
            item = item.model_copy(
                update={
                    'status': 'failed',
                    'error': str(exc)[:500],
                    'speedBps': None,
                    'etaSec': None,
                    'finishedAt': _now_iso(),
                }
            )
            self._db.upsert_download(
                item, part_path=None if not keep_part else part_path
            )

        finally:
            self._pause_events.pop(job_id, None)
            self._cancel_events.pop(job_id, None)
            self._threads.pop(job_id, None)
            self._last_progress_emit.pop(job_id, None)
            if not keep_temp:
                shutil.rmtree(temp_dir, ignore_errors=True)
            self._on_change()

    def _on_progress(self, job_id: str, updated: DownloadItem) -> None:
        """Persist a progress update from the yt-dlp progress hook (throttled)."""
        now = time.monotonic()
        prev = self._last_progress_emit.get(job_id)
        if (
            prev is not None
            and prev[1] == updated.status
            and updated.progress < 100.0
            and (now - prev[0]) < 0.25
        ):
            return
        self._last_progress_emit[job_id] = (now, updated.status)
        record = self._db.get_download_record(job_id)
        if record is None:
            return
        _item, _extras, part_path = record
        self._db.upsert_download(updated, part_path=part_path)
        self._on_change()
