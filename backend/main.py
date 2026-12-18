"""FastAPI application entrypoint and dependency wiring for Down4More."""

from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from .api import (
    DownloadStreamHub,
    downloads_router,
    fetch_router,
    history_router,
    settings_router,
)
from .core import DEFAULT_DB_PATH, Database
from .core.sse import format_sse, sse_response
from .downloader import DownloadQueueManager
from .extractor import YtDlpExtractorService
from .schemas import ExtractorService, QueueManagerService

CORS_ORIGINS = [
    'http://localhost:4200',   # Angular dev server
    'http://127.0.0.1:4200',
    'capacitor://localhost',   # Capacitor iOS/Android
    'http://localhost',        # Capacitor Android WebView
]
CORS_ORIGIN_REGEX = r'^(chrome|moz|edge)-extension://.*$'


class DesktopOpenBody(BaseModel):
    urls: list[str] = Field(default_factory=list)


def create_app(
    *,
    db: Database | None = None,
    extractor: ExtractorService | None = None,
    queue_manager: QueueManagerService | None = None,
) -> FastAPI:
    """Build the FastAPI app with injectable services for clean testing and integration."""
    stream_hub = DownloadStreamHub()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owns_db = db is None
        database = db or Database(os.environ.get('DOWN4MORE_DB_PATH', DEFAULT_DB_PATH))
        app.state.db = database
        database.recover_interrupted()
        if app.state.extractor is None:
            app.state.extractor = YtDlpExtractorService(
                auto_retries=database.get_settings().autoRetries,
            )
        if app.state.queue_manager is None:
            app.state.queue_manager = DownloadQueueManager(
                db=database,
                on_change=stream_hub.notify,
            )
        yield
        preview_client = getattr(app.state, 'preview_http_client', None)
        if preview_client is not None and not preview_client.is_closed:
            await preview_client.aclose()
        if owns_db:
            database.close()

    app = FastAPI(title='Down4More Backend', version='0.1.0', lifespan=lifespan)
    app.state.db = db
    app.state.extractor = extractor
    app.state.queue_manager = queue_manager
    app.state.stream_hub = stream_hub
    desktop_subscribers: set[asyncio.Queue[dict[str, object]]] = set()

    app.add_middleware(
        CORSMiddleware,
        allow_origins=CORS_ORIGINS,
        allow_origin_regex=CORS_ORIGIN_REGEX,
        allow_credentials=True,
        allow_methods=['*'],
        allow_headers=['*'],
    )

    app.include_router(fetch_router)
    app.include_router(downloads_router)
    app.include_router(history_router)
    app.include_router(settings_router)

    @app.get('/api/health')
    def health() -> dict[str, str]:
        return {'status': 'ok'}

    @app.get('/api/desktop/status')
    def desktop_status() -> dict[str, object]:
        return {
            'shell': os.environ.get('DOWN4MORE_SHELL', 'web'),
            'electronConnected': len(desktop_subscribers) > 0,
        }

    @app.post('/api/desktop/open')
    async def desktop_open(body: DesktopOpenBody) -> dict[str, int]:
        urls = [u.strip() for u in body.urls if u.strip()]
        payload: dict[str, object] = {'urls': urls}
        for queue in list(desktop_subscribers):
            await queue.put(payload)
        return {'delivered': len(desktop_subscribers)}

    @app.get('/api/desktop/events')
    async def desktop_events(request: Request) -> StreamingResponse:
        queue: asyncio.Queue[dict[str, object]] = asyncio.Queue()
        desktop_subscribers.add(queue)

        async def event_generator() -> AsyncIterator[str]:
            try:
                yield format_sse({'type': 'connected'})
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        payload = await asyncio.wait_for(queue.get(), timeout=25.0)
                        yield format_sse(payload)
                    except asyncio.TimeoutError:
                        yield ': keepalive\n\n'
            finally:
                desktop_subscribers.discard(queue)

        return sse_response(event_generator())

    static_root = _resolve_static_dir()
    if static_root is not None:
        index_html = static_root / 'index.html'

        @app.get('/{full_path:path}', include_in_schema=False)
        def serve_spa(full_path: str) -> FileResponse:
            if full_path == 'api' or full_path.startswith('api/'):
                raise HTTPException(status_code=404, detail='Not Found')
            if full_path:
                candidate = (static_root / full_path).resolve()
                if candidate.is_relative_to(static_root) and candidate.is_file():
                    return FileResponse(candidate)
            return FileResponse(index_html)

    return app


def _resolve_static_dir() -> Path | None:
    """Return the built Angular browser directory if present, else None."""
    env_dir = os.environ.get('DOWN4MORE_STATIC_DIR')
    candidates = [
        Path(env_dir) if env_dir else None,
        Path(__file__).resolve().parent.parent / 'dist' / 'Down4More' / 'browser',
    ]
    for path in candidates:
        if path is not None and (path / 'index.html').is_file():
            return path.resolve()
    return None


app = create_app()
