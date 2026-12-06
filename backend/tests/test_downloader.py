"""Tests for Person 3 (backend/downloader/).

Covers the settings resolver, yt-dlp runner helpers, ffmpeg processor helpers,
and the DownloadQueueManager control actions. Pure functions are unit-tested
directly; the queue manager is tested against an in-memory SQLite database with
``run_download``/``process_media`` monkeypatched so no network or ffmpeg is
required.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

import pytest
import yt_dlp

from backend.core.db import Database
from backend.downloader import DownloadQueueManager
from backend.downloader.processor import (
    _build_filename,
    _collision_free_path,
    _even,
    _sanitize_filename,
    _target_aspect,
)
from backend.downloader.resolver import resolve_settings
from backend.downloader.runner import (
    DownloadCancelled,
    DownloadPaused,
    _format_selector,
    _merge_trim_segments,
    _quality_height,
)
from backend.schemas import (
    AppSettings,
    CaptionSettings,
    DownloadItem,
    DownloadOptionsCatalog,
    DownloadRequest,
    DownloadSettings,
    FrameSizeSettings,
    MediaItem,
    SingleExtras,
    TrimSegment,
)


# --------------------------------------------------------------------------- #
# resolver.py
# --------------------------------------------------------------------------- #

_FULL_CATALOG = DownloadOptionsCatalog(
    qualities=['2160p', '1440p', '1080p', '720p', '480p', '360p'],
    videoFormats=['mp4', 'mkv', 'webm'],
    audioFormats=['mp3', 'm4a', 'opus', 'wav'],
    bitrates=[96, 128, 160, 192, 256, 320],
    captions=[
        # type: ignore[arg-type]  (CaptionTrack is a pydantic model)
        __import__('backend.schemas', fromlist=['CaptionTrack']).CaptionTrack(
            lang='en', label='English', auto=False
        ),
        __import__('backend.schemas', fromlist=['CaptionTrack']).CaptionTrack(
            lang='en', label='English (auto)', auto=True
        ),
    ],
)


def _settings(**kwargs) -> DownloadSettings:
    base = dict(
        mode='video+audio',
        quality='1080p',
        format='mp4',
        bitrate=192,
        captions=CaptionSettings(),
    )
    base.update(kwargs)
    return DownloadSettings(**base)


def test_resolver_keeps_exact_quality_and_bitrate_and_format() -> None:
    resolved = resolve_settings(_settings(), _FULL_CATALOG)
    assert resolved.quality == '1080p'
    assert resolved.bitrate == 192
    assert resolved.format == 'mp4'


def test_resolver_nearest_lower_quality() -> None:
    catalog = DownloadOptionsCatalog(
        qualities=['1080p', '720p'],
        videoFormats=['mp4'],
        audioFormats=['mp3'],
        bitrates=[128, 192],
    )
    resolved = resolve_settings(
        DownloadSettings(mode='video+audio', quality='2160p', format='mp4', bitrate=192, captions=CaptionSettings()),
        catalog,
    )
    assert resolved.quality == '1080p'


def test_resolver_none_lower_picks_lowest_above() -> None:
    catalog = DownloadOptionsCatalog(
        qualities=['720p', '1080p'],
        videoFormats=['mp4'],
        audioFormats=['mp3'],
        bitrates=[128, 192],
    )
    resolved = resolve_settings(
        DownloadSettings(mode='video+audio', quality='360p', format='mp4', bitrate=192, captions=CaptionSettings()),
        catalog,
    )
    assert resolved.quality == '720p'


def test_resolver_nearest_bitrate() -> None:
    resolved = resolve_settings(
        _settings(bitrate=200), _FULL_CATALOG
    )
    assert resolved.bitrate == 192


def test_resolver_invalid_format_reset_to_first_valid() -> None:
    resolved = resolve_settings(
        _settings(format='avi'), _FULL_CATALOG
    )
    assert resolved.format == 'mp4'


def test_resolver_audio_only_quality_and_bitrate_none() -> None:
    resolved = resolve_settings(
        DownloadSettings(mode='audio-only', quality='1080p', format='mp4', bitrate=192, captions=CaptionSettings()),
        _FULL_CATALOG,
    )
    assert resolved.quality is None
    assert resolved.bitrate == 192
    assert resolved.format in _FULL_CATALOG.audioFormats


def test_resolver_video_only_bitrate_none() -> None:
    resolved = resolve_settings(
        DownloadSettings(mode='video-only', quality='1080p', format='mp4', bitrate=192, captions=CaptionSettings()),
        _FULL_CATALOG,
    )
    assert resolved.bitrate is None


def test_resolver_captions_exact_match_kept() -> None:
    resolved = resolve_settings(
        DownloadSettings(
            mode='video+audio', quality='1080p', format='mp4', bitrate=192,
            captions=CaptionSettings(enabled=True, separateFile=False, lang='en', auto=False),
        ),
        _FULL_CATALOG,
    )
    assert resolved.captions.enabled is True
    assert resolved.captions.auto is False


def test_resolver_captions_manual_auto_swap() -> None:
    catalog = DownloadOptionsCatalog(
        qualities=['1080p'],
        videoFormats=['mp4'],
        audioFormats=['mp3'],
        bitrates=[128],
        captions=[
            __import__('backend.schemas', fromlist=['CaptionTrack']).CaptionTrack(
                lang='en', label='English', auto=False
            ),
        ],
    )
    resolved = resolve_settings(
        DownloadSettings(
            mode='video+audio', quality='1080p', format='mp4', bitrate=192,
            captions=CaptionSettings(enabled=True, separateFile=False, lang='en', auto=True),
        ),
        catalog,
    )
    assert resolved.captions.enabled is True
    assert resolved.captions.auto is False


def test_resolver_captions_not_found_disabled_without_failing() -> None:
    resolved = resolve_settings(
        DownloadSettings(
            mode='video+audio', quality='1080p', format='mp4', bitrate=192,
            captions=CaptionSettings(enabled=True, separateFile=False, lang='fr', auto=False),
        ),
        _FULL_CATALOG,
    )
    assert resolved.captions.enabled is False
    assert resolved.captions.separateFile is False


def test_resolver_audio_only_captions_force_separate_file() -> None:
    resolved = resolve_settings(
        DownloadSettings(
            mode='audio-only', quality=None, format='mp3', bitrate=192,
            captions=CaptionSettings(enabled=True, separateFile=False, lang='en', auto=False),
        ),
        _FULL_CATALOG,
    )
    assert resolved.captions.enabled is True
    assert resolved.captions.separateFile is True


# --------------------------------------------------------------------------- #
# runner.py helpers
# --------------------------------------------------------------------------- #

def test_runner_merge_trim_segments_sorts_and_merges() -> None:
    segs = [
        TrimSegment(startSec=10, endSec=20),
        TrimSegment(startSec=5, endSec=15),
        TrimSegment(startSec=30, endSec=40),
    ]
    merged = _merge_trim_segments(segs)
    assert len(merged) == 2
    assert merged[0] == TrimSegment(startSec=5, endSec=20)
    assert merged[1] == TrimSegment(startSec=30, endSec=40)


def test_runner_merge_trim_empty() -> None:
    assert _merge_trim_segments([]) == []


def test_runner_format_selector() -> None:
    assert _format_selector('video+audio', '1080p') == (
        'bestvideo[height<=1080]+bestaudio/best[height<=1080]/worstvideo+bestaudio/worst'
    )
    assert _format_selector('video-only', '720p') == 'bestvideo[height<=720]/worstvideo'
    assert _format_selector('audio-only', None) == 'bestaudio/best'


def test_runner_quality_height() -> None:
    assert _quality_height('1080p') == 1080
    assert _quality_height(None) is None


def test_runner_download_paused_and_cancelled_exceptions() -> None:
    assert issubclass(DownloadPaused, Exception)
    assert issubclass(DownloadCancelled, Exception)


# --------------------------------------------------------------------------- #
# runner.py — settings integration (checklist item 3)
# --------------------------------------------------------------------------- #

def test_runner_applies_speed_limit_as_ratelimit(monkeypatch: pytest.MonkeyPatch) -> None:
    """speedLimitKbps (kbps) -> ratelimit = speedLimitKbps * 1024 (bytes/sec)."""
    captured: dict = {}

    class FakeYDL:
        def __init__(self, opts: dict) -> None:
            captured.update(opts)

        def download(self, urls: list[str]) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr('yt_dlp.YoutubeDL', FakeYDL)

    from backend.downloader.runner import run_download
    from backend.schemas import AppSettings, CaptionSettings, DownloadOptionsCatalog, DownloadSettings, MediaItem

    item = DownloadItem(
        id='t1', url='https://youtube.com/watch?v=t1', title='Test',
        status='queued', progress=0, downloadedBytes=0, totalBytes=None,
        speedBps=None, etaSec=None,
        settings=DownloadSettings(mode='video+audio', quality='1080p', format='mp4', bitrate=192, captions=CaptionSettings()),
        priority=1,
    )
    settings = AppSettings(
        downloadDir='/tmp/dl', maxConcurrent=3, defaultQuality='1080p',
        defaultFormat='mp4', speedLimitKbps=512, autoRetries=0,
        collisionMode='rename', keepPartOnFail=True, cookiesBrowser='none',
    )
    run_download(item=item, extras=None, settings=settings, temp_dir=Path('/tmp'),
                 pause_event=threading.Event(), cancel_event=threading.Event(),
                 on_progress=lambda _i: None)
    assert captured.get('ratelimit') == 512 * 1024, captured


def test_runner_applies_cookies_browser_v2_hook(monkeypatch: pytest.MonkeyPatch) -> None:
    """cookiesBrowser != 'none' -> cookiesfrombrowser tuple in ydl_opts."""
    captured: dict = {}

    class FakeYDL:
        def __init__(self, opts: dict) -> None:
            captured.update(opts)

        def download(self, urls: list[str]) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr('yt_dlp.YoutubeDL', FakeYDL)

    from backend.downloader.runner import run_download
    from backend.schemas import AppSettings, CaptionSettings, DownloadSettings, MediaItem

    item = DownloadItem(
        id='t2', url='https://youtube.com/watch?v=t2', title='Test',
        status='queued', progress=0, downloadedBytes=0, totalBytes=None,
        speedBps=None, etaSec=None,
        settings=DownloadSettings(mode='video+audio', quality='1080p', format='mp4', bitrate=192, captions=CaptionSettings()),
        priority=1,
    )
    settings = AppSettings(
        downloadDir='/tmp/dl', maxConcurrent=3, defaultQuality='1080p',
        defaultFormat='mp4', speedLimitKbps=None, autoRetries=0,
        collisionMode='rename', keepPartOnFail=True, cookiesBrowser='chrome',
    )
    run_download(item=item, extras=None, settings=settings, temp_dir=Path('/tmp'),
                 pause_event=threading.Event(), cancel_event=threading.Event(),
                 on_progress=lambda _i: None)
    assert captured.get('cookiesfrombrowser') == ('chrome',), captured


def test_runner_skips_cookies_when_none(monkeypatch: pytest.MonkeyPatch) -> None:
    """cookiesBrowser == 'none' -> no cookiesfrombrowser in ydl_opts."""
    captured: dict = {}

    class FakeYDL:
        def __init__(self, opts: dict) -> None:
            captured.update(opts)

        def download(self, urls: list[str]) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr('yt_dlp.YoutubeDL', FakeYDL)

    from backend.downloader.runner import run_download
    from backend.schemas import AppSettings, CaptionSettings, DownloadSettings, MediaItem

    item = DownloadItem(
        id='t3', url='https://youtube.com/watch?v=t3', title='Test',
        status='queued', progress=0, downloadedBytes=0, totalBytes=None,
        speedBps=None, etaSec=None,
        settings=DownloadSettings(mode='video+audio', quality='1080p', format='mp4', bitrate=192, captions=CaptionSettings()),
        priority=1,
    )
    settings = AppSettings(
        downloadDir='/tmp/dl', maxConcurrent=3, defaultQuality='1080p',
        defaultFormat='mp4', speedLimitKbps=None, autoRetries=0,
        collisionMode='rename', keepPartOnFail=True, cookiesBrowser='none',
    )
    run_download(item=item, extras=None, settings=settings, temp_dir=Path('/tmp'),
                 pause_event=threading.Event(), cancel_event=threading.Event(),
                 on_progress=lambda _i: None)
    assert 'cookiesfrombrowser' not in captured, captured


def test_runner_retries_with_exponential_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    """autoRetries=2 retries transient DownloadError with exponential backoff."""
    import time

    sleeps: list[float] = []
    original_sleep = time.sleep
    time.sleep = lambda s: sleeps.append(s)  # noqa: PLW2901

    class FakeYDL:
        call_count = 0

        def __init__(self, opts: dict) -> None:
            pass

        def download(self, urls: list[str]) -> None:
            FakeYDL.call_count += 1
            if FakeYDL.call_count < 3:
                raise yt_dlp.utils.DownloadError('HTTP error 429: Too Many Requests', None)
            return None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    import yt_dlp
    monkeypatch.setattr('yt_dlp.YoutubeDL', FakeYDL)

    from backend.downloader.runner import run_download
    from backend.schemas import AppSettings, CaptionSettings, DownloadSettings, MediaItem

    item = DownloadItem(
        id='t4', url='https://youtube.com/watch?v=t4', title='Test',
        status='queued', progress=0, downloadedBytes=0, totalBytes=None,
        speedBps=None, etaSec=None,
        settings=DownloadSettings(mode='video+audio', quality='1080p', format='mp4', bitrate=192, captions=CaptionSettings()),
        priority=1,
    )
    settings = AppSettings(
        downloadDir='/tmp/dl', maxConcurrent=3, defaultQuality='1080p',
        defaultFormat='mp4', speedLimitKbps=None, autoRetries=2,
        collisionMode='rename', keepPartOnFail=True, cookiesBrowser='none',
    )
    run_download(item=item, extras=None, settings=settings, temp_dir=Path('/tmp'),
                 pause_event=threading.Event(), cancel_event=threading.Event(),
                 on_progress=lambda _i: None)
    assert FakeYDL.call_count == 3, FakeYDL.call_count
    assert sleeps == [2.0, 4.0], sleeps  # 2^1, 2^2
    time.sleep = original_sleep


def test_runner_auto_retries_zero_no_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    """autoRetries=0 fails immediately on DownloadError."""
    import yt_dlp

    class FakeYDL:
        def __init__(self, opts: dict) -> None:
            pass

        def download(self, urls: list[str]) -> None:
            raise yt_dlp.utils.DownloadError('permanent failure', None)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr('yt_dlp.YoutubeDL', FakeYDL)

    from backend.downloader.runner import run_download
    from backend.schemas import AppSettings, CaptionSettings, DownloadSettings, MediaItem

    item = DownloadItem(
        id='t5', url='https://youtube.com/watch?v=t5', title='Test',
        status='queued', progress=0, downloadedBytes=0, totalBytes=None,
        speedBps=None, etaSec=None,
        settings=DownloadSettings(mode='video+audio', quality='1080p', format='mp4', bitrate=192, captions=CaptionSettings()),
        priority=1,
    )
    settings = AppSettings(
        downloadDir='/tmp/dl', maxConcurrent=3, defaultQuality='1080p',
        defaultFormat='mp4', speedLimitKbps=None, autoRetries=0,
        collisionMode='rename', keepPartOnFail=True, cookiesBrowser='none',
    )
    with pytest.raises(yt_dlp.utils.DownloadError):
        run_download(item=item, extras=None, settings=settings, temp_dir=Path('/tmp'),
                     pause_event=threading.Event(), cancel_event=threading.Event(),
                     on_progress=lambda _i: None)


# --------------------------------------------------------------------------- #
# processor.py helpers
# --------------------------------------------------------------------------- #

def test_processor_sanitize_filename() -> None:
    assert _sanitize_filename('a/b:c"d*e|f<g>h?') == 'abcdefgh'
    assert _sanitize_filename('   spaces   ') == 'spaces'
    assert _sanitize_filename('') == 'download'


def test_processor_collision_free_path(tmp_path: Path) -> None:
    (tmp_path / 'test.txt').write_text('x')
    p1 = _collision_free_path(tmp_path, 'test.txt')
    assert p1.name == 'test (1).txt'
    p1.write_text('y')
    p2 = _collision_free_path(tmp_path, 'test.txt')
    assert p2.name == 'test (2).txt'
    assert _collision_free_path(tmp_path, 'new.txt').name == 'new.txt'


def test_processor_build_filename() -> None:
    settings = DownloadSettings(
        mode='video+audio', quality='1080p', format='mp4', bitrate=192, captions=CaptionSettings()
    )
    assert _build_filename('my video', None, settings) == 'my video.mp4'
    assert _build_filename('weird/name*mp4', None, settings) == 'weirdnamemp4.mp4'
    extras = SingleExtras(fileName='custom.mkv')
    assert _build_filename('ignored', extras, settings) == 'custom.mp4'


def test_processor_even_rounding() -> None:
    assert _even(10) == 10
    assert _even(11) == 10
    assert _even(100.7) == 100


def test_processor_target_aspect() -> None:
    assert _target_aspect(FrameSizeSettings(fill='crop', aspect='original')) is None
    assert abs(_target_aspect(FrameSizeSettings(fill='crop', aspect='16:9')) - 16 / 9) < 1e-9
    assert abs(_target_aspect(FrameSizeSettings(fill='crop', aspect='custom', customW=9, customH=16)) - 9 / 16) < 1e-9


# --------------------------------------------------------------------------- #
# queue_manager.py — control actions + settings
# --------------------------------------------------------------------------- #

def _make_item(item_id: str, status: str = 'queued', priority: int = 100) -> MediaItem:
    return MediaItem(
        id=item_id,
        url=f'https://youtube.com/watch?v={item_id}',
        title=f'Video {item_id}',
        durationSec=120,
    )


def _make_request(item_id: str, status: str = 'queued') -> DownloadRequest:
    return DownloadRequest(
        item=_make_item(item_id),
        settings=DownloadSettings(mode='video+audio', quality='1080p', format='mp4', bitrate=192),
    )


def _make_settings(**overrides) -> AppSettings:
    data = dict(
        downloadDir=str(Path.home() / 'Downloads' / 'Down4More'),
        maxConcurrent=3,
        defaultQuality='1080p',
        defaultFormat='mp4',
        autoRetries=3,
        speedLimitKbps=None,
        collisionMode='rename',
        keepPartOnFail=True,
        cookiesBrowser='none',
    )
    data.update(overrides)
    return AppSettings(**data)


@pytest.fixture
def qm(monkeypatch: pytest.MonkeyPatch) -> DownloadQueueManager:
    """In-memory DB queue manager with yt-dlp/ffmpeg stubbed out."""
    db = Database(':memory:')
    mgr = DownloadQueueManager(db=db, on_change=lambda: None)

    # Stub out run_download / process_media so no network or ffmpeg is used.
    def fake_run_download(*args, **kwargs):
        return []

    def fake_process_media(*args, **kwargs):
        return Path('/tmp/fake_output.mp4')

    monkeypatch.setattr('backend.downloader.queue_manager.run_download', fake_run_download)
    monkeypatch.setattr('backend.downloader.queue_manager.process_media', fake_process_media)
    return mgr  # type: ignore[return-value]


def _insert_item(
    db: Database,
    item_id: str,
    status: str,
    part_path: str | None = None,
    priority: int = 100,
    extras=None,
) -> None:
    """Insert a DownloadItem directly (bypassing enqueue's thread start)."""
    item = DownloadItem(
        id=item_id,
        url=f'https://youtube.com/watch?v={item_id}',
        title=f'Video {item_id}',
        status=status,  # type: ignore[arg-type]
        progress=50 if status == 'downloading' else 0,
        downloadedBytes=1000,
        totalBytes=4000,
        speedBps=500000 if status == 'downloading' else None,
        etaSec=6 if status == 'downloading' else None,
        settings=DownloadSettings(mode='video+audio', quality='1080p', format='mp4', bitrate=192),
        priority=priority,
        error='Network error' if status == 'failed' else None,
        finishedAt='2026-01-01T00:00:00Z' if status in ('done', 'failed') else None,
    )
    db.upsert_download(item, part_path=part_path, extras=extras)


def test_queue_manager_enqueue_persists_items(qm: DownloadQueueManager) -> None:
    settings = _make_settings(maxConcurrent=2)
    qm.enqueue([_make_request('a'), _make_request('b')], settings)

    visible = qm._db.list_visible_downloads()
    assert {i.id for i in visible} == {'a', 'b'}
    # Settings were resolved by the resolver during enqueue.
    by_id = {i.id: i for i in visible}
    assert by_id['a'].settings.quality == '1080p'
    assert by_id['a'].settings.bitrate == 192


def test_queue_manager_respects_max_concurrent(qm: DownloadQueueManager) -> None:
    settings = _make_settings(maxConcurrent=2)
    qm.enqueue([_make_request('a')], settings)
    assert qm._semaphore is not None
    assert qm._current_max_concurrent == 2

    qm.update_settings(_make_settings(maxConcurrent=5))
    assert qm._current_max_concurrent == 5


def test_queue_manager_update_settings_live(qm: DownloadQueueManager) -> None:
    qm.update_settings(_make_settings(maxConcurrent=4, collisionMode='overwrite'))
    assert qm._settings is not None
    assert qm._settings.maxConcurrent == 4
    assert qm._settings.collisionMode == 'overwrite'


def test_queue_manager_control_pause_keeps_part(qm: DownloadQueueManager) -> None:
    db = qm._db
    _insert_item(db, 'a', 'downloading', part_path='/tmp/a.part')

    qm.control('pause', ['a'])
    rec = db.get_download_record('a')
    assert rec is not None
    assert rec[0].status == 'paused'
    assert rec[0].speedBps is None
    assert rec[2] == '/tmp/a.part'  # part_path preserved


def test_queue_manager_control_resume_queues_and_keeps_part(qm: DownloadQueueManager) -> None:
    db = qm._db
    _insert_item(db, 'a', 'paused', part_path='/tmp/a.part')

    qm.control('resume', ['a'])
    rec = db.get_download_record('a')
    assert rec is not None
    assert rec[0].status == 'queued'
    assert rec[2] == '/tmp/a.part'


def test_queue_manager_control_cancel_deletes_part(qm: DownloadQueueManager) -> None:
    db = qm._db
    _insert_item(db, 'a', 'downloading', part_path='/tmp/a.part')

    qm.control('cancel', ['a'])
    rec = db.get_download_record('a')
    assert rec is not None
    assert rec[0].status == 'failed'
    assert rec[0].error == 'Cancelled'
    assert rec[2] is None  # part_path cleared


def test_queue_manager_control_retry_queues_and_keeps_part(qm: DownloadQueueManager) -> None:
    db = qm._db
    _insert_item(db, 'a', 'failed', part_path='/tmp/a.part')

    qm.control('retry', ['a'])
    rec = db.get_download_record('a')
    assert rec is not None
    assert rec[0].status == 'queued'
    assert rec[0].progress == 0
    assert rec[0].error is None
    assert rec[0].finishedAt is None
    assert rec[2] == '/tmp/a.part'  # part preserved for continuedl


def test_queue_manager_control_remove_deletes_row_and_part(qm: DownloadQueueManager) -> None:
    db = qm._db
    _insert_item(db, 'a', 'downloading', part_path='/tmp/a.part')

    qm.control('remove', ['a'])
    assert db.get_download_record('a') is None
    assert db.list_visible_downloads() == []


def test_queue_manager_control_prioritize_lowers_priority(qm: DownloadQueueManager) -> None:
    db = qm._db
    _insert_item(db, 'a', 'queued', priority=100)
    _insert_item(db, 'b', 'queued', priority=200)

    qm.control('prioritize', ['b'])
    rec_b = db.get_download_record('b')
    assert rec_b is not None
    assert rec_b[0].priority < 100  # b moved ahead of a


def test_queue_manager_control_dismiss_hides_from_downloads(qm: DownloadQueueManager) -> None:
    db = qm._db
    _insert_item(db, 'a', 'done')

    qm.control('dismiss', ['a'])
    assert db.list_visible_downloads() == []
    assert len(db.list_history()) == 1


def test_queue_manager_on_change_called_after_state_update(
    qm: DownloadQueueManager,
) -> None:
    db = qm._db
    _insert_item(db, 'x', 'downloading')

    # Capture on_change invocations by wrapping.
    calls: list[int] = []
    original = qm._on_change
    qm._on_change = lambda: calls.append(1)  # type: ignore[method-assign]

    qm.control('pause', ['x'])
    assert len(calls) == 1
    qm._on_change = original


def test_queue_manager_enqueue_duplicate_video_creates_distinct_job(qm: DownloadQueueManager) -> None:
    db = qm._db
    _insert_item(db, 'd1', 'done')
    qm.control('dismiss', ['d1'])
    assert db.list_visible_downloads() == []

    req = DownloadRequest(item=_make_item('d1'), settings=_settings())
    qm.enqueue([req], _make_settings())
    visible = db.list_visible_downloads()
    assert [i.id for i in visible] == ['d1_2']
    assert visible[0].url == req.item.url


def test_queue_manager_resolve_settings_stored_in_item(qm: DownloadQueueManager) -> None:
    # item.catalog lacks '4k' -> resolver falls back to nearest lower ('1080p').
    catalog = DownloadOptionsCatalog(
        qualities=['1080p', '720p'],
        videoFormats=['mp4'],
        audioFormats=['mp3'],
        bitrates=[128],
    )
    item = _make_item('z')
    item.catalog = catalog
    req = DownloadRequest(
        item=item,
        settings=DownloadSettings(
            mode='video+audio', quality='2160p', format='mp4', bitrate=300, captions=CaptionSettings()
        ),
    )
    settings = _make_settings()
    qm.enqueue([req], settings)

    rec = qm._db.get_download_record('z')
    assert rec is not None
    assert rec[0].settings.quality == '1080p'  # nearest lower (2160p not in catalog)
    assert rec[0].settings.bitrate == 128  # nearest bitrate (300 -> 128)


def test_processor_moves_caption_sidecar_to_output(tmp_path: Path) -> None:
    from backend.downloader.processor import process_media

    temp_dir = tmp_path / 'temp'
    temp_dir.mkdir()
    out_dir = tmp_path / 'out'
    video = temp_dir / 'clip.mp4'
    video.write_bytes(b'video')
    sub = temp_dir / 'clip.en.srt'
    sub.write_text('1\n00:00:00,000 --> 00:00:01,000\nHello\n', encoding='utf-8')

    settings = DownloadSettings(
        mode='video+audio',
        quality='1080p',
        format='mp4',
        bitrate=192,
        captions=CaptionSettings(enabled=True, lang='en', auto=False, separateFile=True),
    )
    final_path = process_media([video], out_dir, 'My Clip', settings, extras=None)
    assert final_path == out_dir / 'My Clip.mp4'
    assert final_path.exists()
    sidecar = out_dir / 'My Clip.en.srt'
    assert sidecar.exists()
    assert 'Hello' in sidecar.read_text(encoding='utf-8')


def test_processor_embed_captions_uses_container_compatible_codec(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.downloader import processor as proc_mod

    recorded: list[list[str]] = []

    def fake_run_ffmpeg(args: list[str], label: str) -> None:
        recorded.append(args)
        Path(args[-1]).write_bytes(b'out')

    monkeypatch.setattr(proc_mod, '_run_ffmpeg', fake_run_ffmpeg)

    for fmt, expected_codec in (('mp4', 'mov_text'), ('webm', 'webvtt'), ('mkv', 'srt')):
        vid = tmp_path / f'clip.{fmt}'
        vid.write_bytes(b'v')
        sub = tmp_path / 'clip.en.srt'
        sub.write_text('1\n00:00:00,000 --> 00:00:01,000\nHi\n', encoding='utf-8')
        s = DownloadSettings(
            mode='video+audio',
            quality='1080p',
            format=fmt,
            bitrate=192,
            captions=CaptionSettings(enabled=True, lang='en', auto=False, separateFile=False),
        )
        out_dir = tmp_path / f'out_{fmt}'
        out_dir.mkdir(parents=True, exist_ok=True)
        out = proc_mod._embed_captions(vid, s, out_dir)
        assert out.suffix == f'.{fmt}'
        assert expected_codec in recorded[-1]


def test_queue_manager_preserves_temp_dir_on_pause_and_keep_part_on_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.downloader import queue_manager as qm_mod

    monkeypatch.setattr(qm_mod, 'TEMP_ROOT', tmp_path / 'temp')
    db = Database(':memory:')
    manager = DownloadQueueManager(db=db, on_change=lambda: None)
    manager._settings = _make_settings()
    manager._settings.downloadDir = str(tmp_path / 'out')
    manager._settings.keepPartOnFail = True

    _insert_item(db, 'p1', 'queued')
    manager._pause_events['p1'] = threading.Event()
    manager._cancel_events['p1'] = threading.Event()

    def fake_pause(**kwargs) -> list[Path]:
        kwargs['temp_dir'].mkdir(parents=True, exist_ok=True)
        (kwargs['temp_dir'] / 'video.part').write_bytes(b'partial')
        raise DownloadPaused()

    monkeypatch.setattr(qm_mod, 'run_download', fake_pause)
    manager._process_job('p1')
    assert (tmp_path / 'temp' / 'p1' / 'video.part').exists()

    _insert_item(db, 'f1', 'queued')
    manager._pause_events['f1'] = threading.Event()
    manager._cancel_events['f1'] = threading.Event()

    def fake_fail(**kwargs) -> list[Path]:
        kwargs['temp_dir'].mkdir(parents=True, exist_ok=True)
        (kwargs['temp_dir'] / 'video.part').write_bytes(b'partial')
        raise RuntimeError('network drop')

    monkeypatch.setattr(qm_mod, 'run_download', fake_fail)
    manager._process_job('f1')
    assert (tmp_path / 'temp' / 'f1' / 'video.part').exists()


def test_create_app_wires_default_queue_manager() -> None:
    from fastapi.testclient import TestClient

    from backend.main import create_app

    app = create_app(db=Database(':memory:'))
    with TestClient(app):
        assert isinstance(app.state.queue_manager, DownloadQueueManager)


def test_runner_prefers_existing_postprocessed_merged_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.downloader.runner import run_download

    merged_file = tmp_path / 'clip.mp4'

    class FakeYDL:
        def __init__(self, opts: dict) -> None:
            self.opts = opts

        def __enter__(self) -> 'FakeYDL':
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def download(self, urls: list[str]) -> None:
            v_part = tmp_path / 'clip.f396.mp4'
            a_part = tmp_path / 'clip.f140.m4a'
            v_part.write_bytes(b'v')
            a_part.write_bytes(b'a')
            for hook in self.opts['progress_hooks']:
                hook({'status': 'finished', 'filename': str(v_part)})
                hook({'status': 'finished', 'filename': str(a_part)})
            # Merger produces merged_file and removes intermediate stream files.
            v_part.unlink()
            a_part.unlink()
            merged_file.write_bytes(b'merged')
            for hook in self.opts['postprocessor_hooks']:
                hook({'status': 'finished', 'info_dict': {'filepath': str(merged_file)}})

    monkeypatch.setattr(yt_dlp, 'YoutubeDL', FakeYDL)
    dl_item = DownloadItem(
        **_make_item('m1').model_dump(),
        status='queued',
        progress=0,
        downloadedBytes=0,
        settings=_settings(),
        priority=0,
    )
    result = run_download(
        item=dl_item,
        extras=None,
        settings=_make_settings(),
        temp_dir=tmp_path,
        pause_event=threading.Event(),
        cancel_event=threading.Event(),
        on_progress=lambda _: None,
    )
    assert result == [merged_file]


def test_runner_combines_video_and_audio_stream_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.downloader.runner import run_download

    info_dict = {
        'requested_formats': [
            {'filesize': 80_000},
            {'filesize': 20_000},
        ]
    }
    updates: list[tuple[str, float, int]] = []

    class FakeYDL:
        def __init__(self, opts: dict) -> None:
            self.opts = opts

        def __enter__(self) -> 'FakeYDL':
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def download(self, urls: list[str]) -> None:
            v_part = str(tmp_path / 'v.mp4')
            a_part = str(tmp_path / 'a.m4a')
            hook = self.opts['progress_hooks'][0]
            hook({'status': 'downloading', 'filename': v_part, 'downloaded_bytes': 40_000, 'total_bytes': 80_000, 'info_dict': info_dict})
            hook({'status': 'finished', 'filename': v_part, 'downloaded_bytes': 80_000, 'total_bytes': 80_000, 'info_dict': info_dict})
            hook({'status': 'downloading', 'filename': a_part, 'downloaded_bytes': 10_000, 'total_bytes': 20_000, 'info_dict': info_dict})
            hook({'status': 'finished', 'filename': a_part, 'downloaded_bytes': 20_000, 'total_bytes': 20_000, 'info_dict': info_dict})

    monkeypatch.setattr(yt_dlp, 'YoutubeDL', FakeYDL)
    dl_item = DownloadItem(
        **_make_item('m2').model_dump(),
        status='queued',
        progress=0,
        downloadedBytes=0,
        totalBytes=100_000,
        settings=_settings(),
        priority=0,
    )
    run_download(
        item=dl_item,
        extras=None,
        settings=_make_settings(),
        temp_dir=tmp_path,
        pause_event=threading.Event(),
        cancel_event=threading.Event(),
        on_progress=lambda u: updates.append((u.status, u.progress, u.downloadedBytes)),
    )
    assert updates == [
        ('downloading', 40.0, 40_000),
        ('downloading', 80.0, 80_000),
        ('downloading', 90.0, 90_000),
        ('downloading', 100.0, 100_000),
    ]


def test_processor_split_clips_handles_overlapping_segments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.downloader import processor
    from backend.schemas import TrimSegment

    src = tmp_path / 'merged.mp4'
    src.write_bytes(b'video')
    ffmpeg_calls: list[list[str]] = []

    def fake_run_ffmpeg(args: list[str], label: str) -> None:
        ffmpeg_calls.append(args)
        Path(args[-1]).write_bytes(b'clip')

    monkeypatch.setattr(processor, '_run_ffmpeg', fake_run_ffmpeg)

    clips = processor._split_clips(
        [src],
        [
            TrimSegment(startSec=0, endSec=15),
            TrimSegment(startSec=10, endSec=25),
            TrimSegment(startSec=40, endSec=50),
        ],
        tmp_path,
        'mp4',
    )
    assert len(clips) == 3
    # Merged ranges: [0..25] (0..25 in merged) and [40..50] (25..35 in merged)
    assert ffmpeg_calls[0][:4] == ['-ss', '0.0', '-t', '15.0']
    assert ffmpeg_calls[1][:4] == ['-ss', '10.0', '-t', '15.0']
    assert ffmpeg_calls[2][:4] == ['-ss', '25.0', '-t', '10.0']


def test_processor_multi_mode_joined_clips_gif_with_frame_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.downloader import processor
    from backend.schemas import FrameCropRegion, FrameSizeSettings, SingleExtras, TrimSegment

    temp_dir = tmp_path / 'tmp'
    out_dir = tmp_path / 'out'
    temp_dir.mkdir()
    src = temp_dir / 'vid.mp4'
    src.write_bytes(b'video')

    monkeypatch.setattr(processor, '_probe_dimensions', lambda _: (1920, 1080))

    def fake_run_ffmpeg(args: list[str], label: str) -> None:
        Path(args[-1]).write_bytes(label.encode())

    monkeypatch.setattr(processor, '_run_ffmpeg', fake_run_ffmpeg)

    extras = SingleExtras(
        fileName='Multi.mp4',
        trim=[TrimSegment(startSec=0, endSec=10), TrimSegment(startSec=5, endSec=15)],
        trimModes=['joined', 'clips', 'gif'],
        frameSize=FrameSizeSettings(
            fill='blur',
            aspect='9:16',
            crop=FrameCropRegion(x=0.25, y=0.0, width=0.5, height=1.0),
        ),
    )
    result = processor.process_media([src], out_dir, 'Multi', _settings(), extras)
    assert result == out_dir / 'Multi.mp4'
    assert (out_dir / 'Multi.mp4').exists()
    assert (out_dir / 'Multi (clip 1).mp4').exists()
    assert (out_dir / 'Multi (clip 1).gif').exists()
    assert (out_dir / 'Multi (clip 2).mp4').exists()
    assert (out_dir / 'Multi (clip 2).gif').exists()


def test_processor_gif_only_applies_frame_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.downloader import processor
    from backend.schemas import FrameCropRegion, FrameSizeSettings, SingleExtras

    temp_dir = tmp_path / 'tmp'
    out_dir = tmp_path / 'out'
    temp_dir.mkdir()
    src = temp_dir / 'vid.mp4'
    src.write_bytes(b'video')
    labels: list[str] = []

    monkeypatch.setattr(processor, '_probe_dimensions', lambda _: (1280, 720))

    def fake_run_ffmpeg(args: list[str], label: str) -> None:
        labels.append(label)
        Path(args[-1]).write_bytes(label.encode())

    monkeypatch.setattr(processor, '_run_ffmpeg', fake_run_ffmpeg)

    extras = SingleExtras(
        fileName='Clip.mp4',
        trim=None,
        trimModes=['gif'],
        frameSize=FrameSizeSettings(
            fill='black',
            aspect='1:1',
            crop=FrameCropRegion(x=0.1, y=0.1, width=0.8, height=0.8),
        ),
    )
    result = processor.process_media([src], out_dir, 'Clip', _settings(), extras)
    assert result == out_dir / 'Clip.gif'
    assert result.exists()
    assert 'black' in labels
    assert 'gif' in labels


def test_runner_auto_cookies_detects_browser_and_supports_brave(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.downloader.runner import detect_browser_from_headers, run_download

    assert detect_browser_from_headers('brave', 'Mozilla/5.0 Chrome/120.0.0.0') == 'brave'
    assert detect_browser_from_headers(None, 'Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0') == 'firefox'
    assert detect_browser_from_headers(None, 'Mozilla/5.0 Chrome/120.0.0.0 Safari/537.36 Edg/120.0.0.0') == 'edge'

    captured: dict = {}

    class FakeYDL:
        def __init__(self, opts: dict) -> None:
            captured.update(opts)

        def __enter__(self) -> 'FakeYDL':
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def download(self, urls: list[str]) -> None:
            pass

    monkeypatch.setattr(yt_dlp, 'YoutubeDL', FakeYDL)
    dl_item = DownloadItem(
        **_make_item('m3').model_dump(),
        status='queued',
        progress=0,
        downloadedBytes=0,
        totalBytes=None,
        settings=_settings(),
        priority=0,
    )
    auto_settings = AppSettings(
        downloadDir=str(tmp_path),
        maxConcurrent=1,
        defaultQuality='1080p',
        defaultFormat='mp4',
        ytdlpChannel='stable',
        autoRetries=0,
        speedLimitKbps=None,
        collisionMode='rename',
        keepPartOnFail=True,
        cookiesBrowser='auto',
    )
    run_download(
        item=dl_item,
        extras=None,
        settings=auto_settings,
        temp_dir=tmp_path,
        pause_event=threading.Event(),
        cancel_event=threading.Event(),
        on_progress=lambda _: None,
        detected_browser='brave',
    )
    assert captured.get('cookiesfrombrowser') == ('brave',)


def test_runner_trimmed_download_uses_section_outtmpl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.downloader.runner import run_download
    from backend.schemas import SingleExtras, TrimSegment

    captured: dict = {}

    class FakeYDL:
        def __init__(self, opts: dict) -> None:
            captured.update(opts)

        def __enter__(self) -> 'FakeYDL':
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def download(self, urls: list[str]) -> None:
            pass

    monkeypatch.setattr(yt_dlp, 'YoutubeDL', FakeYDL)
    dl_item = DownloadItem(
        **_make_item('m4').model_dump(),
        status='queued',
        progress=0,
        downloadedBytes=0,
        totalBytes=None,
        settings=_settings(),
        priority=0,
    )
    run_download(
        item=dl_item,
        extras=SingleExtras(
            fileName='Clip.mp4',
            trim=[TrimSegment(startSec=0, endSec=10), TrimSegment(startSec=25, endSec=40)],
            trimModes=['clips'],
        ),
        settings=AppSettings(
            downloadDir=str(tmp_path),
            maxConcurrent=1,
            defaultQuality='1080p',
            defaultFormat='mp4',
            ytdlpChannel='stable',
            autoRetries=0,
            speedLimitKbps=None,
            collisionMode='rename',
            keepPartOnFail=True,
        ),
        temp_dir=tmp_path,
        pause_event=threading.Event(),
        cancel_event=threading.Event(),
        on_progress=lambda _: None,
    )
    assert '%(section_start)s_%(section_end)s' in captured.get('outtmpl', '')


@pytest.mark.parametrize('mode', ['video+audio', 'video-only', 'audio-only'])
@pytest.mark.parametrize('trim_case', ['none', 'single', 'multi-disjoint', 'multi-overlap'])
@pytest.mark.parametrize('captions_mode', ['off', 'manual', 'auto'])
@pytest.mark.parametrize('cookies_browser', ['none', 'auto'])
def test_single_download_runner_combinations(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    trim_case: str,
    captions_mode: str,
    cookies_browser: str,
) -> None:
    from backend.downloader.runner import run_download
    from backend.schemas import CaptionSettings, SingleExtras, TrimSegment

    trim_map = {
        'none': None,
        'single': [TrimSegment(startSec=5, endSec=20)],
        'multi-disjoint': [
            TrimSegment(startSec=0, endSec=10),
            TrimSegment(startSec=20, endSec=30),
            TrimSegment(startSec=40, endSec=50),
        ],
        'multi-overlap': [
            TrimSegment(startSec=0, endSec=15),
            TrimSegment(startSec=10, endSec=25),
            TrimSegment(startSec=35, endSec=45),
        ],
    }
    expected_merged = {'none': 0, 'single': 1, 'multi-disjoint': 3, 'multi-overlap': 2}[trim_case]
    captured: dict = {}

    class FakeYDL:
        def __init__(self, opts: dict) -> None:
            captured.update(opts)

        def __enter__(self) -> 'FakeYDL':
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def download(self, urls: list[str]) -> None:
            ext = 'mp3' if mode == 'audio-only' else 'mp4'
            count = max(1, expected_merged)
            for idx in range(count):
                out = tmp_path / f'seg_{idx}.{ext}'
                out.write_bytes(b'data')
                for hook in captured.get('progress_hooks', []):
                    hook({'status': 'finished', 'filename': str(out), 'downloaded_bytes': 4, 'total_bytes': 4})

    monkeypatch.setattr(yt_dlp, 'YoutubeDL', FakeYDL)
    captions = (
        CaptionSettings(enabled=False)
        if captions_mode == 'off'
        else CaptionSettings(enabled=True, lang='en', auto=(captions_mode == 'auto'))
    )
    dl_item = DownloadItem(
        **_make_item('combo').model_dump(),
        status='queued',
        progress=0,
        downloadedBytes=0,
        totalBytes=None,
        settings=DownloadSettings(
            mode=mode,
            quality='1080p',
            format='mp3' if mode == 'audio-only' else 'mp4',
            bitrate=192,
            captions=captions,
        ),
        priority=0,
    )
    segs = trim_map[trim_case]
    result = run_download(
        item=dl_item,
        extras=SingleExtras(fileName='Combo.mp4', trim=segs, trimModes=['joined']) if segs else None,
        settings=AppSettings(
            downloadDir=str(tmp_path),
            maxConcurrent=1,
            defaultQuality='1080p',
            defaultFormat='mp4',
            ytdlpChannel='stable',
            autoRetries=0,
            speedLimitKbps=500 if mode == 'video+audio' else None,
            collisionMode='rename',
            keepPartOnFail=True,
            cookiesBrowser=cookies_browser,
        ),
        temp_dir=tmp_path,
        pause_event=threading.Event(),
        cancel_event=threading.Event(),
        on_progress=lambda _: None,
        detected_browser='brave',
    )
    assert len(result) == max(1, expected_merged)
    if expected_merged > 0:
        assert '%(section_start)s_%(section_end)s' in captured['outtmpl']
        assert captured.get('force_keyframes_at_cuts') is True
    else:
        assert '%(section_start)s' not in captured['outtmpl']
    if cookies_browser == 'auto':
        assert captured.get('cookiesfrombrowser') == ('brave',)
    else:
        assert 'cookiesfrombrowser' not in captured


@pytest.mark.parametrize('mode', ['video+audio', 'audio-only'])
@pytest.mark.parametrize('trim_case', ['none', 'single', 'multi-disjoint', 'multi-overlap'])
@pytest.mark.parametrize(
    'trim_modes',
    [['joined'], ['clips'], ['gif'], ['joined', 'clips'], ['joined', 'clips', 'gif'], ['clips', 'gif']],
)
@pytest.mark.parametrize('fill_kind', [None, 'crop', 'black', 'blur', 'custom'])
@pytest.mark.parametrize('captions_mode', ['off', 'embed', 'sidecar'])
def test_single_download_processor_combinations(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    trim_case: str,
    trim_modes: list[str],
    fill_kind: str | None,
    captions_mode: str,
) -> None:
    from backend.downloader import processor
    from backend.schemas import CaptionSettings, FrameCropRegion, FrameSizeSettings, SingleExtras, TrimSegment

    trim_map = {
        'none': None,
        'single': [TrimSegment(startSec=5, endSec=20)],
        'multi-disjoint': [
            TrimSegment(startSec=0, endSec=10),
            TrimSegment(startSec=20, endSec=30),
            TrimSegment(startSec=40, endSec=50),
        ],
        'multi-overlap': [
            TrimSegment(startSec=0, endSec=15),
            TrimSegment(startSec=10, endSec=25),
            TrimSegment(startSec=35, endSec=45),
        ],
    }
    segs = trim_map[trim_case]
    dl_count = {'none': 1, 'single': 1, 'multi-disjoint': 3, 'multi-overlap': 2}[trim_case]

    temp_dir = tmp_path / 'tmp'
    out_dir = tmp_path / 'out'
    temp_dir.mkdir()
    ext = 'mp3' if mode == 'audio-only' else 'mp4'

    inputs: list[Path] = []
    for i in range(dl_count):
        p = temp_dir / f'src_{i}.{ext}'
        p.write_bytes(b'media')
        inputs.append(p)
        if captions_mode != 'off':
            (temp_dir / f'src_{i}.en.srt').write_text('1\n00:00:00,000 --> 00:00:01,000\nhi\n')

    monkeypatch.setattr(processor, '_probe_dimensions', lambda _: (1280, 720))

    def fake_run_ffmpeg(args: list[str], label: str) -> None:
        Path(args[-1]).write_bytes(label.encode())

    monkeypatch.setattr(processor, '_run_ffmpeg', fake_run_ffmpeg)

    frame_size = None
    if fill_kind == 'custom':
        frame_size = FrameSizeSettings(
            fill='black',
            aspect='custom',
            customW=4,
            customH=5,
            crop=FrameCropRegion(x=0.1, y=0.1, width=0.8, height=0.8),
        )
    elif fill_kind is not None:
        frame_size = FrameSizeSettings(
            fill=fill_kind,
            aspect='1:1',
            crop=FrameCropRegion(x=0.1, y=0.1, width=0.8, height=0.8),
        )

    extras = SingleExtras(
        fileName=f'Combo.{ext}',
        trim=segs,
        trimModes=trim_modes,
        frameSize=frame_size,
    )
    settings = DownloadSettings(
        mode=mode,
        quality='1080p',
        format=ext,
        bitrate=192,
        captions=CaptionSettings(
            enabled=(captions_mode != 'off'),
            lang='en' if captions_mode != 'off' else None,
            separateFile=(captions_mode == 'sidecar'),
        ),
    )

    result = processor.process_media(inputs, out_dir, 'Combo', settings, extras)
    assert result.exists()

    created = {p.name for p in out_dir.iterdir()}
    seg_count = len(segs) if segs else 1
    if 'joined' in trim_modes:
        assert f'Combo.{ext}' in created
    if 'clips' in trim_modes:
        if seg_count > 1 or 'joined' in trim_modes:
            for idx in range(1, seg_count + 1):
                assert f'Combo (clip {idx}).{ext}' in created
        else:
            assert f'Combo.{ext}' in created
    if 'gif' in trim_modes and mode != 'audio-only':
        assert any(name.endswith('.gif') for name in created)
    if mode == 'audio-only':
        assert not any(name.endswith('.gif') for name in created)
