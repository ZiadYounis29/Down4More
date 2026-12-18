"""Shared Pydantic schemas and service contracts for Down4More.

Every field name matches the Angular TypeScript interfaces in
`src/app/core/models/*.ts` verbatim (camelCase in JSON) so the frontend
can swap MockApiService for HttpApiService with zero UI changes.
"""

from __future__ import annotations

from typing import Any, AsyncIterator, Literal, Protocol, TypeVar

from pydantic import BaseModel, Field

_PYDANTIC_V2 = hasattr(BaseModel, 'model_dump')
_TModel = TypeVar('_TModel', bound=BaseModel)


def model_dump_compat(
    model: BaseModel, *, mode: str = 'python', exclude_unset: bool = False
) -> dict[str, Any]:
    """Serialize a Pydantic model across v1 (Android Chaquopy) and v2 (desktop)."""
    if _PYDANTIC_V2:
        return model.model_dump(mode=mode, exclude_unset=exclude_unset)
    return model.dict(exclude_unset=exclude_unset)


def model_dump_json_compat(model: BaseModel) -> str:
    """Serialize a Pydantic model to JSON across v1 and v2."""
    if _PYDANTIC_V2:
        return model.model_dump_json()
    return model.json()


def model_validate_json_compat(cls: type[_TModel], raw: str | bytes) -> _TModel:
    """Parse a JSON string into a Pydantic model across v1 and v2."""
    if _PYDANTIC_V2:
        return cls.model_validate_json(raw)
    return cls.parse_raw(raw)


def model_copy_compat(model: _TModel, *, update: dict[str, Any] | None = None, deep: bool = False) -> _TModel:
    """Copy a Pydantic model with field updates across v1 and v2."""
    if _PYDANTIC_V2:
        return model.model_copy(update=update, deep=deep)
    return model.copy(update=update, deep=deep)


if not _PYDANTIC_V2:
    BaseModel.model_copy = lambda self, *, update=None, deep=False: self.copy(update=update, deep=deep)  # type: ignore[attr-defined]
    BaseModel.model_dump = lambda self, *, mode='python', exclude_unset=False, **kw: self.dict(exclude_unset=exclude_unset, **kw)  # type: ignore[attr-defined]
    BaseModel.model_dump_json = lambda self, **kw: self.json(**kw)  # type: ignore[attr-defined]
    BaseModel.model_validate = classmethod(lambda cls, obj, **kw: cls.parse_obj(obj))  # type: ignore[attr-defined]
    BaseModel.model_validate_json = classmethod(lambda cls, raw, **kw: cls.parse_raw(raw))  # type: ignore[attr-defined]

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
    urls: list[str] = Field(min_length=1) if _PYDANTIC_V2 else Field(min_items=1)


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
