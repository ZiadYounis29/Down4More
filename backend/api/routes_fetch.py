"""Fetch & background-enrichment routes (wires to Person 2's ExtractorService)."""

from __future__ import annotations

from typing import AsyncIterator

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from ..core.sse import format_sse, sse_response
from ..schemas import FetchBody, FetchResult, PrioritizeFetchBody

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


@router.post('/fetch/prioritize', status_code=204)
def prioritize_fetch(body: PrioritizeFetchBody, request: Request) -> None:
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
            yield format_sse(patch.model_dump(mode='json'))

    return sse_response(event_generator())
