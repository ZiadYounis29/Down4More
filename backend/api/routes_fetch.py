"""Fetch & background-enrichment routes (wires to Person 2's ExtractorService)."""

from __future__ import annotations

import asyncio
from typing import AsyncIterator

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
import httpx

from ..core.sse import format_sse, sse_response
from ..schemas import FetchBody, FetchResult, PrioritizeFetchBody, model_dump_compat

router = APIRouter(prefix='/api', tags=['fetch'])


@router.post('/fetch', response_model=FetchResult)
def fetch_info(body: FetchBody, request: Request) -> FetchResult:
    """Extract metadata, stream sizes, and available options for 1+ URLs."""
    urls = [u.strip() for u in body.urls if u.strip()]
    if not urls:
        raise HTTPException(status_code=400, detail='At least one non-empty URL is required.')

    extractor = request.app.state.extractor
    if extractor is None:
        raise HTTPException(status_code=501, detail='ExtractorService is not wired yet.')
    return extractor.fetch_info(urls)


@router.post('/fetch/prioritize', status_code=204, response_model=None, response_class=Response)
def prioritize_fetch(body: PrioritizeFetchBody, request: Request):
    """Prioritize background playlist enrichment for the user's chosen item IDs."""
    extractor = request.app.state.extractor
    if extractor is not None and body.ids:
        extractor.prioritize_enrichment(body.ids)


@router.get('/fetch/enrich')
async def stream_enrichment(request: Request) -> StreamingResponse:
    """SSE stream emitting incremental EnrichmentPatch updates for playlist items."""
    extractor = request.app.state.extractor
    if extractor is None:
        raise HTTPException(status_code=501, detail='ExtractorService is not wired yet.')

    async def event_generator() -> AsyncIterator[str]:
        async for patch in extractor.stream_enrichment():
            if await request.is_disconnected():
                break
            yield format_sse(model_dump_compat(patch, mode='json'))

    return sse_response(event_generator())


def _get_preview_client(request: Request) -> httpx.AsyncClient:
    """Return a shared, keep-alive httpx client on app state for preview Range requests."""
    client = getattr(request.app.state, 'preview_http_client', None)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            follow_redirects=True,
            timeout=httpx.Timeout(connect=10.0, read=30.0, write=10.0, pool=10.0),
            limits=httpx.Limits(max_keepalive_connections=10, max_connections=20),
        )
        request.app.state.preview_http_client = client
    return client


async def _open_preview_upstream(
    client: httpx.AsyncClient,
    stream_url: str,
    base_headers: dict[str, str],
    range_header: str | None,
):
    """Open an upstream streaming GET with Range forwarding and clean timeout/error mapping."""
    req_headers = dict(base_headers)
    if range_header:
        req_headers['Range'] = range_header
    stream_ctx = client.stream('GET', stream_url, headers=req_headers)
    try:
        upstream = await stream_ctx.__aenter__()
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=504, detail='Preview stream timed out.') from exc
    except httpx.RequestError as exc:
        raise HTTPException(status_code=502, detail='Preview stream failed to connect.') from exc
    return stream_ctx, upstream


@router.get('/preview')
async def stream_preview(url: str, request: Request, refresh: bool = False) -> StreamingResponse:
    """Proxy the lowest-bandwidth muxed stream with HTTP Range support for trim scrubbing."""
    target_url = url.strip()
    if not target_url:
        raise HTTPException(status_code=400, detail='URL is required.')

    extractor = request.app.state.extractor
    if extractor is None or not hasattr(extractor, 'resolve_preview_stream'):
        raise HTTPException(status_code=501, detail='Preview streaming is not available.')

    try:
        stream_url, base_headers = await asyncio.to_thread(
            extractor.resolve_preview_stream, target_url, refresh=refresh
        )
    except Exception as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    range_header = request.headers.get('range')
    client = _get_preview_client(request)
    stream_ctx, upstream = await _open_preview_upstream(client, stream_url, base_headers, range_header)

    if upstream.status_code in (403, 410) and not refresh:
        await stream_ctx.__aexit__(None, None, None)
        try:
            stream_url, base_headers = await asyncio.to_thread(
                extractor.resolve_preview_stream, target_url, refresh=True
            )
        except Exception as exc:
            raise HTTPException(status_code=502, detail='Failed to refresh preview stream.') from exc
        stream_ctx, upstream = await _open_preview_upstream(client, stream_url, base_headers, range_header)

    resp_headers: dict[str, str] = {'Cache-Control': 'no-store'}
    for key in ('content-length', 'content-range', 'accept-ranges'):
        val = upstream.headers.get(key)
        if val:
            resp_headers[key.title()] = val
    if 'Accept-Ranges' not in resp_headers:
        resp_headers['Accept-Ranges'] = 'bytes'

    media_type = upstream.headers.get('content-type') or 'video/mp4'

    async def body_iter() -> AsyncIterator[bytes]:
        try:
            async for chunk in upstream.aiter_bytes(chunk_size=262144):
                if await request.is_disconnected():
                    break
                yield chunk
        except httpx.HTTPError:
            return
        finally:
            await stream_ctx.__aexit__(None, None, None)

    return StreamingResponse(
        body_iter(),
        status_code=upstream.status_code,
        headers=resp_headers,
        media_type=media_type,
    )
