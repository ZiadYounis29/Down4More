import { DownloadOptionsCatalog, DownloadSettings, MediaMode } from '@core/models';
import { applyOptionRules } from './apply-option-rules';
import { nearestBitrate } from './nearest-bitrate';

export interface DefaultSettingsPrefs {
  mode?: MediaMode;
  quality?: string;
  videoFormat?: string;
  audioFormat?: string;
  bitrate?: number;
  captions?: 'off' | 'auto' | 'en' | 'ar' | 'es';
  captionsSeparate?: boolean;
}

/**
 * Builds the default DownloadSettings for a given catalog, optionally applying
 * user-configured defaults clamped to what `catalog` supports.
 */
export function defaultDownloadSettings(
  catalog: DownloadOptionsCatalog,
  prefs?: DefaultSettingsPrefs,
): DownloadSettings {
  const mode: MediaMode = prefs?.mode ?? 'video+audio';
  const targetQuality = prefs?.quality ?? '1080p';
  const quality =
    mode === 'audio-only'
      ? null
      : catalog.qualities.includes(targetQuality)
        ? targetQuality
        : (catalog.qualities[0] ?? null);

  const formats = mode === 'audio-only' ? catalog.audioFormats : catalog.videoFormats;
  const targetFmt = mode === 'audio-only' ? prefs?.audioFormat : prefs?.videoFormat;
  const format = targetFmt && formats.includes(targetFmt) ? targetFmt : formats[0];

  const capPref = prefs?.captions ?? 'off';
  const tracks = catalog.captions ?? [];
  const matchedTrack =
    capPref === 'off'
      ? undefined
      : capPref === 'auto'
        ? (tracks.find((t) => t.auto) ?? tracks[0])
        : (tracks.find((t) => t.lang === capPref && !t.auto) ??
           tracks.find((t) => t.lang === capPref) ??
           tracks[0]);

  const raw: DownloadSettings = {
    mode,
    quality,
    format,
    bitrate: nearestBitrate(prefs?.bitrate ?? 192, catalog.bitrates),
    captions:
      capPref === 'off'
        ? { enabled: false, separateFile: false }
        : {
            enabled: true,
            separateFile: Boolean(prefs?.captionsSeparate),
            ...(matchedTrack ? { lang: matchedTrack.lang, auto: matchedTrack.auto } : {}),
          },
  };

  return applyOptionRules(raw, catalog);
}
