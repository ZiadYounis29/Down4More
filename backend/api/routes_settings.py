"""Application settings & yt-dlp channel routes backed by SQLite."""

from __future__ import annotations

import importlib.metadata
import json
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


@router.get('/settings/ytdlp', response_model=YtdlpStatus)
def get_ytdlp_status(request: Request) -> YtdlpStatus:
    """Return the configured yt-dlp channel, installed version, and update availability."""
    settings = request.app.state.db.get_settings()
    installed = _installed_ytdlp_version()
    latest = _latest_ytdlp_version(settings.ytdlpChannel)
    return YtdlpStatus(
        channel=settings.ytdlpChannel,
        version=installed,
        latestVersion=latest,
        updateAvailable=bool(latest and installed != latest),
    )


@router.post('/settings/ytdlp-update', response_model=YtdlpStatus)
def switch_ytdlp_channel(channel: YtdlpChannel, request: Request) -> YtdlpStatus:
    """Install/upgrade yt-dlp to `stable` or `nightly` (`--pre`) and persist choice."""
    cmd = [sys.executable, '-m', 'pip', 'install', '--upgrade']
    if channel == 'nightly':
        cmd.append('--pre')
    else:
        cmd.append('--force-reinstall')
    cmd.append('yt-dlp')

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
