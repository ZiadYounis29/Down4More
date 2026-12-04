"""Small SSE formatting and response helpers shared by fetch and download streams."""

from __future__ import annotations

import json
from typing import Any, AsyncIterator

from fastapi.responses import StreamingResponse


def format_sse(payload: Any) -> str:
    """Serialize a JSON-compatible payload as a Server-Sent Events frame."""
    return f'data: {json.dumps(payload)}\n\n'


def sse_response(generator: AsyncIterator[str]) -> StreamingResponse:
    """Wrap an async SSE string generator with standard no-cache streaming headers."""
    return StreamingResponse(
        generator,
        media_type='text/event-stream',
        headers={'Cache-Control': 'no-cache', 'Connection': 'keep-alive'},
    )
