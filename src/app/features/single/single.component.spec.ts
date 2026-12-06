import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { of, throwError } from 'rxjs';
import { FetchResult } from '@core/models';
import { DownloadService } from '@core/services/download.service';
import { FetchInfoService } from '@core/services/fetch-info.service';
import { SingleComponent } from './single.component';

const MOCK_RESULT: FetchResult = {
  kind: 'single',
  catalog: {
    qualities: ['2160p', '1080p', '720p'],
    videoFormats: ['mp4', 'mkv'],
    audioFormats: ['mp3', 'm4a'],
    bitrates: [128, 192, 320],
  },
  items: [
    {
      id: 'v1',
      url: 'https://example.com/watch?v=1',
      title: 'My Video: Test?',
      durationSec: 120,
      thumbnailUrl: null,
      sizeBytes: 41_943_040,
      channelName: 'Test Channel',
    },
  ],
  failed: [],
};

describe('SingleComponent', () => {
  let downloadSpy: { start: ReturnType<typeof vi.fn> };
  let routerSpy: { navigate: ReturnType<typeof vi.fn> };

  beforeEach(async () => {
    downloadSpy = { start: vi.fn().mockReturnValue(of(void 0)) };
    routerSpy = { navigate: vi.fn() };

    await TestBed.configureTestingModule({
      imports: [SingleComponent],
      providers: [
        { provide: FetchInfoService, useValue: { lastResult: signal(MOCK_RESULT) } },
        { provide: DownloadService, useValue: downloadSpy },
        { provide: Router, useValue: routerSpy },
      ],
    }).compileComponents();
  });

  it('renders .single grid with real components and toggles fs-on / trim-on classes', () => {
    const fixture = TestBed.createComponent(SingleComponent);
    fixture.detectChanges();

    const grid = fixture.nativeElement.querySelector('.single') as HTMLElement;
    expect(grid.classList.contains('fs-on')).toBe(false);
    expect(grid.classList.contains('trim-on')).toBe(false);
    expect(fixture.nativeElement.querySelector('d4m-page-container')).toBeTruthy();
    expect(fixture.nativeElement.querySelector('d4m-download-options')).toBeTruthy();

    const trimBtn = fixture.nativeElement.querySelector('.a-trim [role="switch"]') as HTMLButtonElement;
    trimBtn.click();
    fixture.detectChanges();
    expect(grid.classList.contains('trim-on')).toBe(true);

    const fsBtn = fixture.nativeElement.querySelector('.a-trim .ctrl-btn--fs') as HTMLButtonElement;
    fsBtn.click();
    fixture.detectChanges();
    expect(grid.classList.contains('fs-on')).toBe(true);
  });

  it('updates live estimated size and sends request of 1 on download', () => {
    const fixture = TestBed.createComponent(SingleComponent);
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.a-info')?.textContent).toContain('40 MB');

    const qualitySel = fixture.nativeElement.querySelector('d4m-quality select') as HTMLSelectElement;
    qualitySel.value = '2'; // 720p
    qualitySel.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.a-info')?.textContent).toContain('23 MB');

    const dlBtn = fixture.nativeElement.querySelector('.a-download button') as HTMLButtonElement;
    dlBtn.click();

    expect(downloadSpy.start).toHaveBeenCalledTimes(1);
    const reqs = downloadSpy.start.mock.calls[0][0];
    expect(reqs).toHaveLength(1);
    expect(reqs[0].extras.fileName).toBe('My Video Test.mp4');
    expect(reqs[0].extras.trim).toBeNull();
    expect(routerSpy.navigate).toHaveBeenCalledWith(['/downloads']);
  });

  it('shows error message when DownloadService.start fails', () => {
    downloadSpy.start.mockReturnValue(throwError(() => new Error('fail')));
    const fixture = TestBed.createComponent(SingleComponent);
    fixture.detectChanges();

    const dlBtn = fixture.nativeElement.querySelector('.a-download button') as HTMLButtonElement;
    dlBtn.click();
    fixture.detectChanges();

    const err = fixture.nativeElement.querySelector('.single__error') as HTMLElement;
    expect(err.textContent).toContain("Couldn't start the download. Try again.");
  });

  it('disables Frame Size and sends frameSize: null in audio-only mode', () => {
    const fixture = TestBed.createComponent(SingleComponent);
    fixture.detectChanges();

    const trimBtn = fixture.nativeElement.querySelector('.a-trim [role="switch"]') as HTMLButtonElement;
    trimBtn.click();
    fixture.detectChanges();

    const fsBtn = fixture.nativeElement.querySelector('.a-trim .ctrl-btn--fs') as HTMLButtonElement;
    fsBtn.click();
    fixture.detectChanges();

    const pills = Array.from(fixture.nativeElement.querySelectorAll('d4m-video-audio-select button')) as HTMLButtonElement[];
    pills.find((b) => b.textContent?.toLowerCase().includes('audio only'))?.click();
    fixture.detectChanges();

    const fsBtnAfter = fixture.nativeElement.querySelector('.a-trim .ctrl-btn--fs') as HTMLButtonElement;
    expect(fsBtnAfter.disabled).toBe(true);

    const dlBtn = fixture.nativeElement.querySelector('.a-download button') as HTMLButtonElement;
    dlBtn.click();
    expect(downloadSpy.start.mock.calls[0][0][0].extras.frameSize).toBeNull();
  });

  it('sends null trim/trimModes/frameSize when Trim & Frame Size is closed even if Frame Size was toggled on', () => {
    const fixture = TestBed.createComponent(SingleComponent);
    fixture.detectChanges();

    const trimBtn = fixture.nativeElement.querySelector('.a-trim [role="switch"]') as HTMLButtonElement;
    trimBtn.click();
    fixture.detectChanges();

    const fsBtn = fixture.nativeElement.querySelector('.a-trim .ctrl-btn--fs') as HTMLButtonElement;
    fsBtn.click();
    fixture.detectChanges();

    // Close Trim & Frame Size again; frameSize should not be sent when panel is off.
    trimBtn.click();
    fixture.detectChanges();

    const dlBtn = fixture.nativeElement.querySelector('.a-download button') as HTMLButtonElement;
    dlBtn.click();
    const extras = downloadSpy.start.mock.calls[0][0][0].extras;
    expect(extras.trim).toBeNull();
    expect(extras.trimModes).toBeNull();
    expect(extras.frameSize).toBeNull();
  });

  it('sends trim segments, multiple trimModes, and frameSize when enabled', () => {
    const fixture = TestBed.createComponent(SingleComponent);
    fixture.detectChanges();

    const trimBtn = fixture.nativeElement.querySelector('.a-trim [role="switch"]') as HTMLButtonElement;
    trimBtn.click();
    fixture.detectChanges();

    const addSegBtn = fixture.nativeElement.querySelector('.a-trim .add') as HTMLButtonElement;
    addSegBtn.click();
    fixture.detectChanges();

    const modeBtns = Array.from(
      fixture.nativeElement.querySelectorAll('.a-trim .trim-outputs__pill'),
    ) as HTMLButtonElement[];
    modeBtns.find((b) => b.textContent?.includes('Separate clips'))?.click();
    modeBtns.find((b) => b.textContent?.includes('Animated GIF'))?.click();
    fixture.detectChanges();

    const fsBtn = fixture.nativeElement.querySelector('.a-trim .ctrl-btn--fs') as HTMLButtonElement;
    fsBtn.click();
    fixture.detectChanges();

    const dlBtn = fixture.nativeElement.querySelector('.a-download button') as HTMLButtonElement;
    dlBtn.click();
    const extras = downloadSpy.start.mock.calls[0][0][0].extras;
    expect(extras.trim?.length).toBe(1);
    expect(extras.trimModes).toEqual(['joined', 'clips', 'gif']);
    expect(extras.frameSize).not.toBeNull();
  });

  it('still sends custom frameSize after switching back from Frame Size view to timeline', () => {
    const fixture = TestBed.createComponent(SingleComponent);
    fixture.detectChanges();

    const trimBtn = fixture.nativeElement.querySelector('.a-trim [role="switch"]') as HTMLButtonElement;
    trimBtn.click();
    fixture.detectChanges();

    const fsBtn = fixture.nativeElement.querySelector('.a-trim .ctrl-btn--fs') as HTMLButtonElement;
    fsBtn.click();
    fixture.detectChanges();

    // Change fill to blur so frameSize is non-default, then switch back to timeline view.
    const blurBtn = Array.from(
      fixture.nativeElement.querySelectorAll('.a-trim .fs-panel__pill'),
    ).find((el) => (el as HTMLElement).textContent?.trim() === 'Blur') as HTMLButtonElement;
    blurBtn.click();
    fixture.detectChanges();

    fsBtn.click();
    fixture.detectChanges();

    const dlBtn = fixture.nativeElement.querySelector('.a-download button') as HTMLButtonElement;
    dlBtn.click();
    const extras = downloadSpy.start.mock.calls[0][0][0].extras;
    expect(extras.frameSize).not.toBeNull();
    expect(extras.frameSize?.fill).toBe('blur');
  });
});
