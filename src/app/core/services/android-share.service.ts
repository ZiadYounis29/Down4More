import { inject, Injectable, NgZone, signal } from '@angular/core';
import { Router } from '@angular/router';
import { Capacitor, PluginListenerHandle, registerPlugin } from '@capacitor/core';
import { HomeStateService } from '@features/home/home-state.service';
import { MAX_LINKS, UrlEntry } from '@features/home/url-entry.model';
import { FetchInfoService } from './fetch-info.service';
import { UrlParserService } from './url-parser.service';

interface Down4MoreBridgePlugin {
  openWebView(options: { site: 'youtube' | 'music'; batchCount: number }): Promise<void>;
  consumePendingShare(): Promise<{ urls: string[] }>;
  addListener(
    eventName: 'shareReceived',
    listenerFunc: (data: { urls: string[] }) => void,
  ): Promise<PluginListenerHandle>;
  addListener(
    eventName: 'webViewSelection',
    listenerFunc: (data: { url: string; mode: 'batch' | 'download' }) => void,
  ): Promise<PluginListenerHandle>;
}

const Down4MoreBridge = registerPlugin<Down4MoreBridgePlugin>('Down4MoreBridge');

@Injectable({ providedIn: 'root' })
export class AndroidShareService {
  private readonly homeState = inject(HomeStateService);
  private readonly parser = inject(UrlParserService);
  private readonly fetchInfo = inject(FetchInfoService);
  private readonly router = inject(Router);
  private readonly zone = inject(NgZone);

  readonly isAndroid = Capacitor.isNativePlatform() && Capacitor.getPlatform() === 'android';
  readonly pendingPromptUrls = signal<string[]>([]);
  readonly fetching = signal(false);
  readonly error = signal<string | null>(null);
  readonly batchNotice = signal<string | null>(null);

  private noticeTimer: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    if (this.isAndroid) {
      void this.initAndroidBridge();
    }
  }

  async openWebView(site: 'youtube' | 'music' = 'youtube'): Promise<void> {
    if (!this.isAndroid) return;
    await Down4MoreBridge.openWebView({
      site,
      batchCount: this.homeState.links().length,
    });
  }

  private async initAndroidBridge(): Promise<void> {
    try {
      await Down4MoreBridge.addListener('shareReceived', (data) => {
        this.zone.run(() => {
          if (Array.isArray(data?.urls) && data.urls.length > 0) {
            this.handleIncomingUrls(data.urls);
          }
        });
      });

      await Down4MoreBridge.addListener('webViewSelection', (data) => {
        this.zone.run(() => {
          if (data?.url) {
            this.handleWebViewSelection(data.url, data.mode);
          }
        });
      });

      const res = await Down4MoreBridge.consumePendingShare();
      if (Array.isArray(res?.urls) && res.urls.length > 0) {
        this.zone.run(() => this.handleIncomingUrls(res.urls));
      }
    } catch {
      // Ignore bridge errors when plugin is unavailable
    }
  }

  private sanitizeShareUrl(rawUrl: string): string {
    try {
      const u = new URL(rawUrl);
      const host = u.hostname.replace(/^www\./, '').replace(/^m\./, '');
      if (host === 'youtube.com' && u.pathname === '/watch' && u.searchParams.has('v')) {
        const list = u.searchParams.get('list') ?? '';
        // Strip auto-generated YouTube Mix/Radio playlists (e.g. list=RD...) when sharing a single video
        if (list.startsWith('RD') || u.searchParams.has('start_radio')) {
          u.searchParams.delete('list');
          u.searchParams.delete('start_radio');
          u.searchParams.delete('index');
          return u.toString();
        }
      }
    } catch {
      /* leave invalid URLs to UrlParserService */
    }
    return rawUrl;
  }

  handleWebViewSelection(rawUrl: string, mode: 'batch' | 'download'): void {
    const parsed = this.parser.parse(this.sanitizeShareUrl(rawUrl));
    if (!parsed.valid) return;

    if (mode === 'batch') {
      this.appendToBatch([parsed.url]);
      const total = this.homeState.links().length;
      this.showNotice(`Added to batch (${total} ${total === 1 ? 'link' : 'links'})`);
      return;
    }

    this.pendingPromptUrls.set([parsed.url]);
    this.downloadFromPrompt();
  }

  handleIncomingUrls(rawUrls: string[]): void {
    const validUrls: string[] = [];
    for (const raw of rawUrls) {
      const parsed = this.parser.parse(this.sanitizeShareUrl(raw));
      if (parsed.valid) {
        validUrls.push(parsed.url);
      }
    }
    if (validUrls.length === 0) return;

    // If the batch already has items, skip the popup and append directly.
    if (this.homeState.links().length > 0) {
      const addedCount = this.appendToBatch(validUrls);
      const total = this.homeState.links().length;
      const msg =
        addedCount > 0
          ? `Added to batch (${total} ${total === 1 ? 'link' : 'links'})`
          : 'Already in batch';
      this.showNotice(msg);
      return;
    }

    this.error.set(null);
    this.pendingPromptUrls.set(validUrls);
  }

  addToBatchFromPrompt(): void {
    const urls = this.pendingPromptUrls();
    if (urls.length === 0) return;
    this.appendToBatch(urls);
    const total = this.homeState.links().length;
    this.pendingPromptUrls.set([]);
    this.error.set(null);
    this.showNotice(`Added to batch (${total} ${total === 1 ? 'link' : 'links'})`);
    if (this.router.url !== '/') {
      void this.router.navigate(['/']);
    }
  }

  downloadFromPrompt(): void {
    const urls = this.pendingPromptUrls();
    if (urls.length === 0 || this.fetching()) return;

    this.fetching.set(true);
    this.error.set(null);
    this.fetchInfo.load(urls).subscribe({
      next: (result) => {
        this.fetching.set(false);
        if (result.items.length === 0) {
          this.error.set('Could not load video info from this link.');
          return;
        }
        this.pendingPromptUrls.set([]);
        void this.router.navigate(result.kind === 'single' ? ['/single'] : ['/playlist', 'select']);
      },
      error: () => {
        this.fetching.set(false);
        this.error.set("Couldn't reach the downloader. Try again.");
      },
    });
  }

  dismissPrompt(): void {
    if (this.fetching()) return;
    this.pendingPromptUrls.set([]);
    this.error.set(null);
  }

  private appendToBatch(urls: string[]): number {
    const current = this.homeState.links();
    const existingKeys = new Set(current.map((e) => e.key));
    const additions: UrlEntry[] = [];

    for (const raw of urls) {
      if (current.length + additions.length >= MAX_LINKS) break;
      const parsed = this.parser.parse(raw);
      if (!parsed.valid || existingKeys.has(parsed.key)) continue;
      existingKeys.add(parsed.key);
      additions.push({
        id: this.homeState.allocateId(),
        url: parsed.url,
        key: parsed.key,
        kind: parsed.kind,
      });
    }

    if (additions.length > 0) {
      this.homeState.links.set([...current, ...additions]);
    }
    return additions.length;
  }

  private showNotice(message: string): void {
    this.batchNotice.set(message);
    if (this.noticeTimer !== null) {
      clearTimeout(this.noticeTimer);
    }
    this.noticeTimer = setTimeout(() => {
      this.batchNotice.set(null);
      this.noticeTimer = null;
    }, 2800);
  }
}
