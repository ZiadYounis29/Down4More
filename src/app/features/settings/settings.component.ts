import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { RouterLink } from '@angular/router';
import { SettingsService } from '@core/services/settings.service';
import { LogoComponent } from '@shared/components/logo';
import { PageContainerComponent } from '@shared/components/page-container';
import { IconComponent, IconName } from '@shared/ui/icon';

export type SettingsSectionId = 'ytdlp' | 'defaults' | 'downloads' | 'notifications' | 'popups';

interface SettingsCategory {
  id: SettingsSectionId;
  title: string;
  description: string;
  summary: string;
  icon: IconName;
}

@Component({
  selector: 'd4m-settings',
  imports: [RouterLink, PageContainerComponent, LogoComponent, IconComponent],
  templateUrl: './settings.component.html',
  styleUrl: './settings.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SettingsComponent {
  private readonly prefs = inject(SettingsService);

  protected readonly categories = computed<SettingsCategory[]>(() => {
    const s = this.prefs.settings();
    const ver = this.prefs.ytdlpVersion();
    return [
      {
        id: 'ytdlp',
        title: 'yt-dlp Version',
        description: 'Choose Stable or Nightly extractor builds',
        summary: ver ? `${s.ytdlpChannel} · ${ver}` : s.ytdlpChannel,
        icon: 'arrow-down',
      },
      {
        id: 'defaults',
        title: 'Download Defaults',
        description: 'Default mode, quality, formats, bitrate, and panels',
        summary: `${s.defaultQuality} · ${s.defaultVideoFormat} / ${s.defaultAudioFormat} · ${s.defaultBitrate}k`,
        icon: 'play',
      },
      {
        id: 'downloads',
        title: 'Network & Downloads',
        description: 'Download folder, concurrency, file collisions, and .part files',
        summary: `${s.maxConcurrent} concurrent · ${s.downloadDir}`,
        icon: 'arrow-up',
      },
      {
        id: 'notifications',
        title: 'Notifications',
        description: 'Alerts for completed and failed downloads',
        summary: s.notifyOnComplete ? 'On' : 'Off',
        icon: 'check',
      },
      {
        id: 'popups',
        title: 'Popups',
        description: 'Confirmation alerts before resetting playlist settings',
        summary: s.confirmReturnToGlobal ? 'On' : 'Off',
        icon: 'warning',
      },
    ];
  });
}
