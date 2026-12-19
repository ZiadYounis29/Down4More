import { inject, Injectable, signal } from '@angular/core';
import { Observable, tap } from 'rxjs';
import { ApiService } from './api.service';
import { resolveApiBaseUrl } from './api-base';
import { DownloadOptionsCatalog, FetchResult } from '@core/models';

interface EnrichmentPatch {
  id: string;
  sizeBytes?: number | null;
  videoSizes?: Record<string, number> | null;
  audioSizes?: Record<number, number> | null;
  aspectRatio?: number | null;
  catalog?: DownloadOptionsCatalog | null;
}

@Injectable({ providedIn: 'root' })
export class FetchInfoService {
  private readonly api = inject(ApiService);
  private enrichSource: EventSource | null = null;

  readonly lastResult = signal<FetchResult | null>(null);

  load(urls: string[]): Observable<FetchResult> {
    this.stopEnrichment();
    return this.api.fetchInfo(urls).pipe(
      tap((result) => {
        this.lastResult.set(result);
        if (result.kind === 'playlist' && result.items.some((i) => i.sizeBytes == null)) {
          this.startEnrichment();
        }
      }),
    );
  }

  clear(): void {
    this.stopEnrichment();
    this.lastResult.set(null);
  }

  private startEnrichment(): void {
    if (typeof EventSource === 'undefined') return;
    const source = new EventSource(`${resolveApiBaseUrl()}/fetch/enrich`);
    this.enrichSource = source;

    source.onmessage = (event) => {
      try {
        const patch = JSON.parse(event.data) as EnrichmentPatch;
        this.lastResult.update((current) => {
          if (!current) return current;
          const items = current.items.map((item) => {
            if (item.id !== patch.id) return item;
            return {
              ...item,
              ...(patch.sizeBytes !== undefined ? { sizeBytes: patch.sizeBytes } : {}),
              ...(patch.videoSizes != null ? { videoSizes: patch.videoSizes } : {}),
              ...(patch.audioSizes != null ? { audioSizes: patch.audioSizes } : {}),
              ...(patch.aspectRatio != null ? { aspectRatio: patch.aspectRatio } : {}),
              ...(patch.catalog != null ? { catalog: patch.catalog } : {}),
            };
          });
          return { ...current, items };
        });

        const updated = this.lastResult();
        if (updated && updated.items.every((i) => i.sizeBytes != null)) {
          this.stopEnrichment();
        }
      } catch {
        // Ignore malformed SSE frames
      }
    };

    source.onerror = () => {
      this.stopEnrichment();
    };
  }

  private stopEnrichment(): void {
    if (this.enrichSource) {
      this.enrichSource.close();
      this.enrichSource = null;
    }
  }
}
