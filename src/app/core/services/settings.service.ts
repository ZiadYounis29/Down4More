import { HttpClient, HttpParams } from '@angular/common/http';
import { computed, inject, Injectable, signal } from '@angular/core';
import { DownloadOptionsCatalog, DownloadSettings, MediaMode } from '@core/models';
import { defaultDownloadSettings } from '@core/utils';
import { environment } from '../../../environments/environment';
import { resolveApiBaseUrl } from './api-base';

export type YtdlpChannel = 'stable' | 'nightly';
export type CollisionMode = 'rename' | 'overwrite';
export type DefaultCaptionsChoice = 'off' | 'auto' | 'en' | 'ar' | 'es';
export type CookiesBrowser =
  | 'auto'
  | 'none'
  | 'chrome'
  | 'firefox'
  | 'edge'
  | 'brave'
  | 'chromium'
  | 'opera'
  | 'vivaldi'
  | 'safari';

export function detectClientBrowser(): Exclude<CookiesBrowser, 'auto' | 'none'> | null {
  if (typeof navigator === 'undefined') return null;
  const nav = navigator as Navigator & { brave?: unknown };
  if (nav.brave) return 'brave';
  const ua = (navigator.userAgent || '').toLowerCase();
  if (ua.includes('firefox/')) return 'firefox';
  if (ua.includes('edg/') || ua.includes('edge/')) return 'edge';
  if (ua.includes('opr/') || ua.includes('opera/')) return 'opera';
  if (ua.includes('vivaldi/')) return 'vivaldi';
  if (ua.includes('brave')) return 'brave';
  if (ua.includes('chromium/')) return 'chromium';
  if (ua.includes('chrome/') || ua.includes('crios/')) return 'chrome';
  if (ua.includes('safari/')) return 'safari';
  return null;
}

export interface UserSettings {
  // yt-dlp
  ytdlpChannel: YtdlpChannel;
  // Defaults
  defaultMode: MediaMode;
  defaultQuality: string;
  defaultVideoFormat: string;
  defaultAudioFormat: string;
  defaultBitrate: number;
  defaultCaptions: DefaultCaptionsChoice;
  defaultCaptionsSeparate: boolean;
  defaultFrameSizeOpen: boolean;
  defaultTrimOpen: boolean;
  // Network & Downloads
  downloadDir: string;
  maxConcurrent: number;
  autoRetries: number;
  speedLimitKbps: number | null;
  collisionMode: CollisionMode;
  keepPartOnFail: boolean;
  cookiesBrowser: CookiesBrowser;
  // Notifications
  notifyOnComplete: boolean;
  notifyOnError: boolean;
  playSound: boolean;
  // Popups
  confirmReturnToGlobal: boolean;
}

const STORAGE_KEY = 'd4m.settings';

export const DEFAULT_USER_SETTINGS: UserSettings = {
  ytdlpChannel: 'stable',
  defaultMode: 'video+audio',
  defaultQuality: '1080p',
  defaultVideoFormat: 'mp4',
  defaultAudioFormat: 'mp3',
  defaultBitrate: 192,
  defaultCaptions: 'off',
  defaultCaptionsSeparate: false,
  defaultFrameSizeOpen: false,
  defaultTrimOpen: false,
  downloadDir: '~/Downloads/Down4More',
  maxConcurrent: 3,
  autoRetries: 3,
  speedLimitKbps: null,
  collisionMode: 'rename',
  keepPartOnFail: true,
  cookiesBrowser: 'none',
  notifyOnComplete: true,
  notifyOnError: true,
  playSound: false,
  confirmReturnToGlobal: true,
};

function isNewerVersion(latest: string | null, current: string | null): boolean {
  if (!latest) return false;
  if (!current) return true;
  const a = latest.match(/\d+/g)?.map(Number) ?? [];
  const b = current.match(/\d+/g)?.map(Number) ?? [];
  const len = Math.max(a.length, b.length);
  if (len === 0) return latest !== current;
  for (let i = 0; i < len; i++) {
    const av = a[i] ?? 0;
    const bv = b[i] ?? 0;
    if (av !== bv) return av > bv;
  }
  return false;
}

@Injectable({ providedIn: 'root' })
export class SettingsService {
  private readonly http = inject(HttpClient, { optional: true });
  private readonly base = resolveApiBaseUrl();

  readonly settings = signal<UserSettings>(this.loadLocal());
  readonly ytdlpVersion = signal<string | null>(environment.useMockApi ? '2025.12.01 (mock)' : null);
  readonly latestYtdlpVersion = signal<string | null>(
    environment.useMockApi ? '2025.12.04 (mock)' : null,
  );
  readonly ytdlpUpdateAvailable = computed(() =>
    isNewerVersion(this.latestYtdlpVersion(), this.ytdlpVersion()),
  );
  readonly updatingYtdlp = signal(false);
  readonly ytdlpMessage = signal<string | null>(null);

  constructor() {
    if (!environment.useMockApi && this.http) {
      this.syncFromBackend();
    }
  }

  defaultSettingsFor(catalog: DownloadOptionsCatalog): DownloadSettings {
    const s = this.settings();
    return defaultDownloadSettings(catalog, {
      mode: s.defaultMode,
      quality: s.defaultQuality,
      videoFormat: s.defaultVideoFormat,
      audioFormat: s.defaultAudioFormat,
      bitrate: s.defaultBitrate,
      captions: s.defaultCaptions,
      captionsSeparate: s.defaultCaptionsSeparate,
    });
  }

  update(patch: Partial<UserSettings>): void {
    const next = { ...this.settings(), ...patch };
    this.settings.set(next);
    this.saveLocal(next);

    if (!environment.useMockApi && this.http) {
      this.http
        .put(`${this.base}/settings`, {
          downloadDir: next.downloadDir,
          maxConcurrent: next.maxConcurrent,
          defaultQuality: next.defaultQuality,
          defaultFormat: next.defaultVideoFormat,
          ytdlpChannel: next.ytdlpChannel,
          autoRetries: next.autoRetries,
          speedLimitKbps: next.speedLimitKbps,
          collisionMode: next.collisionMode,
          keepPartOnFail: next.keepPartOnFail,
          cookiesBrowser: next.cookiesBrowser,
        })
        .subscribe({ error: () => {} });
    }
  }

  switchYtdlpChannel(channel: YtdlpChannel): void {
    this.update({ ytdlpChannel: channel });
    this.ytdlpMessage.set(null);
    if (environment.useMockApi || !this.http) {
      const nextVer =
        channel === 'nightly' ? '2025.12.04-nightly (mock)' : '2025.12.04 (mock)';
      this.ytdlpVersion.set(nextVer);
      this.latestYtdlpVersion.set(nextVer);
      this.ytdlpMessage.set(`Updated to ${nextVer}.`);
      return;
    }

    this.updatingYtdlp.set(true);
    const params = new HttpParams().set('channel', channel);
    this.http
      .post<{
        channel: YtdlpChannel;
        version: string | null;
        latestVersion: string | null;
        updateAvailable: boolean;
        restartRequired: boolean;
      }>(`${this.base}/settings/ytdlp-update`, null, { params })
      .subscribe({
        next: (res) => {
          this.updatingYtdlp.set(false);
          this.ytdlpVersion.set(res.version);
          this.latestYtdlpVersion.set(res.latestVersion ?? res.version);
          this.ytdlpMessage.set(
            res.restartRequired
              ? `Updated to ${res.version ?? channel}. Restart backend to apply.`
              : `Updated to ${res.version ?? channel}.`,
          );
        },
        error: () => {
          this.updatingYtdlp.set(false);
          this.ytdlpMessage.set("Couldn't update yt-dlp. Check backend logs.");
        },
      });
  }

  updateYtdlpNow(): void {
    this.switchYtdlpChannel(this.settings().ytdlpChannel);
  }

  private syncFromBackend(): void {
    if (!this.http) return;
    this.http.get<Partial<UserSettings>>(`${this.base}/settings`).subscribe({
      next: (remote) => {
        const merged = { ...this.settings(), ...remote };
        this.settings.set(merged);
        this.saveLocal(merged);
      },
      error: () => {},
    });
    this.http
      .get<{
        channel: YtdlpChannel;
        version: string | null;
        latestVersion: string | null;
      }>(`${this.base}/settings/ytdlp`)
      .subscribe({
        next: (res) => {
          this.ytdlpVersion.set(res.version);
          this.latestYtdlpVersion.set(res.latestVersion);
          this.update({ ytdlpChannel: res.channel });
        },
        error: () => {},
      });
  }

  private loadLocal(): UserSettings {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return DEFAULT_USER_SETTINGS;
      return { ...DEFAULT_USER_SETTINGS, ...JSON.parse(raw) };
    } catch {
      return DEFAULT_USER_SETTINGS;
    }
  }

  private saveLocal(value: UserSettings): void {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(value));
    } catch {
      // Ignore storage quota errors
    }
  }
}
