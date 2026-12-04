export type MediaMode = 'video+audio' | 'audio-only' | 'video-only';

export interface CaptionTrack {
  lang: string;
  label: string;
  auto: boolean;
}

export interface CaptionSettings {
  enabled: boolean;
  separateFile: boolean;
  lang?: string;
  auto?: boolean;
}

export interface DownloadSettings {
  mode: MediaMode;
  quality: string | null; // '1080p'. null when mode = 'audio-only'
  format: string; // 'mp4' | 'mkv' | 'mp3' ...
  bitrate: number | null; // kbps. null when mode = 'video-only'
  captions: CaptionSettings;
}

export interface DownloadOptionsCatalog {
  qualities: string[];
  videoFormats: string[];
  audioFormats: string[];
  /** Exact kbps values actually available, ascending (replaces { min, max, step }). */
  bitrates: number[];
  /** Available caption tracks (written/manual + auto-generated). */
  captions?: CaptionTrack[];
}
