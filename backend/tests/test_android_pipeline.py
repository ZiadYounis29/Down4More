"""Android-specific backend pipeline tests (captions, trim, frameSize blur/black, cleanup)."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.downloader import processor, runner
from backend.extractor.service import _extract_captions
from backend.schemas import (
    AppSettings,
    CaptionSettings,
    DownloadItem,
    DownloadSettings,
    FrameCropRegion,
    FrameSizeSettings,
    SingleExtras,
    TrimSegment,
)


def _make_item(
    *,
    fmt: str = 'mp4',
    captions: CaptionSettings | None = None,
) -> DownloadItem:
    return DownloadItem(
        id='vid1',
        url='https://www.youtube.com/watch?v=vid1',
        title='Test Video',
        status='downloading',
        progress=0.0,
        downloadedBytes=0,
        priority=0,
        settings=DownloadSettings(
            mode='video+audio',
            quality='1080p',
            format=fmt,
            bitrate=192,
            captions=captions or CaptionSettings(enabled=False, separateFile=False),
        ),
    )


def test_format_selector_android_avoids_av01_while_pc_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv('DOWN4MORE_SHELL', raising=False)
    assert runner._format_selector('video+audio', '1080p') == (
        'bestvideo[height<=1080]+bestaudio/best[height<=1080]/worstvideo+bestaudio/worst'
    )

    monkeypatch.setenv('DOWN4MORE_SHELL', 'android')
    sel = runner._format_selector('video+audio', '1080p')
    assert '[vcodec!^=av01]' in sel
    assert 'bestvideo[height<=1080]+bestaudio' in sel


def test_extract_captions_prioritizes_manual_then_original_auto() -> None:
    info = {
        'language': 'ar',
        'subtitles': {'en': [{'name': 'English'}]},
        'automatic_captions': {
            'ab': [{'name': 'Abkhazian'}],
            'sv': [{'name': 'Swedish'}],
            'ar': [{'name': 'Arabic'}],
            'ar-orig': [{'name': 'Arabic (Original)'}],
        },
    }
    tracks = _extract_captions(info)
    order = [(t.lang, t.auto) for t in tracks]
    assert order[0] == ('en', False)
    assert order[1] == ('ar-orig', True)
    assert order[2] == ('ar', True)
    assert order.index(('ab', True)) > order.index(('ar', True))
    assert order.index(('sv', True)) > order.index(('ar', True))


def test_android_trim_preserves_subtitle_source_and_cleans_artifacts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv('DOWN4MORE_SHELL', 'android')
    temp_dir = tmp_path / 'tmp_job'
    out_dir = tmp_path / 'Downloads'
    temp_dir.mkdir()
    out_dir.mkdir()

    src_video = temp_dir / 'vid1.mp4'
    src_video.write_bytes(b'video')
    src_sub = temp_dir / 'vid1.ar-orig.srt'
    src_sub.write_text('1\n00:00:00,000 --> 00:00:01,000\nSalam\n', encoding='utf-8')

    seen_calls: list[tuple[str, list[str]]] = []

    def fake_ffmpeg(args: list[str], label: str) -> None:
        seen_calls.append((label, args))
        Path(args[-1]).write_bytes(b'processed')

    monkeypatch.setattr(processor, '_run_ffmpeg', fake_ffmpeg)

    settings = DownloadSettings(
        mode='video+audio',
        quality='720p',
        format='mp4',
        bitrate=192,
        captions=CaptionSettings(enabled=True, separateFile=False, lang='ar-orig', auto=True),
    )
    extras = SingleExtras(
        fileName='Test Video.mp4',
        trim=[TrimSegment(startSec=2.0, endSec=6.0)],
        trimModes=['joined'],
        frameSize=None,
    )

    final_path = processor.process_media([src_video], out_dir, 'Test Video', settings, extras)
    assert final_path.exists()
    labels = [label for label, _ in seen_calls]
    assert 'android-trim-1' in labels
    assert 'embed-captions' in labels
    embed_args = next(args for label, args in seen_calls if label == 'embed-captions')
    assert str(src_sub) in embed_args
    # Ensure no leftover underscore temp files polluted out_dir.
    assert [p.name for p in out_dir.iterdir()] == [final_path.name]


def test_android_blur_and_black_overlay_full_frame(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv('DOWN4MORE_SHELL', 'android')
    src_video = tmp_path / 'src.mp4'
    src_video.write_bytes(b'video')
    out_dir = tmp_path / 'out'
    out_dir.mkdir()

    calls: list[tuple[str, list[str]]] = []

    def fake_ffmpeg(args: list[str], label: str) -> None:
        calls.append((label, args))
        Path(args[-1]).write_bytes(b'out')

    monkeypatch.setattr(processor, '_probe_dimensions', lambda _: (1080, 1920))
    monkeypatch.setattr(processor, '_run_ffmpeg', fake_ffmpeg)

    for fill in ('blur', 'black'):
        fs = FrameSizeSettings(
            fill=fill,
            aspect='16:9',
            crop=FrameCropRegion(x=0.0, y=0.25, width=1.0, height=0.5),
        )
        processor._apply_frame_size(src_video, fs, out_dir, target_ext='mp4')

    blur_args = next(args for label, args in calls if label == 'blur')
    black_args = next(args for label, args in calls if label == 'black')
    blur_fc = blur_args[blur_args.index('-filter_complex') + 1]
    black_fc = black_args[black_args.index('-filter_complex') + 1]
    assert 'boxblur=' in blur_fc and 'overlay=' in blur_fc
    assert 'drawbox=' in black_fc and 'overlay=' in black_fc


def test_runner_retries_without_subtitles_on_429(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading
    import yt_dlp

    attempts: list[dict] = []

    class FakeYDL:
        def __init__(self, opts: dict) -> None:
            self.opts = dict(opts)

        def __enter__(self) -> 'FakeYDL':
            return self

        def __exit__(self, *args) -> None:
            return None

        def download(self, urls: list[str]) -> None:
            attempts.append(dict(self.opts))
            if self.opts.get('writeautomaticsub'):
                raise yt_dlp.utils.DownloadError(
                    "ERROR: Unable to download video subtitles for 'sv': HTTP Error 429: Too Many Requests"
                )
            out_file = tmp_path / 'vid1.mp4'
            out_file.write_bytes(b'ok')
            for hook in self.opts.get('progress_hooks', []):
                hook({'status': 'finished', 'filename': str(out_file)})

    monkeypatch.setattr(yt_dlp, 'YoutubeDL', FakeYDL)
    item = _make_item(captions=CaptionSettings(enabled=True, separateFile=False, lang='sv', auto=True))
    files = runner.run_download(
        item=item,
        extras=None,
        settings=AppSettings(downloadDir=str(tmp_path), autoRetries=0),
        temp_dir=tmp_path,
        pause_event=threading.Event(),
        cancel_event=threading.Event(),
        on_progress=lambda _: None,
    )
    assert len(attempts) == 2
    assert attempts[0].get('writeautomaticsub') is True
    assert 'writeautomaticsub' not in attempts[1]
    assert [f.name for f in files] == ['vid1.mp4']
