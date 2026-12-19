"""Person 3: FFmpeg post-processing (trim concat, frameSize crop/blur/black, captions, collision rename).

See `docs/backend-person-3-downloader.md` §5 for exact filter and clamping rules.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from ..schemas import DownloadSettings, SingleExtras, TrimSegment
from .runner import _merge_trim_segments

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
        err_lines = [
            ln.strip()
            for ln in (exc.stderr or '').splitlines()
            if ln.strip() and any(k in ln.lower() for k in ('error', 'invalid', 'failed', 'cannot', 'not found', 'unrecognized', 'unable', 'conversion'))
        ]
        summary = ' | '.join(err_lines[:4]) if err_lines else (exc.stderr or '').strip()[-500:]
        raise RuntimeError(f'ffmpeg {label} failed: {summary}') from exc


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


def _encode_args(input_path: Path, target_ext: str) -> list[str]:
    """Return fast video/audio encoding flags matching ``target_ext``."""
    ext = target_ext.lower().lstrip('.')
    in_ext = input_path.suffix.lower()
    if os.environ.get('DOWN4MORE_SHELL') == 'android':
        audio = ['-c:a', 'copy'] if in_ext != '.webm' else ['-c:a', 'aac', '-b:a', '192k']
        return ['-c:v', 'mpeg4', '-q:v', '4', '-pix_fmt', 'yuv420p', '-fps_mode', 'cfr', '-r', '30', *audio]
    if ext == 'webm':
        audio = ['-c:a', 'copy'] if in_ext == '.webm' else ['-c:a', 'libopus', '-b:a', '128k']
        return [
            '-c:v', 'libvpx-vp9', '-deadline', 'realtime', '-cpu-used', '4',
            '-row-mt', '1', '-crf', '30', '-b:v', '0', *audio,
        ]
    audio = ['-c:a', 'copy'] if in_ext != '.webm' else ['-c:a', 'aac', '-b:a', '192k']
    return ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', *audio]


def _trim_local_segments(
    src: Path,
    segments: list[TrimSegment],
    output_dir: Path,
    target_ext: str,
    *,
    is_audio: bool = False,
) -> list[Path]:
    """Trim local file into segment files on Android (where ffmpeg lacks https/tls).

    Uses stream copy (`-c copy`) with the source container extension so trimming
    works reliably for every codec without requiring JNI MediaCodec encoders.
    """
    merged = _merge_trim_segments(segments)
    out_ext = src.suffix.lstrip('.') or target_ext.lower().lstrip('.') or 'mp4'
    trimmed: list[Path] = []
    for idx, seg in enumerate(merged, start=1):
        duration = max(0.1, float(seg.endSec) - float(seg.startSec))
        out_file = output_dir / f'_android_trim_{idx}.{out_ext}'
        if is_audio:
            args = [
                '-ss', str(seg.startSec),
                '-t', str(duration),
                '-i', str(src),
                '-vn',
                '-c:a', 'copy',
                str(out_file),
            ]
        else:
            args = [
                '-ss', str(seg.startSec),
                '-t', str(duration),
                '-i', str(src),
                '-c', 'copy',
                '-avoid_negative_ts', 'make_zero',
                str(out_file),
            ]
        _run_ffmpeg(args, f'android-trim-{idx}')
        trimmed.append(out_file)
    return trimmed


def _apply_frame_size(
    input_path: Path,
    frame_size,
    output_dir: Path,
    target_ext: str | None = None,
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
    ext = (target_ext or input_path.suffix.lstrip('.') or 'mp4').lower()
    output = output_dir / f'_processed_{input_path.stem}.{ext}'
    enc_args = _encode_args(input_path, ext)

    if frame_size.fill == 'crop':
        # Just crop to the region.
        vf = f'crop={cw}:{ch}:{cx}:{cy}'
        _run_ffmpeg(['-i', str(input_path), '-vf', vf, *enc_args, str(output)], 'crop')

    elif frame_size.fill == 'black':
        # On Android, match the preview directly: black outside the selected region.
        if os.environ.get('DOWN4MORE_SHELL') == 'android':
            vf = (
                f'[0:v]crop={cw}:{ch}:{cx}:{cy}[fg];'
                f'[0:v]drawbox=x=0:y=0:w=iw:h=ih:color=black:t=fill[bg];'
                f'[bg][fg]overlay={cx}:{cy}'
            )
            _run_ffmpeg(['-i', str(input_path), '-filter_complex', vf, *enc_args, str(output)], 'black')
        elif target is None:
            # No aspect target: just crop.
            vf = f'crop={cw}:{ch}:{cx}:{cy}'
            _run_ffmpeg(['-i', str(input_path), '-vf', vf, *enc_args, str(output)], 'black-crop')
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
            _run_ffmpeg(['-i', str(input_path), '-vf', vf, *enc_args, str(output)], 'black')

    elif frame_size.fill == 'blur':
        # On Android, match the preview directly: blurred full frame outside the selected region.
        if os.environ.get('DOWN4MORE_SHELL') == 'android':
            bg_w = max(2, _even(video_w // 4))
            bg_h = max(2, _even(video_h // 4))
            vf = (
                f'[0:v]crop={cw}:{ch}:{cx}:{cy}[fg];'
                f'[0:v]scale={bg_w}:{bg_h}:flags=bilinear,boxblur=6:3,'
                f'scale={video_w}:{video_h}:flags=bilinear[bg];'
                f'[bg][fg]overlay={cx}:{cy}'
            )
            _run_ffmpeg(['-i', str(input_path), '-filter_complex', vf, *enc_args, str(output)], 'blur')
        elif target is None:
            vf = f'crop={cw}:{ch}:{cx}:{cy}'
            _run_ffmpeg(['-i', str(input_path), '-vf', vf, *enc_args, str(output)], 'blur-crop')
        else:
            canvas_w = _even(cw)
            canvas_h = _even(canvas_w / target) if target else _even(ch)
            canvas_w = max(2, canvas_w)
            canvas_h = max(2, canvas_h)
            blur_r = max(1, min(20, min(canvas_w, canvas_h) // 4 - 1))
            bg_w = max(2, _even(canvas_w // 4))
            bg_h = max(2, _even(canvas_h // 4))
            bg_blur = max(1, blur_r // 3)
            vf = (
                f'[0:v]crop={cw}:{ch}:{cx}:{cy},scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=decrease[fg];'
                f'[0:v]crop={cw}:{ch}:{cx}:{cy},scale={bg_w}:{bg_h}:force_original_aspect_ratio=increase,'
                f'crop={bg_w}:{bg_h},boxblur={bg_blur}:3,scale={canvas_w}:{canvas_h}:flags=bilinear[bg];'
                f'[bg][fg]overlay=(W-w)/2:(H-h)/2'
            )
            _run_ffmpeg(['-i', str(input_path), '-filter_complex', vf, *enc_args, str(output)], 'blur')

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


def _write_caption_sidecar(
    video_path: Path,
    settings: DownloadSettings,
    final_video_path: Path,
    subtitle_source: Path | None = None,
) -> Path | None:
    """Move or convert yt-dlp's subtitle file to a .srt sidecar next to ``final_video_path``."""
    lang = settings.captions.lang or 'und'
    sidecar = final_video_path.with_suffix(f'.{lang}.srt')
    subtitle = _find_subtitle_file(subtitle_source or video_path, settings.captions.lang)
    if subtitle is None:
        return None
    if subtitle.suffix.lower() == '.srt':
        shutil.move(str(subtitle), str(sidecar))
    else:
        _run_ffmpeg(['-i', str(subtitle), str(sidecar)], 'sidecar-srt')
        subtitle.unlink(missing_ok=True)
    return sidecar


def _subtitle_codec(target_ext: str) -> str:
    """Return the ffmpeg subtitle codec compatible with ``target_ext``."""
    ext = target_ext.lower().lstrip('.')
    if ext == 'mp4':
        return 'mov_text'
    if ext == 'webm':
        return 'webvtt'
    return 'srt'


def _embed_captions(
    video_path: Path,
    settings: DownloadSettings,
    output_dir: Path,
    subtitle_source: Path | None = None,
) -> Path:
    """Embed captions into the video container and return the processed path."""
    subtitle = _find_subtitle_file(subtitle_source or video_path, settings.captions.lang)
    target_ext = (settings.format or video_path.suffix.lstrip('.') or 'mp4').lower()
    in_ext = video_path.suffix.lower().lstrip('.')

    output = output_dir / f'_captioned_{video_path.stem}.{target_ext}'
    if subtitle is None:
        shutil.copy2(video_path, output)
        return output

    codec = _subtitle_codec(target_ext)
    if in_ext == target_ext or target_ext == 'mkv':
        va_args = ['-c:v', 'copy', '-c:a', 'copy']
    elif os.environ.get('DOWN4MORE_SHELL') == 'android' and target_ext == 'webm':
        # Bundled Android FFmpeg lacks libvpx/libopus, so mpeg4 cannot mux into webm.
        # Keep the video untouched and let caller preserve the .srt sidecar fallback.
        output = output_dir / f'_captioned_{video_path.stem}.{in_ext}'
        shutil.copy2(video_path, output)
        return output
    else:
        va_args = _encode_args(video_path, target_ext)

    _run_ffmpeg(
        [
            '-i', str(video_path), '-i', str(subtitle),
            *va_args, '-c:s', codec,
            '-map', '0:v?', '-map', '0:a?', '-map', '1:0',
            str(output),
        ],
        'embed-captions',
    )
    subtitle.unlink(missing_ok=True)
    return output


def _export_gif(source: Path, target: Path) -> Path:
    """Convert ``source`` video to an animated GIF at ``target``."""
    _run_ffmpeg(
        ['-i', str(source), '-vf', 'fps=15,scale=480:-1:flags=lanczos', '-loop', '0', str(target)],
        'gif',
    )
    return target


def _split_clips(
    input_paths: list[Path],
    segments: list[TrimSegment] | None,
    output_dir: Path,
    ext: str,
    *,
    fast_intermediate: bool = False,
) -> list[Path]:
    """Return one intermediate file per trimmed segment, handling overlapping ranges."""
    if not segments or len(segments) <= 1:
        return [input_paths[0] if len(input_paths) == 1 else _concat_segments(input_paths, output_dir)]
    if len(input_paths) == len(segments):
        return list(input_paths)

    source = input_paths[0] if len(input_paths) == 1 else _concat_segments(input_paths, output_dir)
    ordered = sorted(segments, key=lambda s: s.startSec)
    merged = _merge_trim_segments(ordered)

    # Map each merged interval to its start offset inside the concatenated `source`.
    merged_offsets: list[tuple[TrimSegment, float]] = []
    cursor = 0.0
    for m in merged:
        merged_offsets.append((m, cursor))
        cursor += max(0.0, m.endSec - m.startSec)

    clips: list[Path] = []
    for idx, seg in enumerate(ordered, start=1):
        clip_offset = 0.0
        for m, m_out_start in merged_offsets:
            if m.startSec - 1e-6 <= seg.startSec <= m.endSec + 1e-6:
                clip_offset = max(0.0, m_out_start + (seg.startSec - m.startSec))
                break
        dur = max(0.1, seg.endSec - seg.startSec)
        clip_path = output_dir / f'_clip_{idx}.{ext}'
        if fast_intermediate and ext.lower().lstrip('.') != 'webm':
            audio = ['-c:a', 'copy'] if source.suffix.lower() != '.webm' else ['-c:a', 'aac', '-b:a', '192k']
            enc = ['-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '18', *audio]
        else:
            enc = _encode_args(source, ext)
        _run_ffmpeg(
            [
                '-ss', str(clip_offset),
                '-t', str(dur),
                '-i', str(source),
                *enc,
                '-avoid_negative_ts', 'make_zero',
                str(clip_path),
            ],
            f'split-clip-{idx}',
        )
        clips.append(clip_path)
    return clips


def _prepare_video(
    src: Path,
    output_dir: Path,
    settings: DownloadSettings,
    extras: SingleExtras | None,
) -> Path:
    """Apply frameSize crop/blur/black if enabled for video modes."""
    if settings.mode != 'audio-only' and extras and extras.frameSize:
        return _apply_frame_size(src, extras.frameSize, output_dir, target_ext=settings.format)
    return src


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
    - Respect ``extras.trimModes`` (``joined``, ``clips``, ``gif``)
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    # Preserve the original downloaded path so subtitle discovery still searches
    # the yt-dlp temp directory even after Android local trimming creates copies.
    orig_subtitle_source = input_paths[0] if input_paths else None
    temp_artifacts: list[Path] = []

    is_android = os.environ.get('DOWN4MORE_SHELL') == 'android'
    work_dir = output_dir
    if is_android and input_paths and input_paths[0].parent != output_dir:
        work_dir = input_paths[0].parent
        work_dir.mkdir(parents=True, exist_ok=True)

    try:
        if (
            is_android
            and extras
            and extras.trim
            and len(input_paths) == 1
        ):
            input_paths = _trim_local_segments(
                input_paths[0],
                extras.trim,
                work_dir,
                settings.format,
                is_audio=(settings.mode == 'audio-only'),
            )
            temp_artifacts.extend(input_paths)
        modes = (extras.trimModes if extras and extras.trimModes else None) or ['joined']
        if settings.mode == 'audio-only':
            modes = [m for m in modes if m != 'gif'] or ['joined']

        filename = _build_filename(base_name, extras, settings)
        stem = Path(filename).stem
        outputs: list[Path] = []

        def _finalize_single(
            src: Path,
            target_name: str,
            *,
            allow_captions: bool = True,
            preserve_src: bool = False,
        ) -> Path:
            out_path = _collision_free_path(output_dir, target_name)
            sub_src = orig_subtitle_source or src
            w = _prepare_video(src, work_dir, settings, extras)
            if w != src:
                temp_artifacts.append(w)
            if allow_captions and settings.captions.enabled:
                if settings.captions.separateFile:
                    _write_caption_sidecar(w, settings, out_path, subtitle_source=sub_src)
                else:
                    captioned = _embed_captions(w, settings, work_dir, subtitle_source=sub_src)
                    if captioned != w:
                        temp_artifacts.append(captioned)
                    w = captioned
            if w != out_path:
                if preserve_src and w == src:
                    shutil.copy2(str(w), str(out_path))
                else:
                    shutil.move(str(w), str(out_path))
            return out_path

        joined_out: Path | None = None
        if 'joined' in modes:
            joined_src = input_paths[0] if len(input_paths) == 1 else _concat_segments(input_paths, work_dir)
            if len(input_paths) > 1:
                temp_artifacts.append(joined_src)
            joined_out = _finalize_single(
                joined_src,
                filename,
                preserve_src=('clips' in modes or 'gif' in modes),
            )
            outputs.append(joined_out)

        if 'clips' in modes or ('gif' in modes and 'joined' not in modes):
            will_reencode = settings.mode != 'audio-only' and bool(extras and extras.frameSize)
            clip_sources = _split_clips(
                input_paths,
                extras.trim if extras else None,
                work_dir,
                settings.format,
                fast_intermediate=will_reencode,
            )
            for idx, clip_src in enumerate(clip_sources, start=1):
                clip_target = (
                    f'{stem} (clip {idx}).{settings.format}'
                    if len(clip_sources) > 1 or 'joined' in modes
                    else filename
                )
                if 'clips' in modes:
                    saved_clip = _finalize_single(clip_src, clip_target, allow_captions=('joined' not in modes))
                    outputs.append(saved_clip)
                    if 'gif' in modes and settings.mode != 'audio-only':
                        gif_path = _collision_free_path(output_dir, f'{saved_clip.stem}.gif')
                        outputs.append(_export_gif(saved_clip, gif_path))
                elif 'gif' in modes and settings.mode != 'audio-only':
                    prepared = _prepare_video(clip_src, work_dir, settings, extras)
                    gif_name = f'{stem} (clip {idx}).gif' if len(clip_sources) > 1 else f'{stem}.gif'
                    gif_path = _collision_free_path(output_dir, gif_name)
                    outputs.append(_export_gif(prepared, gif_path))
                    if prepared != clip_src:
                        prepared.unlink(missing_ok=True)
        elif 'gif' in modes and joined_out is not None and settings.mode != 'audio-only':
            gif_path = _collision_free_path(output_dir, f'{joined_out.stem}.gif')
            outputs.append(_export_gif(joined_out, gif_path))

        return outputs[0]
    finally:
        if is_android:
            for artifact in temp_artifacts:
                if artifact.parent == output_dir and artifact.name.startswith('_'):
                    artifact.unlink(missing_ok=True)
