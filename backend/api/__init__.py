"""FastAPI route modules."""

from .routes_downloads import DownloadStreamHub, router as downloads_router
from .routes_fetch import router as fetch_router
from .routes_history import router as history_router
from .routes_settings import router as settings_router

__all__ = [
    'DownloadStreamHub',
    'downloads_router',
    'fetch_router',
    'history_router',
    'settings_router',
]
