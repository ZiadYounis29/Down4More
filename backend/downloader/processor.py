"""Person 3: FFmpeg post-processing (trim concat, frameSize crop/blur/black, captions, collision rename).

See `docs/backend-person-3-downloader.md` §5 for exact filter and clamping rules.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from ..schemas import DownloadSettings, SingleExtras, TrimSegment

_INVALID_FILENAME_CHARS = re.compile(r'[\\/*?:"<>|\x00-\x1f]')

# Target aspect ratios (width / height) for the aspect presets.
_ASPECT_MAP: dict[str, float] = {
    '16:9': 16 / 9,
    '21:9': 21 / 9,
    '4:5': 4 / 5,
    '9:16': 9 / 16,
    '1:1': 1.0,
    '4:3': 4 / 3,
}


def _even(n: float) -> int:
    """Round down to the nearest even integer (w & ~1)."""
    return int(n) & ~1


def _sanitize_filename(name: str) -> str:
    """Strip OS-invalid characters and collapse whitespace."""
    sanitized = _INVALID_FILENAME_CHARS.sub('', name)
    sanitized = re.sub(r'\s+', ' ', sanitized).strip()
    return sanitized or 'download'


def _collision_free_path(directory: Path, filename: str) -> Path:
    """Return a non-colliding path under ``directory``.

    Auto-renames ``Name.ext`` -> ``Name (1).ext`` -> ``Name (2).ext`` etc.
    """
    path = directory / filename
    if not path.exists():
        return path
    stem = Path(filename).stem
    suffix = Path(filename).suffix
    i = 1
    while True:
        candidate = directory / f'{stem} ({i}){suffix}'
        if not candidate.exists():
            return candidate
        i += 1


def _build_filename(base_name: str, extras: SingleExtras | None, settings: DownloadSettings) -> str:
    """Determine the output filename, ensuring the extension matches ``settings.format``."""
    if extras and extras.fileName:
        name = _sanitize_filename(extras.fileName)
    else:
        name = f'{_sanitize_filename(base_name)}.{settings.format}'

    # Force the extension to match the resolved format.
    stem = Path(name).stem
    return f'{stem}.{settings.format}'


def _probe_dimensions(path: Path) -> tuple[int, int]:
    """Probe video width/height via ffprobe. Returns (width, height)."""
    result = subprocess.run(
        [
            'ffprobe', '-v', 'error',
            '-select_streams', 'v:0',
            '-show_entries', 'stream=width,height',
            '-of', 'csv=p=0',
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    parts = result.stdout.strip().split(',')
    return int(parts[0]), int(parts[1])


def _run_ffmpeg(args: list[str], label: str) -> None:
    """Run an ffmpeg command, raising a clear error on failure."""
    try:
        subprocess.run(
            ['ffmpeg', '-y', *args],
            capture_output=True,
            text=True,
            check=True,
        )
    except subprocess.CalledProcessError as exc:
        tail = (exc.stderr or '').strip()[-500:]
        raise RuntimeError(f'ffmpeg {label} failed: {tail}') from exc


def _concat_segments(paths: list[Path], output_dir: Path) -> Path:
    """Concatenate multiple downloaded segment files into one using ffmpeg concat demuxer."""
    list_file = output_dir / '_concat_list.txt'
    with open(list_file, 'w') as f:
        for p in paths:
            # ffmpeg concat demuxer needs escaped single quotes around paths.
            f.write(f"file '{p}'\n")
    output = output_dir / '_concatenated.mp4'
    _run_ffmpeg(
        ['-f', 'concat', '-safe', '0', '-i', str(list_file), '-c', 'copy', str(output)],
        'concat',
    )
    list_file.unlink(missing_ok=True)
    return output


def _target_aspect(frame_size) -> float | None:
    """Return the target aspect ratio (W/H) or None for 'original'."""
    if frame_size.aspect == 'original':
        return None
    if frame_size.aspect == 'custom' and frame_size.customW and frame_size.customH:
        return float(frame_size.customW) / float(frame_size.customH)
    return _ASPECT_MAP.get(frame_size.aspect)


def _apply_frame_size(
    input_path: Path,
    frame_size,
    output_dir: Path,
) -> Path:
    """Apply crop / blur / black fill with even-pixel clamping.

    Returns the path to the processed file.
    """
    video_w, video_h = _probe_dimensions(input_path)
    crop = frame_size.crop

    # Normalized crop region (0..1) -> pixels, clamped to source bounds.
    if crop is None:
        cx, cy, cw, ch = 0, 0, video_w, video_h
    else:
        cx = max(0, _even(crop.x * video_w))
        cy = max(0, _even(crop.y * video_h))
        cw = _even(min(video_w - cx, crop.width * video_w))
        ch = _even(min(video_h - cy, crop.height * video_h))
        cw = max(2, cw)
        ch = max(2, ch)

    target = _target_aspect(frame_size)
    output = output_dir / f'_processed_{input_path.name}'

    if frame_size.fill == 'crop':
        # Just crop to the region.
        vf = f'crop={cw}:{ch}:{cx}:{cy}'
        _run_ffmpeg(['-i', str(input_path), '-vf', vf, '-c:a', 'copy', str(output)], 'crop')

    elif frame_size.fill == 'black':
        # Crop region first, then scale + pad to target aspect with black.
        if target is None:
            # No aspect target: just crop.
            vf = f'crop={cw}:{ch}:{cx}:{cy}'
            _run_ffmpeg(['-i', str(input_path), '-vf', vf, '-c:a', 'copy', str(output)], 'black-crop')
        else:
            crop_w, crop_h = cw, ch
            crop_aspect = crop_w / crop_h
            if crop_aspect > target:
                # Canvas is wider than target -> fit height, pad width.
                canvas_h = _even(crop_h)
                canvas_w = _even(canvas_h * target)
            else:
                canvas_w = _even(crop_w)
                canvas_h = _even(canvas_w / target)
            canvas_w = max(2, canvas_w)
            canvas_h = max(2, canvas_h)
            vf = (
                f'crop={cw}:{ch}:{cx}:{cy},'
                f'scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=decrease,'
                f'pad={canvas_w}:{canvas_h}:(ow-iw)/2:(oh-ih)/2:black'
            )
            _run_ffmpeg(['-i', str(input_path), '-vf', vf, '-c:a', 'copy', str(output)], 'black')

    elif frame_size.fill == 'blur':
        # Crop region first, then blurred background + scaled foreground overlay.
        if target is None:
            vf = f'crop={cw}:{ch}:{cx}:{cy}'
            _run_ffmpeg(['-i', str(input_path), '-vf', vf, '-c:a', 'copy', str(output)], 'blur-crop')
        else:
            canvas_w = _even(cw)
            canvas_h = _even(canvas_w / target) if target else _even(ch)
            canvas_w = max(2, canvas_w)
            canvas_h = max(2, canvas_h)
            vf = (
                f'[0:v]crop={cw}:{ch}:{cx}:{cy},scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=decrease[fg];'
                f'[0:v]crop={cw}:{ch}:{cx}:{cy},scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=increase,'
                f'crop={canvas_w}:{canvas_h},boxblur=20:5[bg];'
                f'[bg][fg]overlay=(W-w)/2:(H-h)/2'
            )
            _run_ffmpeg(['-i', str(input_path), '-filter_complex', vf, '-c:a', 'copy', str(output)], 'blur')

    else:
        # Unknown fill -> just copy.
        shutil.copy2(input_path, output)

    return output


_SUBTITLE_EXTS = ('.srt', '.vtt', '.ttml', '.ass')


def _find_subtitle_file(video_path: Path, lang: str | None) -> Path | None:
    """Locate a subtitle file produced by yt-dlp next to ``video_path``."""
    parent = video_path.parent
    stem = video_path.stem
    if lang:
        for ext in _SUBTITLE_EXTS:
            candidate = parent / f'{stem}.{lang}{ext}'
            if candidate.exists():
                return candidate
    for ext in _SUBTITLE_EXTS:
        candidate = video_path.with_suffix(ext)
        if candidate.exists():
            return candidate
    for ext in _SUBTITLE_EXTS:
        matches = sorted(parent.glob(f'*{ext}'))
        if matches:
            return matches[0]
    return None


def _write_caption_sidecar(video_path: Path, settings: DownloadSettings, final_video_path: Path) -> Path | None:
    """Move or convert yt-dlp's subtitle file to a .srt sidecar next to ``final_video_path``."""
    lang = settings.captions.lang or 'und'
    sidecar = final_video_path.with_suffix(f'.{lang}.srt')
    subtitle = _find_subtitle_file(video_path, settings.captions.lang)
    if subtitle is None:
        return None
    if subtitle.suffix.lower() == '.srt':
        shutil.move(str(subtitle), str(sidecar))
    else:
        _run_ffmpeg(['-i', str(subtitle), str(sidecar)], 'sidecar-srt')
        subtitle.unlink(missing_ok=True)
    return sidecar


def _embed_captions(video_path: Path, settings: DownloadSettings, output_dir: Path) -> Path:
    """Embed captions into the video container and return the processed path."""
    subtitle = _find_subtitle_file(video_path, settings.captions.lang)

    output = output_dir / f'_captioned_{video_path.name}'
    if subtitle is None:
        # No subtitle file to embed; just copy.
        shutil.copy2(video_path, output)
        return output

    codec = 'mov_text' if video_path.suffix.lower() == '.mp4' else 'srt'
    _run_ffmpeg(
        ['-i', str(video_path), '-i', str(subtitle), '-c', 'copy', '-c:s', codec,
         '-map', '0:v', '-map', '0:a', '-map', '1', str(output)],
        'embed-captions',
    )
    subtitle.unlink(missing_ok=True)
    return output


def process_media(
    input_paths: list[Path],
    output_dir: Path,
    base_name: str,
    settings: DownloadSettings,
    extras: SingleExtras | None,
) -> Path:
    """Run ffmpeg post-processing and move final file(s) to ``output_dir``.

    Rules:
    - Always clamp crop ``x + w <= videoW``, ``y + h <= videoH`` and round ``w``, ``h`` down to even (``& ~1``)
    - For 'blur'/'black', crop first then pad/boxblur to target aspect
    - Output `.srt` sidecar if ``captions.separateFile`` else embed into mp4/mkv/webm
    - Sanitize filename and auto-rename collisions: `Name (1).ext`
    """
    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. Determine the final output filename (sanitized + collision-free).
    filename = _build_filename(base_name, extras, settings)
    final_path = _collision_free_path(output_dir, filename)

    # 2. Concat multiple downloaded segments (multi-trim) into one file.
    working: Path = input_paths[0] if len(input_paths) == 1 else _concat_segments(input_paths, output_dir)

    # 3. Frame size post-processing (video modes only; audio-only ignores frameSize).
    if settings.mode != 'audio-only' and extras and extras.frameSize:
        working = _apply_frame_size(working, extras.frameSize, output_dir)

    # 4. Captions.
    if settings.captions.enabled:
        if settings.captions.separateFile:
            _write_caption_sidecar(working, settings, final_path)
        else:
            working = _embed_captions(working, settings, output_dir)

    # 5. Move the final processed file into place.
    if working != final_path:
        shutil.move(str(working), str(final_path))
        working = final_path

    return final_path
