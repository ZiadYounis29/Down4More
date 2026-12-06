import { TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { SettingsService } from '@core/services/settings.service';
import { SETTINGS_ROUTES } from './settings.routes';

describe('Settings pages', () => {
  beforeEach(async () => {
    localStorage.clear();
    await TestBed.configureTestingModule({
      providers: [provideRouter([{ path: 'settings', children: SETTINGS_ROUTES }])],
    }).compileComponents();
  });

  it('lists the 4 main categories and navigates to each detail page', async () => {
    const router = TestBed.inject(Router);
    const harness = await RouterTestingHarness.create('/settings');

    const rows = harness.routeNativeElement!.querySelectorAll('a.st__row');
    expect(harness.routeNativeElement!.querySelector('.st__brand d4m-logo')).toBeTruthy();
    expect(rows).toHaveLength(5);
    expect(harness.routeNativeElement!.textContent).toContain('yt-dlp Version');
    expect(harness.routeNativeElement!.textContent).toContain('Download Defaults');
    expect(harness.routeNativeElement!.textContent).toContain('Network & Downloads');
    expect(harness.routeNativeElement!.textContent).toContain('Notifications');
    expect(harness.routeNativeElement!.textContent).toContain('Popups');

    await harness.navigateByUrl('/settings/defaults');
    harness.detectChanges();
    expect(router.url).toBe('/settings/defaults');
    expect(harness.routeNativeElement!.querySelector('h1')?.textContent?.trim()).toBe(
      'Download Defaults',
    );

    const prefs = TestBed.inject(SettingsService);
    const switches = harness.routeNativeElement!.querySelectorAll(
      '[role="switch"]',
    ) as NodeListOf<HTMLButtonElement>;
    // switches[0] is separate .srt (disabled while defaultCaptions === 'off'), switches[1] is Frame Size open
    expect(switches[0].disabled).toBe(true);
    switches[1].click();
    harness.detectChanges();
    expect(prefs.settings().defaultFrameSizeOpen).toBe(true);

    await harness.navigateByUrl('/settings/downloads');
    harness.detectChanges();
    expect(harness.routeNativeElement!.textContent).toContain('Auto-retries');
    expect(harness.routeNativeElement!.textContent).toContain('Speed limit');
    expect(harness.routeNativeElement!.textContent).toContain('Browser cookies');

    await harness.navigateByUrl('/settings/ytdlp');
    harness.detectChanges();

    // Update button appears when a newer version is available and disappears after updating
    prefs.ytdlpVersion.set('2025.12.01');
    prefs.latestYtdlpVersion.set('2025.12.04');
    harness.detectChanges();
    const updateBtn = harness.routeNativeElement!.querySelector('.sd__version-actions button') as HTMLButtonElement;
    expect(updateBtn).toBeTruthy();
    expect(updateBtn.textContent).toContain('Update to 2025.12.04');
    updateBtn.click();
    harness.detectChanges();
    expect(harness.routeNativeElement!.querySelector('.sd__version-actions button')).toBeNull();

    const channelBtns = Array.from(
      harness.routeNativeElement!.querySelectorAll('d4m-segmented-control button'),
    ) as HTMLButtonElement[];
    expect(channelBtns.map((b) => b.textContent?.trim())).toEqual(['Stable', 'Nightly']);
    channelBtns[1].click();
    harness.detectChanges();
    expect(prefs.settings().ytdlpChannel).toBe('nightly');
  });
});
