"""Person 2 package: yt-dlp metadata extraction and background playlist enrichment."""

from .service import YtDlpExtractorService
from .ydl_options import build_ydl_opts

__all__ = ['YtDlpExtractorService', 'build_ydl_opts']
