import { ComponentFixture, TestBed } from '@angular/core/testing';
import { TrimVideoComponent } from './trim-video.component';
import { mergePlayRanges, nextSeekTarget, resolvePinTargetIndex } from './trimPlayback';

describe('TrimVideoComponent', () => {
  let fixture: ComponentFixture<TrimVideoComponent>;
  let component: TrimVideoComponent;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [TrimVideoComponent],
    }).compileComponents();

    fixture = TestBed.createComponent(TrimVideoComponent);
    component = fixture.componentInstance;
  });

  it('disables when durationSec is null', () => {
    fixture.componentRef.setInput('durationSec', null);
    fixture.detectChanges();
    expect(component['disabled']()).toBe(true);
  });

  it('shows "All segments" by default when segments is empty', () => {
    fixture.componentRef.setInput('durationSec', 120);
    fixture.componentRef.setInput('open', true);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('All segments');
    expect(component.segments().length).toBe(0);
  });

  it('adds and removes segments without treating "All segments" as a segment', () => {
    fixture.componentRef.setInput('durationSec', 120);
    fixture.componentRef.setInput('open', true);
    fixture.detectChanges();

    const addBtn = fixture.nativeElement.querySelector('button.add') as HTMLButtonElement;
    addBtn.click();
    fixture.detectChanges();
    expect(component.segments().length).toBe(1);
    expect(fixture.nativeElement.textContent).toContain('Segment 1');

    addBtn.click();
    fixture.detectChanges();
    expect(component.segments().length).toBe(2);
    expect(fixture.nativeElement.textContent).toContain('Segment 2');

    const removeBtn = fixture.nativeElement.querySelector('button.seg-field__remove') as HTMLButtonElement;
    removeBtn.click();
    fixture.detectChanges();
    expect(component.segments().length).toBe(1);
  });

  it('shows all segments on the timeline without time in "All segments" row', () => {
    fixture.componentRef.setInput('durationSec', 120);
    fixture.componentRef.setInput('segments', [
      { startSec: 10, endSec: 25 },
      { startSec: 40, endSec: 60 },
    ]);
    fixture.componentRef.setInput('open', true);
    fixture.detectChanges();

    const el = fixture.nativeElement as HTMLElement;
    const fields = el.querySelectorAll('.seg-field');
    expect(fields[0].textContent?.trim()).toBe('All segments');

    // Timeline renders knobs for both Segment 1 and Segment 2 with labels
    const tags = Array.from(el.querySelectorAll('.knob__tag')).map((t) => t.textContent?.trim());
    expect(tags).toEqual(['seg 1', 'seg 1', 'seg 2', 'seg 2']);
  });

  it('supports playback controls, precision stepping, and pin start/end', () => {
    fixture.componentRef.setInput('durationSec', 120);
    fixture.componentRef.setInput('segments', [{ startSec: 15, endSec: 60 }]);
    fixture.componentRef.setInput('open', true);
    fixture.detectChanges();

    const playFromStartBtn = fixture.nativeElement.querySelector(
      '.controls .ctrl-btn',
    ) as HTMLButtonElement;
    const scrubBtns = Array.from(
      fixture.nativeElement.querySelectorAll('.scrub-btn'),
    ) as HTMLButtonElement[];
    expect(scrubBtns.map((b) => b.textContent?.trim())).toEqual([
      'Pin start',
      '-5s',
      '-1s',
      '-1f',
      '',
      '+1f',
      '+1s',
      '+5s',
      'Pin end',
    ]);

    // Play from start sets currentTimeSec to segment start (15) and starts playing
    playFromStartBtn.click();
    fixture.detectChanges();
    expect(component.currentTimeSec()).toBe(15);
    expect(component.playing()).toBe(true);

    // Center play/pause button stops playing
    scrubBtns[4].click();
    fixture.detectChanges();
    expect(component.playing()).toBe(false);

    // +5s and -1s step currentTimeSec
    scrubBtns[7].click();
    expect(component.currentTimeSec()).toBe(20);
    scrubBtns[2].click();
    expect(component.currentTimeSec()).toBe(19);

    // Pin start / Pin end update active segment bounds
    component.currentTimeSec.set(25);
    scrubBtns[0].click();
    fixture.detectChanges();
    expect(component.segments()[0].startSec).toBe(25);

    component.currentTimeSec.set(50);
    scrubBtns[8].click();
    fixture.detectChanges();
    expect(component.segments()[0].endSec).toBe(50);
  });

  it('knobs cannot cross each other via keyboard', () => {
    fixture.componentRef.setInput('durationSec', 10);
    fixture.componentRef.setInput('segments', [{ startSec: 5, endSec: 6 }]);
    fixture.componentRef.setInput('open', true);
    fixture.detectChanges();

    const startKnob = fixture.nativeElement.querySelector('.knob.start') as HTMLElement;
    startKnob.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight' }));
    fixture.detectChanges();
    expect(component.segments()[0].startSec).toBe(5);
    expect(component.segments()[0].endSec).toBe(6);
  });

  it('keyboard moves a knob within valid bounds', () => {
    fixture.componentRef.setInput('durationSec', 100);
    fixture.componentRef.setInput('segments', [{ startSec: 10, endSec: 50 }]);
    fixture.componentRef.setInput('open', true);
    fixture.detectChanges();

    const startKnob = fixture.nativeElement.querySelector('.knob.start') as HTMLElement;
    startKnob.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight' }));
    fixture.detectChanges();
    expect(component.segments()[0].startSec).toBe(11);
  });

  it('allows editing segment start/end via shift inputs and updates timeline, while "All segments" is not editable', () => {
    fixture.componentRef.setInput('durationSec', 120);
    fixture.componentRef.setInput('segments', [{ startSec: 1, endSec: 60 }]);
    fixture.componentRef.setInput('open', true);
    fixture.detectChanges();

    const fields = fixture.nativeElement.querySelectorAll('.seg-field');
    expect(fields[0].querySelectorAll('input')).toHaveLength(0);

    const startInput = fields[1].querySelector('input[aria-label="Segment 1 start time"]') as HTMLInputElement;
    startInput.dispatchEvent(new FocusEvent('focus'));
    startInput.setSelectionRange(8, 8);
    startInput.dispatchEvent(new KeyboardEvent('keydown', { key: '5' }));
    fixture.detectChanges();

    // 00:00:01 shifted left + '5' -> 00:00:15 = 15s
    expect(component.segments()[0].startSec).toBe(15);
    const rangeBar = fixture.nativeElement.querySelector('.track__range') as HTMLElement;
    expect(parseFloat(rangeBar.style.left)).toBeCloseTo((15 / 120) * 100, 1);
  });

  it('uses clean proxy <video> for all URLs including YouTube', () => {
    fixture.componentRef.setInput('open', true);
    fixture.componentRef.setInput('durationSec', 120);
    fixture.componentRef.setInput('videoUrl', 'https://www.youtube.com/watch?v=abc123');
    fixture.detectChanges();

    const video = fixture.nativeElement.querySelector('video.preview__media') as HTMLVideoElement;
    expect(video).toBeTruthy();
    expect(video.getAttribute('preload')).toBe('auto');
    expect(video.getAttribute('src')).toContain('/api/preview?url=');
  });

  it('toggles mute and expands player into centered modal with backdrop', () => {
    fixture.componentRef.setInput('open', true);
    fixture.componentRef.setInput('durationSec', 120);
    fixture.componentRef.setInput('videoUrl', 'https://www.youtube.com/watch?v=abc123');
    fixture.detectChanges();

    const muteBtn = fixture.nativeElement.querySelector('[aria-label="Mute"]') as HTMLButtonElement;
    expect(component.volume()).toBe(0.6);
    expect(component.muted()).toBe(false);
    muteBtn.click();
    fixture.detectChanges();
    expect(component.muted()).toBe(true);
    expect(fixture.nativeElement.querySelector('[aria-label="Unmute"]')).toBeTruthy();

    const volSlider = fixture.nativeElement.querySelector('.vol-slider') as HTMLInputElement;
    expect(volSlider).toBeTruthy();
    volSlider.value = '0.4';
    volSlider.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(component.volume()).toBe(0.4);
    expect(component.muted()).toBe(false);

    const expandBtn = fixture.nativeElement.querySelector('[aria-label="Expand player"]') as HTMLButtonElement;
    expandBtn.click();
    fixture.detectChanges();
    expect(component.expanded()).toBe(true);
    expect(fixture.nativeElement.querySelector('.trim-backdrop')).toBeTruthy();
    expect(fixture.nativeElement.querySelector('.right--expanded')).toBeTruthy();

    // Clicking backdrop collapses modal
    (fixture.nativeElement.querySelector('.trim-backdrop') as HTMLElement).click();
    fixture.detectChanges();
    expect(component.expanded()).toBe(false);
    expect(fixture.nativeElement.querySelector('.trim-backdrop')).toBeNull();

    // Volume & mute state persist across new TrimVideoComponent instances in the same session
    const volSlider2 = fixture.nativeElement.querySelector('.vol-slider') as HTMLInputElement;
    volSlider2.value = '0.25';
    volSlider2.dispatchEvent(new Event('input'));
    (fixture.nativeElement.querySelector('[aria-label="Mute"]') as HTMLButtonElement).click();
    fixture.detectChanges();

    const nextFixture = TestBed.createComponent(TrimVideoComponent);
    expect(nextFixture.componentInstance.volume()).toBe(0.25);
    expect(nextFixture.componentInstance.muted()).toBe(true);
    nextFixture.destroy();
  });

  it('merges overlapping ranges, jumps to next segment, loops at end, and resolves overlapping pin target', () => {
    const segments = [
      { startSec: 10, endSec: 25 },
      { startSec: 20, endSec: 35 },
      { startSec: 50, endSec: 60 },
    ];
    const merged = mergePlayRanges(segments, -1, 100);
    expect(merged).toEqual([
      { startSec: 10, endSec: 35 },
      { startSec: 50, endSec: 60 },
    ]);

    expect(nextSeekTarget(15, merged)).toBeNull();
    expect(nextSeekTarget(35, merged)).toBe(50);
    expect(nextSeekTarget(60, merged)).toBe(10);

    // Pin target at overlapping timestamp (22s) prefers last touched overlapping segment
    expect(resolvePinTargetIndex(segments, -1, 22, 1)).toBe(1);
    expect(resolvePinTargetIndex(segments, -1, 22, 0)).toBe(0);
    // At 55s (only segment 2 contains it), picks segment 2 regardless of lastTouched
    expect(resolvePinTargetIndex(segments, -1, 55, 0)).toBe(2);
  });

  it('refreshes preview stream with cache-busting refresh query param', () => {
    fixture.componentRef.setInput('open', true);
    fixture.componentRef.setInput('durationSec', 120);
    fixture.componentRef.setInput('videoUrl', 'https://www.youtube.com/watch?v=abc123');
    fixture.detectChanges();

    const refreshBtn = fixture.nativeElement.querySelector('[aria-label="Refresh video"]') as HTMLButtonElement;
    expect(refreshBtn).toBeTruthy();
    refreshBtn.click();
    fixture.detectChanges();

    const video = fixture.nativeElement.querySelector('video.preview__media') as HTMLVideoElement;
    expect(video.getAttribute('src')).toContain('refresh=true&_=1');
  });

  it('toggles Frame Size mode inside TrimVideo, pauses playback, and updates fill/aspect on video frame', () => {
    fixture.componentRef.setInput('open', true);
    fixture.componentRef.setInput('durationSec', 120);
    fixture.componentRef.setInput('videoUrl', 'https://www.youtube.com/watch?v=abc123');
    fixture.detectChanges();

    const fsToggle = fixture.nativeElement.querySelector('.ctrl-btn--fs') as HTMLButtonElement;
    expect(fsToggle).toBeTruthy();
    fsToggle.click();
    fixture.detectChanges();

    expect(component.frameSizeOn()).toBe(true);
    expect(fixture.nativeElement.querySelector('.fs-frame')).toBeTruthy();
    expect(fixture.nativeElement.querySelector('.fs-panel')).toBeTruthy();
    expect(fixture.nativeElement.querySelector('.scrub-bar')).toBeNull();

    const blurPill = Array.from(
      fixture.nativeElement.querySelectorAll('.fs-panel__pill'),
    ).find((b) => (b as HTMLElement).textContent?.trim() === 'Blur') as HTMLButtonElement;
    blurPill.click();
    fixture.detectChanges();
    expect(component.frameSize().fill).toBe('blur');
  });

  it('toggles download output modes below timeline while keeping at least one active', () => {
    fixture.componentRef.setInput('open', true);
    fixture.componentRef.setInput('durationSec', 120);
    fixture.detectChanges();

    const pills = Array.from(
      fixture.nativeElement.querySelectorAll('.trim-outputs__pill'),
    ) as HTMLButtonElement[];
    expect(pills.map((p) => p.textContent?.trim())).toEqual([
      'Merge segments',
      'Separate clips',
      'Animated GIF',
    ]);
    expect(component.trimModes()).toEqual(['joined']);

    // Cannot uncheck the last remaining active mode
    pills[0].click();
    fixture.detectChanges();
    expect(component.trimModes()).toEqual(['joined']);

    // Can enable Separate clips and Animated GIF alongside or instead
    pills[1].click();
    pills[2].click();
    fixture.detectChanges();
    expect(component.trimModes()).toEqual(['joined', 'clips', 'gif']);
  });
});
