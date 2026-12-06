import { DownloadSettings, MediaItem } from '@core/models';

/** Assumed fraction of a video+audio file's size that is audio at the default bitrate. */
const AUDIO_SHARE = 0.08;

/** Quality factors relative to 1080p = 1.0 (Decisions spec §2.1). */
const QUALITY_FACTOR: Record<string, number> = {
  '2160p': 4.0,
  '1440p': 2.0,
  '1080p': 1.0,
  '720p': 0.55,
  '480p': 0.3,
  '360p': 0.15,
  '240p': 0.08,
  '144p': 0.04,
};

/**
 * Re-estimates file size for `settings`, preferring exact per-stream sizes from
 * `item.videoSizes` / `item.audioSizes` when available and falling back to scaling
 * `baselineBytes` relative to `baselineSettings`.
 */
export function estimateSizeBytes(
  baselineBytes: number | null,
  settings: DownloadSettings,
  baselineSettings: DownloadSettings,
  item?: Pick<MediaItem, 'videoSizes' | 'audioSizes'>,
): number | null {
  const vSizes = item?.videoSizes ?? null;
  const aSizes = item?.audioSizes ?? null;
  const bitrateKey = settings.bitrate ?? baselineSettings.bitrate ?? 192;

  if (settings.mode === 'audio-only' && aSizes && aSizes[bitrateKey] != null) {
    return aSizes[bitrateKey];
  }
  if (settings.mode === 'video-only' && vSizes && settings.quality && vSizes[settings.quality] != null) {
    return vSizes[settings.quality];
  }
  if (settings.mode === 'video+audio' && vSizes && settings.quality && vSizes[settings.quality] != null) {
    const aBytes = aSizes?.[bitrateKey] ?? (aSizes ? Object.values(aSizes)[0] ?? 0 : 0);
    return vSizes[settings.quality] + aBytes;
  }

  if (baselineBytes == null) return null;

  const quality = QUALITY_FACTOR[settings.quality ?? ''] ?? 1.0;
  const defaultBitrate = baselineSettings.bitrate ?? 192;
  const audioFactor = (settings.bitrate ?? defaultBitrate) / defaultBitrate;

  const scale =
    settings.mode === 'audio-only'
      ? AUDIO_SHARE * audioFactor
      : settings.mode === 'video-only'
        ? (1 - AUDIO_SHARE) * quality
        : /* video+audio */ (1 - AUDIO_SHARE) * quality + AUDIO_SHARE * audioFactor;

  return Math.round(baselineBytes * scale);
}
