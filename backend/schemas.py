"""Shared Pydantic schemas and service contracts for Down4More.

Every field name matches the Angular TypeScript interfaces in
`src/app/core/models/*.ts` verbatim (camelCase in JSON) so the frontend
can swap MockApiService for HttpApiService with zero UI changes.
"""

from __future__ import annotations

from typing import AsyncIterator, Literal, Protocol

from pydantic import BaseModel, Field

MediaMode = Literal['video+audio', 'audio-only', 'video-only']
DownloadStatus = Literal['queued', 'downloading', 'paused', 'processing', 'done', 'failed']
DownloadAction = Literal['pause', 'resume', 'cancel', 'retry', 'remove', 'prioritize', 'dismiss']
FillType = Literal['crop', 'blur', 'black']
AspectPreset = Literal['original', '16:9', '21:9', '4:5', '9:16', '1:1', '4:3', 'custom']
YtdlpChannel = Literal['stable', 'nightly']
CollisionMode = Literal['rename', 'overwrite']
CookiesBrowser = Literal[
    'auto',
    'none',
    'chrome',
    'firefox',
    'edge',
    'brave',
    'chromium',
    'opera',
    'vivaldi',
    'safari',
]
TrimOutputMode = Literal['joined', 'clips', 'gif']


class CaptionTrack(BaseModel):
    """A single available subtitle/caption track extracted from yt-dlp."""

    lang: str
    label: str
    auto: bool


class CaptionSettings(BaseModel):
    """User-selected caption preferences for a download."""

    enabled: bool = False
    separateFile: bool = False
    lang: str | None = None
    auto: bool | None = None


class DownloadOptionsCatalog(BaseModel):
    """Available qualities, container formats, bitrates, and caption tracks."""

    qualities: list[str]
    videoFormats: list[str]
    audioFormats: list[str]
    bitrates: list[int]
    captions: list[CaptionTrack] | None = None


class DownloadSettings(BaseModel):
    """Download format and quality settings requested (or resolved) for a video."""

    mode: MediaMode
    quality: str | None = None
    format: str
    bitrate: int | None = None
    captions: CaptionSettings = Field(default_factory=CaptionSettings)


class MediaItem(BaseModel):
    """Metadata for a fetched video or playlist entry."""

    id: str
    url: str
    title: str
    thumbnailUrl: str | None = None
    durationSec: float | None = None
    channelName: str | None = None
    sizeBytes: int | None = None
    videoSizes: dict[str, int] | None = None
    audioSizes: dict[int, int] | None = None
    aspectRatio: float | None = None
    catalog: DownloadOptionsCatalog | None = None


class FetchFailure(BaseModel):
    """A link that could not be fetched during fetchInfo."""

    url: str
    reason: str


class FetchResult(BaseModel):
    """Response returned by POST /api/fetch."""

    kind: Literal['single', 'playlist']
    items: list[MediaItem]
    catalog: DownloadOptionsCatalog
    failed: list[FetchFailure] = Field(default_factory=list)
    title: str | None = None


class TrimSegment(BaseModel):
    """Start/end timestamps (in seconds) for a trimmed segment."""

    startSec: float = Field(ge=0)
    endSec: float = Field(gt=0)


class FrameCropRegion(BaseModel):
    """Normalized (0..1) crop box relative to the source video frame."""

    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    width: float = Field(gt=0, le=1)
    height: float = Field(gt=0, le=1)


class FrameSizeSettings(BaseModel):
    """Crop, aspect ratio, and background fill configuration."""

    fill: FillType = 'crop'
    aspect: AspectPreset = 'original'
    customW: float | None = None
    customH: float | None = None
    crop: FrameCropRegion | None = None


class SingleExtras(BaseModel):
    """Single-video extras: output filename, trim segments, and frame size."""

    fileName: str
    trim: list[TrimSegment] | None = None
    trimModes: list[TrimOutputMode] | None = None
    frameSize: FrameSizeSettings | None = None


class DownloadRequest(BaseModel):
    """Payload sent by the frontend for each video to download."""

    item: MediaItem
    settings: DownloadSettings
    extras: SingleExtras | None = None


class DownloadItem(MediaItem):
    """Live queue / history item with progress and resolved backend settings."""

    status: DownloadStatus
    progress: float = Field(ge=0, le=100)
    downloadedBytes: int = Field(ge=0)
    totalBytes: int | None = None
    speedBps: int | None = None
    etaSec: int | None = None
    settings: DownloadSettings
    priority: int
    error: str | None = None
    startedAt: str | None = None
    finishedAt: str | None = None


class AppSettings(BaseModel):
    """Persisted application-wide backend settings."""

    downloadDir: str
    maxConcurrent: int = Field(default=3, ge=1, le=5)
    defaultQuality: str = '1080p'
    defaultFormat: str = 'mp4'
    ytdlpChannel: YtdlpChannel = 'stable'
    autoRetries: int = Field(default=3, ge=0, le=10)
    speedLimitKbps: int | None = Field(default=None, gt=0)
    collisionMode: CollisionMode = 'rename'
    keepPartOnFail: bool = True
    cookiesBrowser: CookiesBrowser = 'none'


class AppSettingsPatch(BaseModel):
    """Partial update payload for PUT /api/settings."""

    downloadDir: str | None = None
    maxConcurrent: int | None = Field(default=None, ge=1, le=5)
    defaultQuality: str | None = None
    defaultFormat: str | None = None
    ytdlpChannel: YtdlpChannel | None = None
    autoRetries: int | None = Field(default=None, ge=0, le=10)
    speedLimitKbps: int | None = Field(default=None, gt=0)
    collisionMode: CollisionMode | None = None
    keepPartOnFail: bool | None = None
    cookiesBrowser: CookiesBrowser | None = None


class YtdlpStatus(BaseModel):
    """Installed yt-dlp channel & version info."""

    channel: YtdlpChannel
    version: str | None = None
    latestVersion: str | None = None
    updateAvailable: bool = False
    restartRequired: bool = False


class FetchBody(BaseModel):
    urls: list[str] = Field(min_length=1)


class StartDownloadsBody(BaseModel):
    requests: list[DownloadRequest]


class ControlBody(BaseModel):
    action: DownloadAction
    ids: list[str]


class PrioritizeFetchBody(BaseModel):
    ids: list[str]


class EnrichmentPatch(BaseModel):
    """Incremental per-item update emitted during background playlist enrichment."""

    id: str
    sizeBytes: int | None = None
    videoSizes: dict[str, int] | None = None
    audioSizes: dict[int, int] | None = None
    aspectRatio: float | None = None
    catalog: DownloadOptionsCatalog | None = None


# ---------------------------------------------------------------------------
# Service Protocols (decouples Person 1 routes from Person 2 & Person 3)
# ---------------------------------------------------------------------------


class ExtractorService(Protocol):
    """Contract implemented by Person 2 (extractor.py)."""

    def fetch_info(self, urls: list[str]) -> FetchResult: ...

    def prioritize_enrichment(self, ids: list[str]) -> None: ...

    def stream_enrichment(self) -> AsyncIterator[EnrichmentPatch]: ...


class QueueManagerService(Protocol):
    """Contract implemented by Person 3 (queue_manager.py)."""

    def enqueue(self, requests: list[DownloadRequest], settings: AppSettings) -> None: ...

    def control(self, action: DownloadAction, ids: list[str]) -> None: ...

    def update_settings(self, settings: AppSettings) -> None: ...
