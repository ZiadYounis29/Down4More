import { DownloadOptionsCatalog } from './download-settings.model';

export interface MediaItem {
  id: string;
  url: string;
  title: string;
  thumbnailUrl: string | null;
  durationSec: number | null; // null = unknown / live
  channelName?: string;
  sizeBytes?: number | null; // estimate, changes with settings
  videoSizes?: Record<string, number> | null;
  audioSizes?: Record<number, number> | null;
  /** Source video width / height (e.g. 16/9, 9/16). Missing = 16/9. */
  aspectRatio?: number;
  /** Options actually available for THIS video. Missing = use FetchResult.catalog. */
  catalog?: DownloadOptionsCatalog;
}
