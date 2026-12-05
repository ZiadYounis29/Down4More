"""Person 3: Per-video DownloadSettings fallback resolver.

See `docs/backend-person-3-downloader.md` §2 for exact fallback rules.
"""

from __future__ import annotations

import re

from ..schemas import CaptionSettings, DownloadOptionsCatalog, DownloadSettings


_QUALITY_RE = re.compile(r'^(\d+)')


def _quality_number(quality: str) -> int | None:
    """Extract the leading pixel height from a quality string like '1080p'."""
    m = _QUALITY_RE.match(quality.strip())
    return int(m.group(1)) if m else None


def _nearest_lower_quality(requested: str, available: list[str]) -> str | None:
    """Return the nearest lower quality in `available`, or the lowest above if none lower."""
    wanted = _quality_number(requested)
    if wanted is None:
        # Requested quality has no parseable number -> fall back to first available.
        return available[0] if available else None

    lower: list[tuple[int, str]] = []
    above: list[tuple[int, str]] = []
    for q in available:
        n = _quality_number(q)
        if n is None:
            continue
        if n <= wanted:
            lower.append((n, q))
        else:
            above.append((n, q))

    if lower:
        # Nearest lower = largest number <= wanted.
        lower.sort(key=lambda pair: pair[0])
        return lower[-1][1]
    if above:
        # None lower -> lowest available above.
        above.sort(key=lambda pair: pair[0])
        return above[0][1]
    return available[0] if available else None


def _nearest_bitrate(requested: int | None, available: list[int]) -> int | None:
    """Return the `catalog.bitrates` value closest to `requested`."""
    if requested is None or not available:
        return None
    return min(available, key=lambda b: (abs(b - requested), b))


def _resolve_quality(requested: DownloadSettings, catalog: DownloadOptionsCatalog) -> str | None:
    if requested.mode == 'audio-only':
        return None
    if requested.quality is None:
        return catalog.qualities[0] if catalog.qualities else None
    if requested.quality in catalog.qualities:
        return requested.quality
    return _nearest_lower_quality(requested.quality, catalog.qualities)


def _resolve_bitrate(requested: DownloadSettings, catalog: DownloadOptionsCatalog) -> int | None:
    if requested.mode == 'video-only':
        return None
    if requested.bitrate is None:
        return catalog.bitrates[0] if catalog.bitrates else None
    if requested.bitrate in catalog.bitrates:
        return requested.bitrate
    return _nearest_bitrate(requested.bitrate, catalog.bitrates)


def _resolve_format(requested: DownloadSettings, catalog: DownloadOptionsCatalog) -> str:
    valid = (
        catalog.audioFormats if requested.mode == 'audio-only' else catalog.videoFormats
    )
    if requested.format in valid:
        return requested.format
    return valid[0] if valid else requested.format


def _resolve_captions(
    requested: DownloadSettings,
    catalog: DownloadOptionsCatalog,
) -> CaptionSettings:
    caps = requested.captions
    if not caps.enabled:
        return CaptionSettings(enabled=False, separateFile=False)

    available = catalog.captions or []
    if available:
        # 1. Exact (lang, auto) match.
        exact = next(
            (
                c
                for c in available
                if c.lang == caps.lang and c.auto == caps.auto
            ),
            None,
        )
        if exact is not None:
            resolved = CaptionSettings(
                enabled=True,
                separateFile=caps.separateFile,
                lang=exact.lang,
                auto=exact.auto,
            )
        else:
            # 2. Same lang with opposite auto (manual <-> auto).
            swapped = next(
                (
                    c
                    for c in available
                    if c.lang == caps.lang and c.auto != caps.auto
                ),
                None,
            )
            if swapped is not None:
                resolved = CaptionSettings(
                    enabled=True,
                    separateFile=caps.separateFile,
                    lang=swapped.lang,
                    auto=swapped.auto,
                )
            else:
                # 3. Not found at all -> disable without failing.
                resolved = CaptionSettings(enabled=False, separateFile=False)
    else:
        # No caption tracks available -> disable without failing.
        resolved = CaptionSettings(enabled=False, separateFile=False)

    # audio-only + enabled -> force separateFile = True.
    if requested.mode == 'audio-only' and resolved.enabled:
        resolved.separateFile = True

    return resolved


def resolve_settings(
    requested: DownloadSettings,
    catalog: DownloadOptionsCatalog,
) -> DownloadSettings:
    """Resolve requested settings against a video's actual catalog.

    Rules:
    - quality: nearest lower in `catalog.qualities`, else lowest available above (None if audio-only)
    - bitrate: nearest in `catalog.bitrates` (None if video-only)
    - format: requested if valid for mode, else first valid format
    - captions: exact (lang, auto) -> same lang (manual <-> auto) -> disabled without failing
    - audio-only + captions.enabled -> force separateFile=True
    """
    return DownloadSettings(
        mode=requested.mode,
        quality=_resolve_quality(requested, catalog),
        format=_resolve_format(requested, catalog),
        bitrate=_resolve_bitrate(requested, catalog),
        captions=_resolve_captions(requested, catalog),
    )
