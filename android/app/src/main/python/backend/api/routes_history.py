"""Download history route backed by SQLite."""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from ..schemas import DownloadItem

router = APIRouter(prefix='/api', tags=['history'])


@router.get('/history', response_model=list[DownloadItem])
def get_history(
    request: Request,
    q: str | None = Query(default=None, description='Optional case-insensitive title filter'),
) -> list[DownloadItem]:
    """Return completed and failed downloads newest-first."""
    return request.app.state.db.list_history(q)
