"""Centralized yt-dlp options builder (Person 2).

Keep all yt-dlp option construction here so future features like
`cookies_from_browser` in v2 can be enabled in one place without refactoring.
"""

from __future__ import annotations

import shutil
from typing import Any


def build_ydl_opts(
    *,
    extract_flat: str | bool = False,
    cookies_from_browser: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build baseline yt-dlp options for extraction."""
    opts: dict[str, Any] = {
        'quiet': True,
        'no_warnings': True,
        'ignoreerrors': False,
        'socket_timeout': 15,
        'remote_components': ['ejs:github'],
    }
    if shutil.which('node'):
        opts['js_runtimes'] = {'node': {}}
    if extract_flat:
        opts['extract_flat'] = extract_flat
    if cookies_from_browser:
        # v2 hook: pass e.g. ('chrome',) when cookie auth is added later
        opts['cookiesfrombrowser'] = (cookies_from_browser,)
    if extra:
        opts.update(extra)
    return opts
