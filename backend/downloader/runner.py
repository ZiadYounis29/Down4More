"""Person 3: Single-job yt-dlp download runner with progress_hooks and .part support.

See `docs/backend-person-3-downloader.md` §4 for exact options and trim rules.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

from ..schemas import DownloadItem, SingleExtras


def run_download(
    item: DownloadItem,
    extras: SingleExtras | None,
    temp_dir: Path,
    pause_event: threading.Event,
    cancel_event: threading.Event,
    on_progress: Callable[[DownloadItem], None],
) -> list[Path]:
    """TODO (Person 3): Execute yt-dlp for one item, returning downloaded temp file path(s).

    Rules:
    - Sort & merge overlapping `extras.trim` segments before `download_ranges` + `force_keyframes_at_cuts`
    - Always enable `continuedl=True` so paused/failed jobs resume from `.part`
    - Check `pause_event` and `cancel_event` inside `progress_hooks`
    """
    raise NotImplementedError('Person 3: implement run_download')
