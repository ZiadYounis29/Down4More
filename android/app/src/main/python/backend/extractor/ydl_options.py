"""Centralized yt-dlp options builder (Person 2).

Keep all yt-dlp option construction here so future features like
`cookies_from_browser` in v2 can be enabled in one place without refactoring.
"""

from __future__ import annotations

import functools
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any


def _node_major_version(path: Path) -> int:
    """Return Node.js major version, or 0 if it cannot be determined."""
    try:
        out = subprocess.check_output([str(path), '--version'], text=True, timeout=2).strip()
        return int(out.lstrip('v').split('.')[0])
    except Exception:
        return 0


def _find_node_binary() -> str | None:
    """Locate a Node.js >= 20 binary even when launched from a GUI without shell PATH."""
    home = Path.home()
    candidates: list[Path] = []
    which_node = shutil.which('node')
    if which_node:
        candidates.append(Path(which_node))

    nvm_dir = Path(os.environ.get('NVM_DIR', home / '.nvm')) / 'versions' / 'node'
    if nvm_dir.is_dir():
        candidates.extend(sorted(nvm_dir.glob('*/bin/node'), reverse=True))

    for base in (home / '.local' / 'share' / 'fnm' / 'node-versions', home / '.fnm' / 'node-versions'):
        if base.is_dir():
            candidates.extend(sorted(base.glob('*/installation/bin/node'), reverse=True))

    candidates.extend([
        home / '.volta' / 'bin' / 'node',
        home / '.local' / 'bin' / 'node',
        Path('/usr/local/bin/node'),
        Path('/opt/homebrew/bin/node'),
    ])

    if os.name == 'nt':
        program_files = Path(os.environ.get('ProgramFiles', r'C:\Program Files'))
        local_app_data = Path(os.environ.get('LOCALAPPDATA', home / 'AppData' / 'Local'))
        candidates.extend([
            program_files / 'nodejs' / 'node.exe',
            local_app_data / 'Programs' / 'nodejs' / 'node.exe',
            Path(os.environ.get('NVM_SYMLINK', r'C:\nvm4w\nodejs')) / 'node.exe',
        ])

    seen: set[str] = set()
    existing: list[Path] = []
    for path in candidates:
        key = str(path)
        if key not in seen and path.is_file():
            seen.add(key)
            existing.append(path)

    for path in existing:
        if _node_major_version(path) >= 20:
            return str(path)
    return str(existing[0]) if existing else None


@functools.lru_cache(maxsize=1)
def _detect_js_runtimes() -> dict[str, dict[str, str]]:
    """Return available JS runtimes for yt-dlp EJS challenge solving."""
    runtimes: dict[str, dict[str, str]] = {}
    deno = shutil.which('deno')
    if deno:
        runtimes['deno'] = {'path': deno}
    node = _find_node_binary()
    if node:
        runtimes['node'] = {'path': node}
    bun = shutil.which('bun')
    if bun:
        runtimes['bun'] = {'path': bun}
    return runtimes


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
    js_runtimes = _detect_js_runtimes()
    if js_runtimes:
        opts['js_runtimes'] = js_runtimes
    ffmpeg_bin = os.environ.get('DOWN4MORE_FFMPEG_BIN')
    if ffmpeg_bin:
        opts['ffmpeg_location'] = ffmpeg_bin
    if extract_flat:
        opts['extract_flat'] = extract_flat
    if cookies_from_browser:
        # v2 hook: pass e.g. ('chrome',) when cookie auth is added later
        opts['cookiesfrombrowser'] = (cookies_from_browser,)
    if extra:
        opts.update(extra)
    return opts
