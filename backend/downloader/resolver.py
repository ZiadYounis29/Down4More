"""Person 3: Per-video DownloadSettings fallback resolver.

See `docs/backend-person-3-downloader.md` §2 for exact fallback rules.
"""

from __future__ import annotations

from ..schemas import DownloadOptionsCatalog, DownloadSettings


def resolve_settings(
    requested: DownloadSettings,
    catalog: DownloadOptionsCatalog,
) -> DownloadSettings:
    """TODO (Person 3): Resolve requested settings against a video's actual catalog.

    Rules:
    - quality: nearest lower in `catalog.qualities`, else lowest available above (None if audio-only)
    - bitrate: nearest in `catalog.bitrates` (None if video-only)
    - format: requested if valid for mode, else first valid format
    - captions: exact (lang, auto) -> same lang (manual <-> auto) -> disabled without failing
    - audio-only + captions.enabled -> force separateFile=True
    """
    raise NotImplementedError('Person 3: implement resolve_settings')
