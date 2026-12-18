"""Tests for Person 1 FastAPI routes using in-memory DB and stubbed services."""

from fastapi.testclient import TestClient

from backend.core.db import Database
from backend.main import create_app
from backend.schemas import (
    AppSettings,
    DownloadAction,
    DownloadItem,
    DownloadOptionsCatalog,
    DownloadRequest,
    DownloadSettings,
    EnrichmentPatch,
    FetchResult,
    MediaItem,
)

CATALOG = DownloadOptionsCatalog(
    qualities=['1080p', '720p'],
    videoFormats=['mp4', 'mkv'],
    audioFormats=['mp3', 'm4a'],
    bitrates=[128, 192],
)


class StubExtractor:
    def __init__(self) -> None:
        self.prioritized: list[str] = []

    def fetch_info(self, urls: list[str]) -> FetchResult:
        return FetchResult(
            kind='single' if len(urls) == 1 else 'playlist',
            items=[MediaItem(id='v1', url=urls[0], title='Demo', thumbnailUrl=None, durationSec=90)],
            catalog=CATALOG,
            failed=[],
        )

    def prioritize_enrichment(self, ids: list[str]) -> None:
        self.prioritized = ids

    async def stream_enrichment(self):
        yield EnrichmentPatch(id='v1', sizeBytes=123456, aspectRatio=1.7778)


class StubQueueManager:
    def __init__(self) -> None:
        self.enqueued: list[DownloadRequest] = []
        self.controls: list[tuple[DownloadAction, list[str]]] = []
        self.updated_settings: AppSettings | None = None

    def enqueue(self, requests: list[DownloadRequest], settings: AppSettings) -> None:
        self.enqueued.extend(requests)

    def control(self, action: DownloadAction, ids: list[str]) -> None:
        self.controls.append((action, ids))

    def update_settings(self, settings: AppSettings) -> None:
        self.updated_settings = settings


def test_routes_end_to_end_wiring() -> None:
    db = Database(':memory:')
    extractor = StubExtractor()
    qm = StubQueueManager()
    app = create_app(db=db, extractor=extractor, queue_manager=qm)

    with TestClient(app) as client:
        assert client.get('/api/health').json() == {'status': 'ok'}

        # Fetch + prioritize
        res = client.post('/api/fetch', json={'urls': ['https://youtube.com/watch?v=1']})
        assert res.status_code == 200
        assert res.json()['kind'] == 'single'

        assert client.post('/api/fetch/prioritize', json={'ids': ['v1']}).status_code == 204
        assert extractor.prioritized == ['v1']

        enrich_res = client.get('/api/fetch/enrich')
        assert enrich_res.status_code == 200
        assert '"id": "v1"' in enrich_res.text and '"sizeBytes": 123456' in enrich_res.text

        # Start downloads + control
        req_payload = {
            'requests': [
                {
                    'item': {'id': 'v1', 'url': 'https://youtube.com/watch?v=1', 'title': 'Demo'},
                    'settings': {'mode': 'video+audio', 'quality': '1080p', 'format': 'mp4', 'bitrate': 192},
                }
            ]
        }
        assert client.post('/api/downloads', json=req_payload).status_code == 204
        assert len(qm.enqueued) == 1

        assert client.post('/api/downloads/control', json={'action': 'pause', 'ids': ['v1']}).status_code == 204
        assert qm.controls == [('pause', ['v1'])]

        # History
        db.upsert_download(
            DownloadItem(
                id='h1',
                url='https://youtube.com/watch?v=h1',
                title='Finished Clip',
                status='done',
                progress=100,
                downloadedBytes=100,
                totalBytes=100,
                settings=DownloadSettings(mode='video+audio', quality='1080p', format='mp4', bitrate=192),
                priority=1,
                finishedAt='2026-12-04T12:00:00Z',
            )
        )
        hist = client.get('/api/history?q=finished').json()
        assert len(hist) == 1 and hist[0]['id'] == 'h1'

        # Settings & yt-dlp channel status
        put_res = client.put('/api/settings', json={'maxConcurrent': 4, 'ytdlpChannel': 'nightly'})
        assert put_res.status_code == 200
        assert put_res.json()['maxConcurrent'] == 4
        assert put_res.json()['ytdlpChannel'] == 'nightly'
        assert qm.updated_settings is not None and qm.updated_settings.maxConcurrent == 4

        ytdlp_res = client.get('/api/settings/ytdlp')
        assert ytdlp_res.status_code == 200
        assert ytdlp_res.json()['channel'] == 'nightly'
        assert 'updateAvailable' in ytdlp_res.json()


def test_ytdlp_version_normalization(monkeypatch) -> None:
    from backend.api import routes_settings

    monkeypatch.setattr(routes_settings, '_installed_ytdlp_version', lambda: '2026.12.06')
    monkeypatch.setattr(routes_settings, '_latest_ytdlp_version', lambda _ch: '2026.12.6')

    app = create_app(db=Database(':memory:'), extractor=StubExtractor(), queue_manager=StubQueueManager())
    with TestClient(app) as client:
        res = client.get('/api/settings/ytdlp')
        assert res.status_code == 200
        assert res.json()['updateAvailable'] is False


def test_static_spa_serving_and_api_isolation(tmp_path, monkeypatch) -> None:
    web_dir = tmp_path / 'browser'
    web_dir.mkdir()
    (web_dir / 'index.html').write_text('<html><body>Down4More SPA</body></html>')
    (web_dir / 'asset.js').write_text('console.log("ok");')

    monkeypatch.setenv('DOWN4MORE_STATIC_DIR', str(web_dir))
    app = create_app(db=Database(':memory:'), extractor=StubExtractor(), queue_manager=StubQueueManager())
    with TestClient(app) as client:
        assert client.get('/').text == '<html><body>Down4More SPA</body></html>'
        assert client.get('/single').text == '<html><body>Down4More SPA</body></html>'
        assert client.get('/asset.js').text == 'console.log("ok");'
        assert client.get('/api/missing-endpoint').status_code == 404
        assert client.get('/api/health').json() == {'status': 'ok'}


def test_desktop_handoff_and_extension_cors(monkeypatch) -> None:
    monkeypatch.setenv('DOWN4MORE_SHELL', 'electron')
    app = create_app(db=Database(':memory:'), extractor=StubExtractor(), queue_manager=StubQueueManager())
    with TestClient(app) as client:
        status_res = client.get('/api/desktop/status')
        assert status_res.status_code == 200
        assert status_res.json() == {'shell': 'electron', 'electronConnected': False}

        open_res = client.post('/api/desktop/open', json={'urls': ['https://youtube.com/watch?v=1']})
        assert open_res.status_code == 200
        assert open_res.json() == {'delivered': 0}

        cors_res = client.options(
            '/api/fetch',
            headers={
                'Origin': 'chrome-extension://abcdefghijklmnop',
                'Access-Control-Request-Method': 'POST',
                'Access-Control-Request-Headers': 'content-type',
            },
        )
        assert cors_res.status_code == 200
        assert cors_res.headers.get('access-control-allow-origin') == 'chrome-extension://abcdefghijklmnop'
