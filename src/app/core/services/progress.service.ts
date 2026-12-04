import { inject, Injectable, Signal } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { asyncScheduler, tap, throttleTime } from 'rxjs';
import { DownloadItem, DownloadStatus } from '@core/models';
import { ApiService } from './api.service';
import { SettingsService } from './settings.service';

const ACTIVE_STATUSES: ReadonlySet<DownloadStatus> = new Set([
  'queued',
  'downloading',
  'paused',
  'processing',
]);

@Injectable({ providedIn: 'root' })
export class ProgressService {
  private readonly api = inject(ApiService);
  private readonly prefs = inject(SettingsService);
  private readonly lastStatus = new Map<string, DownloadStatus>();

  /** Every download the backend knows about for this session, newest state. */
  readonly items: Signal<DownloadItem[]> = toSignal(
    this.api.downloads$().pipe(
      throttleTime(250, asyncScheduler, { leading: true, trailing: true }),
      tap((list) => this.handleTransitions(list)),
    ),
    { initialValue: [] },
  );

  private handleTransitions(list: DownloadItem[]): void {
    const s = this.prefs.settings();
    let shouldChime = false;

    for (const item of list) {
      const prev = this.lastStatus.get(item.id);
      this.lastStatus.set(item.id, item.status);

      if (!prev || !ACTIVE_STATUSES.has(prev)) continue;

      if (item.status === 'done') {
        shouldChime = true;
        if (s.notifyOnComplete) {
          this.sendNotification('Download complete', item.title);
        }
      } else if (item.status === 'failed') {
        shouldChime = true;
        if (s.notifyOnError) {
          this.sendNotification('Download failed', item.error ? `${item.title}: ${item.error}` : item.title);
        }
      }
    }

    if (shouldChime && s.playSound) {
      this.playChime();
    }
  }

  private sendNotification(title: string, body: string): void {
    try {
      if (typeof Notification !== 'undefined' && Notification.permission === 'granted') {
        new Notification(title, { body });
      }
    } catch {
      // Ignore notification errors in restricted environments
    }
  }

  private playChime(): void {
    try {
      const Ctx = window.AudioContext;
      if (!Ctx) return;
      const ctx = new Ctx();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = 'sine';
      osc.frequency.value = 660;
      gain.gain.value = 0.06;
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + 0.14);
      osc.onended = () => void ctx.close();
    } catch {
      // Ignore audio context restrictions
    }
  }
}
