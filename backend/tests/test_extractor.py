"""Tests for Person 2 (backend/extractor/)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
import yt_dlp

from backend.core.db import Database
from backend.extractor import YtDlpExtractorService, build_ydl_opts
from backend.extractor.service import _LiveStreamError, parse_video_info


def _sample_video_info(
    vid: str = 'v1',
    title: str = 'Sample Video',
    duration: int = 100,
    width: int = 1920,
    height: int = 1080,
) -> dict[str, Any]:
    return {
        'id': vid,
        'webpage_url': f'https://www.youtube.com/watch?v={vid}',
        'title': title,
        'thumbnail': f'https://img.youtube.com/vi/{vid}/hqdefault.jpg',
        'duration': duration,
        'channel': 'Demo Channel',
        'width': width,
        'height': height,
        'formats': [
            {'ext': 'mp4', 'vcodec': 'avc1', 'acodec': 'none', 'height': 1080, 'filesize': 20_000_000, 'tbr': 2000},
            {'ext': 'mp4', 'vcodec': 'avc1', 'acodec': 'none', 'height': 720, 'filesize_approx': 10_000_000, 'tbr': 1000},
            {'ext': 'webm', 'vcodec': 'vp9', 'acodec': 'none', 'height': 480, 'tbr': 500},
            {'ext': 'm4a', 'vcodec': 'none', 'acodec': 'mp4a', 'abr': 192, 'filesize': 2_400_000},
            {'ext': 'webm', 'vcodec': 'none', 'acodec': 'opus', 'abr': 128, 'filesize': 1_600_000},
        ],
        'subtitles': {
            'live_chat': [{'ext': 'json'}],
            'en': [{'name': 'English', 'ext': 'vtt'}],
        },
        'automatic_captions': {
            'en': [{'name': 'English (auto)', 'ext': 'vtt'}],
            'ar': [{'ext': 'vtt'}],
        },
    }


def test_build_ydl_opts_defaults_and_v2_cookies_hook() -> None:
    opts = build_ydl_opts(extract_flat='in_playlist')
    assert opts['extract_flat'] == 'in_playlist'
    assert 'cookiesfrombrowser' not in opts

    cookie_opts = build_ydl_opts(cookies_from_browser='chrome')
    assert cookie_opts['cookiesfrombrowser'] == ('chrome',)


def test_parse_video_info_sizes_aspect_captions_and_baseline() -> None:
    item, catalog = parse_video_info(_sample_video_info())
    assert item.id == 'v1'
    assert item.aspectRatio == round(1920 / 1080, 4)
    assert catalog.qualities == ['1080p', '720p', '480p']
    assert item.videoSizes == {
        '1080p': 20_000_000,
        '720p': 10_000_000,
        '480p': int((500 * 1000 / 8) * 100),
    }
    assert item.audioSizes is not None
    assert item.audioSizes[192] == 2_400_000
    assert item.audioSizes[128] == 1_600_000
    assert item.sizeBytes == 20_000_000 + 2_400_000

    assert catalog.captions is not None
    langs_auto = [(c.lang, c.auto) for c in catalog.captions]
    assert ('live_chat', False) not in langs_auto
    assert ('en', False) in langs_auto
    assert ('en', True) in langs_auto
    assert ('ar', True) in langs_auto
    # Manual captions appear before automatic captions.
    assert langs_auto.index(('en', False)) < langs_auto.index(('en', True))


def test_parse_video_info_rejects_live_and_upcoming() -> None:
    with pytest.raises(_LiveStreamError):
        parse_video_info({**_sample_video_info(), 'is_live': True})

    with pytest.raises(_LiveStreamError):
        parse_video_info({**_sample_video_info(), 'live_status': 'is_upcoming'})


def test_fetch_info_single_playlist_mixed_and_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeYDL:
        def __init__(self, opts: dict[str, Any]) -> None:
            self.opts = opts

        def __enter__(self) -> 'FakeYDL':
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def extract_info(self, url: str, download: bool = False) -> dict[str, Any]:
            if 'bad-private' in url:
                raise yt_dlp.utils.DownloadError('ERROR: Private video. Sign in if you have been granted access.')
            if 'live' in url:
                return {**_sample_video_info('lv'), 'live_status': 'is_live'}
            if 'playlist' in url:
                return {
                    'title': 'My Playlist',
                    'entries': [
                        {'id': 'p1', 'title': 'Track 1', 'duration': 60},
                        {'id': 'p2', 'title': 'Track 2', 'duration': 90},
                        {'id': 'p3', 'title': 'Live Entry', 'is_live': True},
                    ],
                }
            return _sample_video_info('s1', title='Single Clip')

    monkeypatch.setattr(yt_dlp, 'YoutubeDL', FakeYDL)
    svc = YtDlpExtractorService(backoff_base_sec=0.0)
    # Prevent background threads from running during this sync classification test.
    monkeypatch.setattr(svc, '_start_enrichment', lambda tasks: None)

    single = svc.fetch_info(['https://youtube.com/watch?v=s1'])
    assert single.kind == 'single'
    assert len(single.items) == 1
    assert single.items[0].title == 'Single Clip'
    assert single.failed == []

    mixed = svc.fetch_info([
        'https://youtube.com/playlist?list=PL1',
        'https://youtube.com/watch?v=bad-private',
        'https://youtube.com/watch?v=live',
    ])
    assert mixed.kind == 'playlist'
    assert [i.id for i in mixed.items] == ['p1', 'p2']
    assert len(mixed.failed) == 3
    assert any('Private or age-restricted' in f.reason for f in mixed.failed)
    assert any('Live streams are not supported' in f.reason for f in mixed.failed)


def test_fetch_info_retries_429_and_caches_results(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    class FlakyYDL:
        def __init__(self, opts: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> 'FlakyYDL':
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def extract_info(self, url: str, download: bool = False) -> dict[str, Any]:
            nonlocal calls
            calls += 1
            if calls < 3:
                raise yt_dlp.utils.DownloadError('HTTP Error 429: Too Many Requests')
            return _sample_video_info('cached1')

    monkeypatch.setattr(yt_dlp, 'YoutubeDL', FlakyYDL)
    svc = YtDlpExtractorService(auto_retries=3, backoff_base_sec=0.0, cache_ttl_sec=60.0)

    first = svc.fetch_info(['https://youtube.com/watch?v=cached1'])
    assert len(first.items) == 1
    assert calls == 3

    # Second call within TTL hits cache without calling yt_dlp again.
    second = svc.fetch_info(['https://youtube.com/watch?v=cached1'])
    assert len(second.items) == 1
    assert calls == 3


def test_prioritize_enrichment_and_stream_enrichment(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeYDL:
        def __init__(self, opts: dict[str, Any]) -> None:
            self.flat = bool(opts.get('extract_flat'))

        def __enter__(self) -> 'FakeYDL':
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def extract_info(self, url: str, download: bool = False) -> dict[str, Any]:
            if self.flat:
                return {
                    'title': 'Mix',
                    'entries': [
                        {'id': 'a', 'title': 'A', 'duration': 30},
                        {'id': 'b', 'title': 'B', 'duration': 40},
                        {'id': 'c', 'title': 'C', 'duration': 50},
                    ],
                }
            vid = url.split('=')[-1]
            return _sample_video_info(vid, title=f'Video {vid}')

    monkeypatch.setattr(yt_dlp, 'YoutubeDL', FakeYDL)
    svc = YtDlpExtractorService(max_workers=1, backoff_base_sec=0.0)

    # Test prioritize_enrichment drops unchosen IDs and reorders remaining ones.
    svc._pending.extend([('a', 'u=a'), ('b', 'u=b'), ('c', 'u=c')])
    svc.prioritize_enrichment(['c', 'a'])
    assert list(svc._pending) == [('c', 'u=c'), ('a', 'u=a')]
    svc._pending.clear()

    res = svc.fetch_info(['https://youtube.com/playlist?list=PLX'])
    assert res.kind == 'playlist'
    assert res.title == 'Mix'

    async def collect() -> list[str]:
        return [patch.id async for patch in svc.stream_enrichment()]

    enriched_ids = asyncio.run(collect())
    assert set(enriched_ids) == {'a', 'b', 'c'}


def test_parse_video_info_prefers_exact_filesize_over_hls_tbr() -> None:
    info = {
        'id': 'hls1',
        'webpage_url': 'https://www.youtube.com/watch?v=hls1',
        'title': 'HLS vs DASH',
        'duration': 1000,
        'formats': [
            # HLS stream with inflated tbr and no filesize
            {'ext': 'mp4', 'vcodec': 'vp09', 'acodec': 'none', 'height': 360, 'tbr': 500, 'filesize': None},
            # Actual DASH stream with exact filesize
            {'ext': 'mp4', 'vcodec': 'avc1', 'acodec': 'none', 'height': 360, 'tbr': 200, 'filesize': 25_000_000},
        ],
    }
    item, _ = parse_video_info(info)
    assert item.videoSizes == {'360p': 25_000_000}


def test_create_app_wires_default_extractor() -> None:
    from fastapi.testclient import TestClient

    from backend.main import create_app

    app = create_app(db=Database(':memory:'))
    with TestClient(app):
        assert isinstance(app.state.extractor, YtDlpExtractorService)


def test_resolve_preview_stream_picks_lowest_muxed_mp4(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeYDL:
        def __init__(self, opts: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> 'FakeYDL':
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def extract_info(self, url: str, download: bool = False) -> dict[str, Any]:
            return {
                'id': 'p1',
                'formats': [
                    {'url': 'https://cdn/1080.mp4', 'ext': 'mp4', 'vcodec': 'avc1', 'acodec': 'none', 'height': 1080, 'tbr': 2000},
                    {'url': 'https://cdn/720-mux.mp4', 'ext': 'mp4', 'vcodec': 'avc1', 'acodec': 'mp4a', 'height': 720, 'tbr': 900},
                    {'url': 'https://cdn/360-mux.mp4', 'ext': 'mp4', 'vcodec': 'avc1', 'acodec': 'mp4a', 'height': 360, 'tbr': 350},
                ],
                'http_headers': {'User-Agent': 'test'},
            }

    monkeypatch.setattr(yt_dlp, 'YoutubeDL', FakeYDL)
    svc = YtDlpExtractorService(backoff_base_sec=0.0)
    stream_url, headers = svc.resolve_preview_stream('https://example.com/v1')
    assert stream_url == 'https://cdn/360-mux.mp4'
    assert headers == {'User-Agent': 'test'}
