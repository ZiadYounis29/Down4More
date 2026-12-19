"""Embedded FastAPI/Uvicorn launcher for Android (Chaquopy)."""

from __future__ import annotations

import os
import threading

_started = False
_lock = threading.Lock()


def _wire_ffmpeg(files_dir: str, native_lib_dir: str) -> None:
    """Expose bundled libffmpeg.so as `ffmpeg` on PATH for yt-dlp and processor.py."""
    import sys

    ffmpeg_so = os.path.join(native_lib_dir, 'libffmpeg.so')
    if not os.path.isfile(ffmpeg_so):
        print(f'[down4more] libffmpeg.so not found at {ffmpeg_so}', file=sys.stderr)
        return
    bin_dir = os.path.join(files_dir, 'bin')
    os.makedirs(bin_dir, exist_ok=True)
    ffmpeg_link = os.path.join(bin_dir, 'ffmpeg')
    if os.path.lexists(ffmpeg_link):
        try:
            if os.path.realpath(ffmpeg_link) != os.path.realpath(ffmpeg_so):
                os.unlink(ffmpeg_link)
        except OSError:
            pass
    if not os.path.lexists(ffmpeg_link):
        try:
            os.symlink(ffmpeg_so, ffmpeg_link)
        except OSError as exc:
            print(f'[down4more] symlink failed: {exc}', file=sys.stderr)
    os.environ['DOWN4MORE_FFMPEG_BIN'] = ffmpeg_link
    ffprobe_so = os.path.join(native_lib_dir, 'libffprobe.so')
    if os.path.isfile(ffprobe_so):
        ffprobe_link = os.path.join(bin_dir, 'ffprobe')
        if os.path.lexists(ffprobe_link):
            try:
                if os.path.realpath(ffprobe_link) != os.path.realpath(ffprobe_so):
                    os.unlink(ffprobe_link)
            except OSError:
                pass
        if not os.path.lexists(ffprobe_link):
            try:
                os.symlink(ffprobe_so, ffprobe_link)
            except OSError as exc:
                print(f'[down4more] ffprobe symlink failed: {exc}', file=sys.stderr)
    current_ld = os.environ.get('LD_LIBRARY_PATH', '')
    if native_lib_dir not in current_ld.split(os.pathsep):
        os.environ['LD_LIBRARY_PATH'] = (
            f'{native_lib_dir}{os.pathsep}{current_ld}' if current_ld else native_lib_dir
        )
    current_path = os.environ.get('PATH', '')
    if bin_dir not in current_path.split(os.pathsep):
        os.environ['PATH'] = f'{bin_dir}{os.pathsep}{current_path}' if current_path else bin_dir
    print(f'[down4more] wired ffmpeg: {ffmpeg_link} -> {ffmpeg_so}', file=sys.stderr)


def start_server(
    db_path: str,
    download_dir: str,
    files_dir: str,
    native_lib_dir: str,
    port: int = 8000,
) -> None:
    """Start the Down4More FastAPI backend once on a daemon thread."""
    global _started
    with _lock:
        if _started:
            return
        _started = True

    _wire_ffmpeg(files_dir, native_lib_dir)
    os.environ['DOWN4MORE_DB_PATH'] = db_path
    os.environ['DOWN4MORE_DOWNLOAD_DIR'] = download_dir
    os.environ['DOWN4MORE_SHELL'] = 'android'

    def _run() -> None:
        import uvicorn
        from backend.main import app

        uvicorn.run(
            app,
            host='127.0.0.1',
            port=port,
            log_level='warning',
            access_log=False,
        )

    thread = threading.Thread(target=_run, name='down4more-uvicorn', daemon=True)
    thread.start()
