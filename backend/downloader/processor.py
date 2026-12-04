"""Person 3: FFmpeg post-processing (trim concat, frameSize crop/blur/black, captions, collision rename).

See `docs/backend-person-3-downloader.md` §5 for exact filter and clamping rules.
"""

from __future__ import annotations

from pathlib import Path

from ..schemas import DownloadSettings, SingleExtras


def process_media(
    input_paths: list[Path],
    output_dir: Path,
    base_name: str,
    settings: DownloadSettings,
    extras: SingleExtras | None,
) -> Path:
    """TODO (Person 3): Run ffmpeg post-processing and move final file(s) to `output_dir`.

    Rules:
    - Always clamp crop `x + w <= videoW`, `y + h <= videoH` and round `w`, `h` down to even (`& ~1`)
    - For 'blur'/'black', crop first then pad/boxblur to target aspect
    - Output `.srt` sidecar if `captions.separateFile` else embed into mp4/mkv/webm
    - Sanitize filename (`\\/:*?\"<>|`) and auto-rename collisions: `Name (1).ext`
    """
    raise NotImplementedError('Person 3: implement process_media')
