import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router } from '@angular/router';
import { map } from 'rxjs';
import { MediaMode } from '@core/models';
import {
  CollisionMode,
  CookiesBrowser,
  DefaultCaptionsChoice,
  SettingsService,
  YtdlpChannel,
} from '@core/services/settings.service';
import { PageContainerComponent } from '@shared/components/page-container';
import { SegmentedControlComponent } from '@shared/ui/segmented-control';
import { Option, SelectComponent } from '@shared/ui/select';
import { SettingsSectionId } from './settings.component';

const SECTION_TITLES: Record<SettingsSectionId, string> = {
  ytdlp: 'yt-dlp Version',
  defaults: 'Download Defaults',
  downloads: 'Network & Downloads',
  notifications: 'Notifications',
  popups: 'Popups',
};

@Component({
  selector: 'd4m-settings-detail',
  imports: [PageContainerComponent, SelectComponent, SegmentedControlComponent],
  templateUrl: './settings-detail.component.html',
  styleUrl: './settings-detail.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SettingsDetailComponent {
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  protected readonly prefs = inject(SettingsService);

  protected readonly section = toSignal(
    this.route.paramMap.pipe(map((p) => (p.get('section') ?? '') as SettingsSectionId)),
    { initialValue: '' as SettingsSectionId },
  );

  protected readonly title = computed(() => {
    const id = this.section();
    if (!id || !(id in SECTION_TITLES)) {
      this.router.navigateByUrl('/settings');
      return '';
    }
    return SECTION_TITLES[id];
  });

  protected readonly channelOptions: Option<YtdlpChannel>[] = [
    { value: 'stable', label: 'Stable' },
    { value: 'nightly', label: 'Nightly' },
  ];

  protected readonly modeOptions: Option<MediaMode>[] = [
    { value: 'video+audio', label: 'Video + Audio' },
    { value: 'audio-only', label: 'Audio only' },
    { value: 'video-only', label: 'Video only' },
  ];

  protected readonly qualityOptions: Option<string>[] = [
    '2160p',
    '1440p',
    '1080p',
    '720p',
    '480p',
    '360p',
    '240p',
    '144p',
  ].map((q) => ({ value: q, label: q }));

  protected readonly videoFormatOptions: Option<string>[] = ['mp4', 'mkv', 'webm'].map((f) => ({
    value: f,
    label: f,
  }));

  protected readonly audioFormatOptions: Option<string>[] = ['mp3', 'm4a', 'opus', 'wav'].map(
    (f) => ({ value: f, label: f }),
  );

  protected readonly bitrateOptions: Option<number>[] = [96, 128, 160, 192, 256, 320].map((b) => ({
    value: b,
    label: `${b} kbps`,
  }));

  protected readonly concurrentOptions: Option<number>[] = [1, 2, 3, 4, 5].map((n) => ({
    value: n,
    label: `${n}`,
  }));

  protected readonly collisionOptions: Option<CollisionMode>[] = [
    { value: 'rename', label: 'Auto-rename (Name (1).ext)' },
    { value: 'overwrite', label: 'Overwrite existing file' },
  ];

  protected readonly defaultCaptionsOptions: Option<DefaultCaptionsChoice>[] = [
    { value: 'off', label: 'Off' },
    { value: 'auto', label: 'Auto (default language)' },
    { value: 'en', label: 'English' },
    { value: 'ar', label: 'Arabic' },
    { value: 'es', label: 'Spanish' },
  ];

  protected readonly retryOptions: Option<number>[] = [0, 1, 2, 3, 5].map((n) => ({
    value: n,
    label: n === 0 ? '0 (no retry)' : `${n}`,
  }));

  protected readonly speedLimitOptions: Option<number | null>[] = [
    { value: null, label: 'Unlimited' },
    { value: 1024, label: '1 MB/s' },
    { value: 2048, label: '2 MB/s' },
    { value: 5120, label: '5 MB/s' },
    { value: 10240, label: '10 MB/s' },
    { value: 25600, label: '25 MB/s' },
  ];

  protected readonly cookiesOptions: Option<CookiesBrowser>[] = [
    { value: 'auto', label: 'Auto (this browser)' },
    { value: 'none', label: 'Off' },
    { value: 'chrome', label: 'Chrome' },
    { value: 'firefox', label: 'Firefox' },
    { value: 'brave', label: 'Brave' },
    { value: 'edge', label: 'Edge' },
    { value: 'chromium', label: 'Chromium' },
    { value: 'opera', label: 'Opera' },
    { value: 'vivaldi', label: 'Vivaldi' },
    { value: 'safari', label: 'Safari' },
  ];

  protected onDownloadDirInput(event: Event): void {
    const value = (event.target as HTMLInputElement).value;
    this.prefs.update({ downloadDir: value });
  }

  protected toggleNotification(key: 'notifyOnComplete' | 'notifyOnError'): void {
    const next = !this.prefs.settings()[key];
    this.prefs.update({ [key]: next });
    if (next && typeof Notification !== 'undefined' && Notification.permission === 'default') {
      void Notification.requestPermission().catch(() => {});
    }
  }
}
