"""Person 3: Priority download worker pool and 7 control actions.

Implements `backend.schemas.QueueManagerService`.
See `docs/backend-person-3-downloader.md` §3 for exact action semantics.
"""

from __future__ import annotations

from typing import Callable

from ..core.db import Database
from ..schemas import AppSettings, DownloadAction, DownloadRequest


class DownloadQueueManager:
    """Manages concurrent downloads, priority scheduling, and control actions."""

    def __init__(self, db: Database, on_change: Callable[[], None]) -> None:
        self._db = db
        self._on_change = on_change

    def enqueue(self, requests: list[DownloadRequest], settings: AppSettings) -> None:
        """TODO (Person 3): Resolve per-video settings, persist as queued, and wake workers."""
        raise NotImplementedError('Person 3: implement DownloadQueueManager.enqueue')

    def control(self, action: DownloadAction, ids: list[str]) -> None:
        """TODO (Person 3): Handle pause, resume, cancel, retry, remove, prioritize, dismiss.

        Remember:
        - Keep `.part` on BOTH `pause` and `failed`
        - Delete `.part` on `cancel` and `remove`
        - Call `self._on_change()` after state updates so SSE clients refresh
        """
        raise NotImplementedError('Person 3: implement DownloadQueueManager.control')

    def update_settings(self, settings: AppSettings) -> None:
        """TODO (Person 3): Update active worker pool settings (e.g. maxConcurrent)."""
        raise NotImplementedError('Person 3: implement DownloadQueueManager.update_settings')
