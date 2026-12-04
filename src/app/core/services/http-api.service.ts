import { HttpClient, HttpParams } from '@angular/common/http';
import { inject, Injectable, NgZone } from '@angular/core';
import { Observable, shareReplay } from 'rxjs';
import {
  DownloadAction,
  DownloadItem,
  DownloadRequest,
  FetchResult,
} from '@core/models';
import { environment } from '../../../environments/environment';
import { ApiService } from './api.service';

@Injectable({ providedIn: 'root' })
export class HttpApiService extends ApiService {
  private readonly http = inject(HttpClient);
  private readonly zone = inject(NgZone);
  private readonly base = environment.apiBaseUrl;

  private readonly sharedDownloads$ = new Observable<DownloadItem[]>((subscriber) => {
    if (typeof EventSource === 'undefined') {
      subscriber.next([]);
      return;
    }
    const source = new EventSource(`${this.base}/downloads/stream`);
    source.onmessage = (event) => {
      try {
        const items = JSON.parse(event.data) as DownloadItem[];
        this.zone.run(() => subscriber.next(items));
      } catch {
        // Ignore malformed SSE frames
      }
    };
    source.onerror = () => {
      // EventSource auto-reconnects; keep stream alive across transient disconnects
    };
    return () => source.close();
  }).pipe(shareReplay({ bufferSize: 1, refCount: true }));

  fetchInfo(urls: string[]): Observable<FetchResult> {
    return this.http.post<FetchResult>(`${this.base}/fetch`, { urls });
  }

  startDownloads(requests: DownloadRequest[]): Observable<void> {
    return this.http.post<void>(`${this.base}/downloads`, { requests });
  }

  downloads$(): Observable<DownloadItem[]> {
    return this.sharedDownloads$;
  }

  control(action: DownloadAction, ids: string[]): Observable<void> {
    return this.http.post<void>(`${this.base}/downloads/control`, { action, ids });
  }

  history(query?: string): Observable<DownloadItem[]> {
    const q = query?.trim();
    const params = q ? new HttpParams().set('q', q) : undefined;
    return this.http.get<DownloadItem[]>(`${this.base}/history`, { params });
  }
}
