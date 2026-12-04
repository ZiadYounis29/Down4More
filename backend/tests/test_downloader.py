"""Starter test file for Person 3 (backend/downloader/)."""

from backend.core.db import Database
from backend.downloader import DownloadQueueManager


def test_queue_manager_can_be_instantiated() -> None:
    db = Database(':memory:')
    qm = DownloadQueueManager(db=db, on_change=lambda: None)
    assert qm is not None
