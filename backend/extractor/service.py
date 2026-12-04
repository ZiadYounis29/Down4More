"""Person 2: yt-dlp extraction & background playlist enrichment service.

Implements `backend.schemas.ExtractorService`.
See `docs/backend-person-2-extractor.md` for full edge-case requirements.
"""

from __future__ import annotations

from typing import AsyncIterator

from ..schemas import EnrichmentPatch, FetchResult


class YtDlpExtractorService:
    """Extracts video/playlist metadata, stream sizes, aspectRatio, and captions."""

    def fetch_info(self, urls: list[str]) -> FetchResult:
        """TODO (Person 2): Extract single/playlist/batch FetchResult via yt-dlp.

        Requirements checklist:
        - Use `extract_flat='in_playlist'` for playlists (~1-2s load)
        - Reject live/upcoming streams (`is_live` / `live_status`) into `failed[]`
        - Populate `videoSizes`, `audioSizes`, `aspectRatio`, `captions` (`CaptionTrack[]`)
        - Return deduplicated union of `captions` on `FetchResult.catalog` for playlists
        - Cache results 5-10 min and retry transient HTTP 429 with exponential backoff
        """
        raise NotImplementedError('Person 2: implement YtDlpExtractorService.fetch_info')

    def prioritize_enrichment(self, ids: list[str]) -> None:
        """TODO (Person 2): Move chosen item IDs to the front of the 2-3 worker enrichment pool."""
        raise NotImplementedError('Person 2: implement YtDlpExtractorService.prioritize_enrichment')

    async def stream_enrichment(self) -> AsyncIterator[EnrichmentPatch]:
        """TODO (Person 2): Yield EnrichmentPatch updates as background workers finish items."""
        if False:  # pragma: no cover - keeps this an async generator stub
            yield EnrichmentPatch(id='')
        raise NotImplementedError('Person 2: implement YtDlpExtractorService.stream_enrichment')
