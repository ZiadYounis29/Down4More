"""Tests for SQLite persistence and startup recovery (db.py)."""

from backend.core.db import Database
from backend.schemas import (
    AppSettingsPatch,
    DownloadItem,
    DownloadSettings,
    SingleExtras,
)


def make_item(
    item_id: str,
    *,
    status: str = 'queued',
    priority: int = 100,
    title: str = 'Sample Video',
    finished_at: str | None = None,
) -> DownloadItem:
    return DownloadItem(
        id=item_id,
        url=f'https://youtube.com/watch?v={item_id}',
        title=title,
        status=status,  # type: ignore[arg-type]
        progress=100 if status == 'done' else 25,
        downloadedBytes=1000,
        totalBytes=4000,
        speedBps=500000 if status == 'downloading' else None,
        etaSec=6 if status == 'downloading' else None,
        settings=DownloadSettings(mode='video+audio', quality='1080p', format='mp4', bitrate=192),
        priority=priority,
        finishedAt=finished_at,
    )


def test_recover_interrupted_marks_active_jobs_paused() -> None:
    db = Database(':memory:')
    db.upsert_download(make_item('q1', status='queued'))
    db.upsert_download(make_item('d1', status='downloading'))
    db.upsert_download(make_item('p1', status='processing'))
    db.upsert_download(make_item('done1', status='done', finished_at='2026-12-04T10:00:00Z'))

    recovered = db.recover_interrupted()
    assert recovered == 3

    visible = {i.id: i for i in db.list_visible_downloads()}
    assert visible['q1'].status == 'paused'
    assert visible['d1'].status == 'paused'
    assert visible['d1'].speedBps is None
    assert visible['d1'].etaSec is None
    assert visible['p1'].status == 'paused'
    assert visible['done1'].status == 'done'


def test_dismiss_hides_from_downloads_but_keeps_in_history() -> None:
    db = Database(':memory:')
    db.upsert_download(make_item('d1', status='done', title='Rocket Launch', finished_at='2026-12-04T10:00:00Z'))
    db.upsert_download(make_item('f1', status='failed', title='Tides Mix', finished_at='2026-12-04T11:00:00Z'))

    db.set_dismissed(['d1'], True)
    assert [i.id for i in db.list_visible_downloads()] == ['f1']
    assert [i.id for i in db.list_history()] == ['f1', 'd1']
    assert [i.id for i in db.list_history('rocket')] == ['d1']


def test_delete_returns_part_paths_and_preserves_extras_lookup() -> None:
    db = Database(':memory:')
    extras = SingleExtras(fileName='custom.mp4')
    db.upsert_download(make_item('x1'), extras=extras, part_path='/tmp/x1.part')

    rec = db.get_download_record('x1')
    assert rec is not None
    assert rec[1] is not None and rec[1].fileName == 'custom.mp4'
    assert rec[2] == '/tmp/x1.part'

    # Omitting part_path preserves it; passing part_path=None clears it to NULL
    db.upsert_download(make_item('x1', status='paused'))
    assert db.get_download_record('x1')[2] == '/tmp/x1.part'  # type: ignore[index]
    db.upsert_download(make_item('x1', status='done', finished_at='2026-12-04T12:00:00Z'), part_path=None)
    assert db.get_download_record('x1')[2] is None  # type: ignore[index]

    parts = db.delete_downloads(['x1'])
    assert parts == []
    assert db.list_visible_downloads() == []


def test_settings_get_and_partial_update() -> None:
    db = Database(':memory:')
    initial = db.get_settings()
    assert initial.maxConcurrent == 3
    assert initial.defaultQuality == '1080p'
    assert initial.ytdlpChannel == 'stable'

    updated = db.update_settings(AppSettingsPatch(maxConcurrent=5, defaultFormat='mkv', ytdlpChannel='nightly'))
    assert updated.maxConcurrent == 5
    assert updated.defaultFormat == 'mkv'
    assert updated.defaultQuality == '1080p'
    assert updated.ytdlpChannel == 'nightly'
