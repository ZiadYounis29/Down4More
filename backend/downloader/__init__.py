"""Person 3 package: settings resolver, yt-dlp runner, ffmpeg processor, and queue manager."""

from .queue_manager import DownloadQueueManager

__all__ = ['DownloadQueueManager']
