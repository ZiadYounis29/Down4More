"""Download queue, control, and SSE progress routes (wires to Person 3's QueueManagerService)."""

from __future__ import annotations

import asyncio
from typing import AsyncIterator

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from ..core.sse import format_sse, sse_response
from ..downloader.runner import detect_browser_from_headers
from ..schemas import ControlBody, StartDownloadsBody, model_dump_compat

router = APIRouter(prefix='/api/downloads', tags=['downloads'])


class DownloadStreamHub:
    """Thread-safe fan-out hub notifying connected SSE clients of queue changes."""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subscribers: set[asyncio.Queue[None]] = set()

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue[None]:
        q: asyncio.Queue[None] = asyncio.Queue(maxsize=1)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[None]) -> None:
        self._subscribers.discard(q)

    def notify(self) -> None:
        """Wake all SSE subscribers; safe to call from worker threads or FastAPI loop."""
        if not self._subscribers:
            return
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._signal_all)
        else:
            self._signal_all()

    def _signal_all(self) -> None:
        for q in list(self._subscribers):
            if not q.full():
                q.put_nowait(None)


@router.post('', status_code=204, response_model=None, response_class=Response)
def start_downloads(body: StartDownloadsBody, request: Request):
    """Enqueue DownloadRequest items with current AppSettings."""
    if not body.requests:
        return
    qm = request.app.state.queue_manager
    if qm is None:
        raise HTTPException(status_code=501, detail='QueueManagerService is not wired yet.')
    settings = request.app.state.db.get_settings()
    if hasattr(qm, 'set_detected_browser'):
        detected = detect_browser_from_headers(
            request.headers.get('x-client-browser'),
            request.headers.get('user-agent'),
        )
        qm.set_detected_browser(detected)
    qm.enqueue(body.requests, settings)
    request.app.state.stream_hub.notify()


@router.post('/control', status_code=204, response_model=None, response_class=Response)
def control_downloads(body: ControlBody, request: Request):
    """Apply pause, resume, cancel, retry, remove, prioritize, or dismiss."""
    if not body.ids:
        return
    qm = request.app.state.queue_manager
    if qm is None:
        raise HTTPException(status_code=501, detail='QueueManagerService is not wired yet.')
    qm.control(body.action, body.ids)
    request.app.state.stream_hub.notify()


@router.get('/stream')
async def stream_downloads(request: Request) -> StreamingResponse:
    """SSE stream emitting visible DownloadItem[] snapshots."""
    db = request.app.state.db
    hub: DownloadStreamHub = request.app.state.stream_hub
    hub.bind_loop(asyncio.get_running_loop())

    async def event_generator() -> AsyncIterator[str]:
        q = hub.subscribe()
        try:
            # Emit initial snapshot immediately on connect
            yield _format_sse(db.list_visible_downloads())
            while not await request.is_disconnected():
                try:
                    await asyncio.wait_for(q.get(), timeout=15.0)
                    yield _format_sse(db.list_visible_downloads())
                except asyncio.TimeoutError:
                    # Keepalive comment prevents idle proxy/browser timeouts
                    yield ': keepalive\n\n'
        finally:
            hub.unsubscribe(q)

    return sse_response(event_generator())


def _format_sse(items: list) -> str:
    return format_sse([model_dump_compat(item, mode='json') for item in items])
