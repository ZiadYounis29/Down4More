"""Application settings & yt-dlp channel routes backed by SQLite."""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import urllib.request

from fastapi import APIRouter, HTTPException, Request

from ..schemas import AppSettings, AppSettingsPatch, YtdlpChannel, YtdlpStatus

router = APIRouter(prefix='/api', tags=['settings'])


def _installed_ytdlp_version() -> str | None:
    try:
        return importlib.metadata.version('yt-dlp')
    except importlib.metadata.PackageNotFoundError:
        return None


def _latest_ytdlp_version(channel: YtdlpChannel) -> str | None:
    """Fetch latest yt-dlp version for `channel` from PyPI (returns None if offline)."""
    try:
        with urllib.request.urlopen('https://pypi.org/pypi/yt-dlp/json', timeout=3) as resp:
            data = json.loads(resp.read().decode('utf-8'))
        if channel == 'stable':
            return data.get('info', {}).get('version')
        releases = list((data.get('releases') or {}).keys())
        return releases[-1] if releases else None
    except Exception:
        return None


@router.get('/settings', response_model=AppSettings)
def get_settings(request: Request) -> AppSettings:
    """Return persisted application settings."""
    return request.app.state.db.get_settings()


@router.put('/settings', response_model=AppSettings)
def update_settings(patch: AppSettingsPatch, request: Request) -> AppSettings:
    """Persist partial settings updates and notify the queue manager."""
    updated = request.app.state.db.update_settings(patch)
    qm = request.app.state.queue_manager
    if qm is not None:
        qm.update_settings(updated)
    return updated


def _version_key(version: str) -> tuple[int, ...]:
    """Parse dotted/numeric version parts so '2026.12.06' == '2026.12.6'."""
    return tuple(int(part) for part in re.findall(r'\d+', version))


@router.get('/settings/ytdlp', response_model=YtdlpStatus)
def get_ytdlp_status(request: Request) -> YtdlpStatus:
    """Return the configured yt-dlp channel, installed version, and update availability."""
    settings = request.app.state.db.get_settings()
    installed = _installed_ytdlp_version()
    latest = _latest_ytdlp_version(settings.ytdlpChannel)
    update_available = bool(
        latest and (installed is None or _version_key(latest) > _version_key(installed))
    )
    return YtdlpStatus(
        channel=settings.ytdlpChannel,
        version=installed,
        latestVersion=latest,
        updateAvailable=update_available,
    )


def _build_ytdlp_install_cmd(channel: YtdlpChannel) -> list[str]:
    """Build the package-manager command to switch yt-dlp to ``channel``."""
    if importlib.util.find_spec('pip') is not None:
        cmd = [sys.executable, '-m', 'pip', 'install', '--upgrade']
        if channel == 'nightly':
            cmd.append('--pre')
        else:
            cmd.append('--force-reinstall')
        cmd.append('yt-dlp')
        return cmd

    uv_bin = shutil.which('uv')
    if uv_bin:
        cmd = [uv_bin, 'pip', 'install', '--python', sys.executable, '--upgrade']
        if channel == 'nightly':
            cmd.append('--prerelease=allow')
        else:
            cmd.append('--reinstall')
        cmd.append('yt-dlp')
        return cmd

    raise HTTPException(
        status_code=500,
        detail='Neither pip nor uv is available to update yt-dlp.',
    )


@router.post('/settings/ytdlp-update', response_model=YtdlpStatus)
def switch_ytdlp_channel(channel: YtdlpChannel, request: Request) -> YtdlpStatus:
    """Install/upgrade yt-dlp to `stable` or `nightly` (`--pre`) and persist choice."""
    cmd = _build_ytdlp_install_cmd(channel)

    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise HTTPException(status_code=500, detail=proc.stderr.strip() or 'Failed to update yt-dlp.')

    request.app.state.db.update_settings(AppSettingsPatch(ytdlpChannel=channel))
    installed = _installed_ytdlp_version()
    return YtdlpStatus(
        channel=channel,
        version=installed,
        latestVersion=installed,
        updateAvailable=False,
        restartRequired='yt_dlp' in sys.modules,
    )
