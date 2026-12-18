import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  HostListener,
  Injectable,
  computed,
  inject,
  input,
  model,
  signal,
  viewChild,
} from '@angular/core';
import { FrameCropRegion, FrameSizeSettings, TrimOutputMode, TrimSegment } from '@core/models';
import { IconComponent } from '@shared/ui/icon';
import { TogglePanelComponent } from '@features/single/components/toggle-panel';
import {
  ASPECT_OPTIONS,
  AspectPreset,
  CORNERS,
  DEFAULT_SOURCE_ASPECT,
  DragMode,
  EDGES,
  FILL_OPTIONS,
  FillType,
  applyCropPointerDrag,
  defaultFrameSizeSettings,
  fitCropForRatio,
  formatCropSummary,
  nudgeCropByKey,
  resolveAspectRatio,
  round1,
} from '@features/single/components/frame-size/frameSizeMath';
import { resolveApiBaseUrl } from '@core/services/api-base';
import { formatClock } from './formatClock';
import { TimeShiftInputComponent } from './time-shift-input.component';
import { mergePlayRanges, nextSeekTarget, resolvePinTargetIndex } from './trimPlayback';

let nextMaskId = 0;

export const DEFAULT_PREVIEW_VOLUME = 0.6;

/** Preserves preview volume and mute state across videos within the current app session. */
@Injectable({ providedIn: 'root' })
export class PreviewAudioStateService {
  readonly muted = signal(false);
  readonly volume = signal(DEFAULT_PREVIEW_VOLUME);
}

const SEGMENT_COLORS = [
  '#5EC8FF', // seg 1 - cyan
  '#FF5C6C', // seg 2 - coral
  '#5FD38D', // seg 3 - green
  '#FFD84D', // seg 4 - amber
  '#B388FF', // seg 5 - purple
  '#FF9F43', // seg 6 - orange
];

export interface TimelineSegment {
  index: number;
  label: string;
  shortLabel: string;
  startSec: number;
  endSec: number;
  startPct: number;
  endPct: number;
  color: string;
  virtual: boolean;
}

@Component({
  selector: 'd4m-trim-video',
  templateUrl: './trim-video.component.html',
  styleUrl: './trim-video.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [IconComponent, TogglePanelComponent, TimeShiftInputComponent],
})
export class TrimVideoComponent {
  readonly open = model(false);
  readonly durationSec = input<number | null>(null);
  readonly videoUrl = input<string | null>(null);
  readonly thumbnailUrl = input<string | null>(null);
  readonly segments = model<TrimSegment[]>([]);
  readonly trimModes = model<TrimOutputMode[]>(['joined']);
  readonly frameSizeOn = model(false);
  readonly frameSize = model<FrameSizeSettings>(defaultFrameSizeSettings());
  readonly sourceAspect = input<number>(DEFAULT_SOURCE_ASPECT);
  readonly frameSizeDisabled = input(false);

  protected readonly fillOptions = FILL_OPTIONS;
  protected readonly aspectOptions = ASPECT_OPTIONS;
  protected readonly cropEdges = EDGES;
  protected readonly cropCorners = CORNERS;
  protected readonly trimOutputOptions: readonly { value: TrimOutputMode; label: string }[] = [
    { value: 'joined', label: 'Merge segments' },
    { value: 'clips', label: 'Separate clips' },
    { value: 'gif', label: 'Animated GIF' },
  ];

  protected readonly safeSourceAspect = computed(() => {
    const r = this.sourceAspect();
    return Number.isFinite(r) && r > 0 ? r : DEFAULT_SOURCE_ASPECT;
  });
  protected readonly crop = computed<FrameCropRegion>(
    () => this.frameSize().crop ?? { x: 0, y: 0, width: 1, height: 1 },
  );
  protected readonly cropSummary = computed(() => formatCropSummary(this.crop()));
  protected readonly outsideMaskId = `fs-outside-mask-${++nextMaskId}`;
  protected readonly cropDragging = signal<DragMode | null>(null);
  private cropDragStartX = 0;
  private cropDragStartY = 0;
  private cropDragStartBox: FrameCropRegion = { x: 0, y: 0, width: 1, height: 1 };

  /** -1 = "All segments" overview; 0..n-1 = specific segment index. */
  readonly selectedIndex = signal(-1);
  private readonly lastTouchedIndex = signal<number | null>(null);
  readonly dragging = signal<{ segIndex: number; which: 'start' | 'end' } | null>(null);
  private readonly audioState = inject(PreviewAudioStateService);
  readonly playing = signal(false);
  readonly muted = this.audioState.muted;
  readonly volume = this.audioState.volume;
  readonly expanded = signal(false);
  protected readonly expandedPlaceholderHeight = signal<number | null>(null);
  private savedScrollY: number | null = null;
  private readonly trimRootRef = viewChild<ElementRef<HTMLElement>>('trimRoot');
  readonly currentTimeSec = signal(0);

  private readonly videoFailed = signal(false);
  protected readonly buffering = signal(false);
  private readonly previewNonce = signal(0);
  private readonly detectedDurationSec = signal<number | null>(null);
  private readonly effectiveDuration = computed(() => this.durationSec() ?? this.detectedDurationSec());
  protected readonly previewKind = computed<'proxy' | 'fallback'>(() => {
    if (!this.open() || !this.videoUrl()) return 'fallback';
    return this.videoFailed() ? 'fallback' : 'proxy';
  });
  protected readonly proxySrc = computed(() => {
    const url = this.videoUrl();
    if (!url || this.previewKind() !== 'proxy') return null;
    const nonce = this.previewNonce();
    const bust = nonce > 0 ? `&refresh=true&_=${nonce}` : '';
    return `${resolveApiBaseUrl()}/preview?url=${encodeURIComponent(url)}${bust}`;
  });

  private readonly destroyRef = inject(DestroyRef);
  private playTimer: ReturnType<typeof setInterval> | null = null;
  private readonly trackRef = viewChild<ElementRef<HTMLElement>>('track');
  private readonly videoElRef = viewChild<ElementRef<HTMLVideoElement>>('videoEl');
  private readonly stageRef = viewChild<ElementRef<HTMLElement>>('stage');

  constructor() {
    this.destroyRef.onDestroy(() => this.stopTimer());
  }

  protected readonly playheadPercent = computed(() => {
    const max = this.maxSec();
    if (max <= 0) return 0;
    return Math.min(100, Math.max(0, (this.currentTimeSec() / max) * 100));
  });

  protected readonly disabled = computed(() => {
    const d = this.effectiveDuration();
    return (d == null || d <= 0) && !this.videoUrl();
  });
  protected readonly maxSec = computed(() => Math.max(0, this.effectiveDuration() ?? 0));

  /** Active index clamped: -1 for "All segments", or 0..segments.length-1. */
  protected readonly activeIndex = computed(() => {
    const len = this.segments().length;
    const idx = this.selectedIndex();
    if (idx < 0 || idx >= len) return -1;
    return idx;
  });

  protected readonly isAllSelected = computed(() => this.activeIndex() === -1);

  /** Segments rendered on the timeline (all segments when "All segments" is selected, or the active one). */
  protected readonly timelineSegments = computed<TimelineSegment[]>(() => {
    const max = this.maxSec();
    const list = this.segments();
    const toPercent = (sec: number) => (max > 0 ? (sec / max) * 100 : 0);

    if (list.length === 0) {
      return [
        {
          index: 0,
          label: 'Segment 1',
          shortLabel: 'seg 1',
          startSec: 0,
          endSec: max,
          startPct: 0,
          endPct: max > 0 ? 100 : 0,
          color: SEGMENT_COLORS[0],
          virtual: true,
        },
      ];
    }

    const active = this.activeIndex();
    const mapped = list.map((seg, i) => ({
      index: i,
      label: `Segment ${i + 1}`,
      shortLabel: `seg ${i + 1}`,
      startSec: seg.startSec,
      endSec: seg.endSec,
      startPct: toPercent(seg.startSec),
      endPct: toPercent(seg.endSec),
      color: this.segmentColor(i),
      virtual: false,
    }));

    return active === -1 ? mapped : [mapped[active]];
  });

  protected readonly timelineStartLabel = computed(() => {
    const active = this.activeIndex();
    if (active === -1) return this.formatTime(0);
    return this.formatTime(this.segments()[active].startSec);
  });

  protected readonly timelineEndLabel = computed(() => {
    const active = this.activeIndex();
    if (active === -1) return this.formatTime(this.maxSec());
    return this.formatTime(this.segments()[active].endSec);
  });

  /** Row 0 is "All segments", rows 1..n are Segment 1..n. */
  protected readonly railDotTop = computed(() => `${(this.activeIndex() + 1) * 52 + 15}px`);

  protected readonly railDotColor = computed(() => {
    const active = this.activeIndex();
    return active === -1 ? 'var(--color-primary)' : this.segmentColor(active);
  });

  protected segmentColor(index: number): string {
    return SEGMENT_COLORS[index % SEGMENT_COLORS.length];
  }

  protected formatTime(sec: number): string {
    return formatClock(sec);
  }

  protected playFromStart(): void {
    const start = this.playRanges()[0]?.startSec ?? 0;
    this.seekTo(start);
    this.startPlayback();
  }

  @HostListener('document:keydown.escape')
  onEscape(): void {
    if (this.expanded()) {
      this.setExpanded(false);
    }
  }

  protected toggleMute(): void {
    const next = !this.muted();
    this.muted.set(next);
    if (!next && this.volume() === 0) {
      this.volume.set(DEFAULT_PREVIEW_VOLUME);
    }
    const video = this.videoElRef()?.nativeElement;
    if (video) {
      video.volume = this.volume();
      video.muted = next;
    }
  }

  protected onVolumeInput(event: Event): void {
    const val = Number((event.target as HTMLInputElement).value);
    const clamped = Number.isFinite(val) ? Math.min(1, Math.max(0, val)) : 1;
    this.volume.set(clamped);
    const shouldMute = clamped === 0;
    this.muted.set(shouldMute);
    const video = this.videoElRef()?.nativeElement;
    if (video) {
      video.volume = clamped;
      video.muted = shouldMute;
    }
  }

  protected toggleExpand(): void {
    this.setExpanded(!this.expanded());
  }

  private setExpanded(next: boolean): void {
    if (next) {
      this.savedScrollY = typeof window !== 'undefined' ? window.scrollY : null;
      const height = this.trimRootRef()?.nativeElement.offsetHeight ?? 0;
      this.expandedPlaceholderHeight.set(height > 0 ? height : null);
      this.expanded.set(true);
      return;
    }

    this.expanded.set(false);
    this.expandedPlaceholderHeight.set(null);
    const restoreY = this.savedScrollY;
    this.savedScrollY = null;
    if (restoreY !== null && typeof window !== 'undefined') {
      requestAnimationFrame(() => {
        window.scrollTo({ top: restoreY, behavior: 'instant' as ScrollBehavior });
      });
    }
  }

  protected toggleFrameSize(): void {
    if (this.frameSizeDisabled()) return;
    const next = !this.frameSizeOn();
    if (next) {
      this.pausePlayback();
    }
    this.frameSizeOn.set(next);
  }

  protected toggleTrimMode(mode: TrimOutputMode): void {
    this.trimModes.update((cur) => {
      if (cur.includes(mode)) {
        return cur.length > 1 ? cur.filter((m) => m !== mode) : cur;
      }
      return [...cur, mode];
    });
  }

  protected setFrameFill(fill: FillType): void {
    this.frameSize.update((v) => ({ ...v, fill }));
  }

  protected setFrameAspect(aspect: AspectPreset): void {
    const srcAspect = this.safeSourceAspect();
    this.frameSize.update((v) => {
      const ratio = resolveAspectRatio(aspect, v.customW, v.customH);
      return { ...v, aspect, crop: fitCropForRatio(ratio, srcAspect) };
    });
  }

  protected onFrameCustomChange(dim: 'customW' | 'customH', event: Event): void {
    const raw = Number((event.target as HTMLInputElement).value);
    const num = Number.isFinite(raw) && raw > 0 ? round1(raw) : undefined;
    const srcAspect = this.safeSourceAspect();
    this.frameSize.update((v) => {
      const nextW = dim === 'customW' ? num : v.customW;
      const nextH = dim === 'customH' ? num : v.customH;
      const ratio = resolveAspectRatio('custom', nextW, nextH);
      return {
        ...v,
        aspect: 'custom',
        [dim]: num,
        crop: fitCropForRatio(ratio, srcAspect),
      };
    });
  }

  protected onCropPointerDown(mode: DragMode, event: PointerEvent): void {
    event.preventDefault();
    event.stopPropagation();
    (event.target as HTMLElement).setPointerCapture(event.pointerId);
    this.cropDragging.set(mode);
    this.cropDragStartX = event.clientX;
    this.cropDragStartY = event.clientY;
    this.cropDragStartBox = { ...this.crop() };
  }

  protected onCropPointerMove(event: PointerEvent): void {
    const mode = this.cropDragging();
    if (!mode) return;
    const stage = this.stageRef()?.nativeElement;
    if (!stage) return;
    const rect = stage.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;

    const dx = (event.clientX - this.cropDragStartX) / rect.width;
    const dy = (event.clientY - this.cropDragStartY) / rect.height;
    this.frameSize.update((v) =>
      applyCropPointerDrag(v, this.cropDragStartBox, mode, dx, dy, this.safeSourceAspect()),
    );
  }

  protected onCropPointerUp(event: PointerEvent): void {
    if (this.cropDragging()) {
      (event.target as HTMLElement).releasePointerCapture(event.pointerId);
      this.cropDragging.set(null);
    }
  }

  protected onCropKeyDown(event: KeyboardEvent): void {
    const nextCrop = nudgeCropByKey(this.crop(), event.key, event.shiftKey);
    if (!nextCrop) return;
    event.preventDefault();
    this.frameSize.update((v) => ({ ...v, crop: nextCrop }));
  }

  protected refreshPreview(): void {
    this.pausePlayback();
    this.videoFailed.set(false);
    this.buffering.set(true);
    this.previewNonce.update((n) => n + 1);
  }

  protected togglePlay(): void {
    if (this.playing()) {
      this.pausePlayback();
    } else {
      this.startPlayback();
    }
  }

  protected pinBound(which: 'start' | 'end'): void {
    const cur = Math.round(this.currentTimeSec());
    const target = resolvePinTargetIndex(
      this.segments(),
      this.activeIndex(),
      cur,
      this.lastTouchedIndex(),
    );
    this.lastTouchedIndex.set(target);
    this.updateBound(target, which, cur);
  }

  protected stepTime(deltaSec: number): void {
    const max = this.maxSec();
    if (max <= 0) return;
    const video = this.previewKind() === 'proxy' ? this.videoElRef()?.nativeElement : undefined;
    const base = video && Number.isFinite(video.currentTime) ? video.currentTime : this.currentTimeSec();
    const next = Math.min(max, Math.max(0, base + deltaSec));
    if (video) {
      video.currentTime = next;
    }
    this.currentTimeSec.set(Math.round(next));
  }

  protected onTrackClick(event: MouseEvent): void {
    const target = event.target as HTMLElement;
    if (target.closest('.knob')) return;
    const track = this.trackRef()?.nativeElement;
    if (!track) return;
    const rect = track.getBoundingClientRect();
    if (rect.width <= 0) return;
    const ratio = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
    this.seekTo(Math.round(ratio * this.maxSec()));
  }

  protected onVideoLoadedMetadata(): void {
    const video = this.videoElRef()?.nativeElement;
    if (video) {
      video.volume = this.volume();
      video.muted = this.muted();
    }
    const dur = video?.duration;
    if (typeof dur === 'number' && Number.isFinite(dur) && dur > 0) {
      this.detectedDurationSec.set(Math.round(dur));
    }
  }

  protected onVideoTimeUpdate(): void {
    const video = this.videoElRef()?.nativeElement;
    if (!video || video.seeking) return;
    const rawTime = video.currentTime;
    this.currentTimeSec.set(Math.floor(rawTime));
    if (!this.playing()) return;

    const jumpTo = nextSeekTarget(rawTime, this.playRanges());
    if (jumpTo !== null) {
      this.seekTo(jumpTo);
    }
  }

  protected onVideoWaiting(): void {
    this.buffering.set(true);
  }

  protected onVideoReady(): void {
    this.buffering.set(false);
  }

  protected onVideoPlay(): void {
    this.playing.set(true);
    this.buffering.set(false);
  }

  protected onVideoPause(): void {
    this.playing.set(false);
    this.buffering.set(false);
  }

  protected onVideoError(): void {
    const video = this.videoElRef()?.nativeElement;
    console.error(
      '[trim-video] video error ' +
        JSON.stringify({
          code: video?.error?.code,
          message: video?.error?.message,
          src: video?.currentSrc,
        }),
    );
    this.videoFailed.set(true);
    this.buffering.set(false);
    this.pausePlayback();
  }

  private seekTo(sec: number): void {
    this.currentTimeSec.set(sec);
    if (this.previewKind() === 'proxy') {
      const video = this.videoElRef()?.nativeElement;
      if (video) video.currentTime = sec;
    }
  }

  private startPlayback(): void {
    if (this.maxSec() <= 0) return;
    if (this.previewKind() === 'proxy') {
      const video = this.videoElRef()?.nativeElement;
      if (video) {
        video.volume = this.volume();
        video.muted = this.muted();
        this.playing.set(true);
        void video.play().catch((err: unknown) => {
          if ((err as { name?: string } | null)?.name === 'AbortError') return;
          this.onVideoError();
        });
        return;
      }
    }
    this.stopTimer();
    this.playing.set(true);
    this.playTimer = setInterval(() => this.tickPlayback(), 1000);
  }

  protected pausePlayback(): void {
    this.stopTimer();
    this.playing.set(false);
    if (this.previewKind() === 'proxy') {
      this.videoElRef()?.nativeElement?.pause();
    }
  }

  private stopTimer(): void {
    if (this.playTimer !== null) {
      clearInterval(this.playTimer);
      this.playTimer = null;
    }
  }

  private playRanges(): TrimSegment[] {
    return mergePlayRanges(this.segments(), this.activeIndex(), this.maxSec());
  }

  private tickPlayback(): void {
    const next = this.currentTimeSec() + 1;
    const jumpTo = nextSeekTarget(next, this.playRanges());
    this.currentTimeSec.set(jumpTo ?? next);
  }

  protected touchSegment(index: number): void {
    if (index >= 0) {
      this.lastTouchedIndex.set(index);
    }
  }

  protected selectSegment(index: number): void {
    this.selectedIndex.set(index);
    this.touchSegment(index);
  }

  protected addSegment(): void {
    const max = this.maxSec();
    const next = [...this.segments(), { startSec: 0, endSec: max }];
    this.segments.set(next);
    const idx = next.length - 1;
    this.selectedIndex.set(idx);
    this.lastTouchedIndex.set(idx);
  }

  protected removeSegment(index: number, event: Event): void {
    event.stopPropagation();
    const current = this.segments();
    if (index < 0 || index >= current.length) return;
    const next = current.filter((_, i) => i !== index);
    this.segments.set(next);
    if (next.length === 0 || this.selectedIndex() >= next.length) {
      this.selectedIndex.set(next.length - 1);
    }
    const touched = this.lastTouchedIndex();
    if (touched !== null) {
      if (next.length === 0) this.lastTouchedIndex.set(null);
      else if (touched >= next.length) this.lastTouchedIndex.set(next.length - 1);
    }
  }

  protected onKnobKeyDown(segIndex: number, which: 'start' | 'end', event: KeyboardEvent): void {
    const step = event.shiftKey ? 10 : 1;
    let delta = 0;
    if (event.key === 'ArrowLeft' || event.key === 'ArrowDown') delta = -step;
    else if (event.key === 'ArrowRight' || event.key === 'ArrowUp') delta = step;
    else return;

    event.preventDefault();
    const list = this.segments();
    const seg = list[segIndex] ?? { startSec: 0, endSec: this.maxSec() };
    const newVal = (which === 'start' ? seg.startSec : seg.endSec) + delta;
    this.updateBound(segIndex, which, newVal);
  }

  protected onKnobPointerDown(segIndex: number, which: 'start' | 'end', event: PointerEvent): void {
    event.preventDefault();
    (event.target as HTMLElement).setPointerCapture(event.pointerId);
    this.touchSegment(segIndex);
    this.dragging.set({ segIndex, which });
  }

  protected onKnobPointerMove(segIndex: number, which: 'start' | 'end', event: PointerEvent): void {
    const drag = this.dragging();
    if (!drag || drag.segIndex !== segIndex || drag.which !== which) return;
    const track = this.trackRef()?.nativeElement;
    if (!track) return;
    const rect = track.getBoundingClientRect();
    if (rect.width <= 0) return;
    const ratio = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
    const sec = Math.round(ratio * this.maxSec());
    this.updateBound(segIndex, which, sec);
  }

  protected onKnobPointerUp(segIndex: number, which: 'start' | 'end', event: PointerEvent): void {
    const drag = this.dragging();
    if (drag && drag.segIndex === segIndex && drag.which === which) {
      (event.target as HTMLElement).releasePointerCapture(event.pointerId);
      this.dragging.set(null);
    }
  }

  protected onSegmentTimeChange(segIndex: number, which: 'start' | 'end', sec: number): void {
    this.touchSegment(segIndex);
    this.updateBound(segIndex, which, sec);
  }

  private updateBound(segIndex: number, which: 'start' | 'end', rawSec: number): void {
    const max = this.maxSec();
    if (max <= 0) return;

    const current = this.segments();
    const list: TrimSegment[] =
      current.length === 0 ? [{ startSec: 0, endSec: max }] : current.map((s) => ({ ...s }));
    const target = list[segIndex];
    if (!target) return;

    if (which === 'start') {
      target.startSec = Math.max(0, Math.min(rawSec, target.endSec - 1));
    } else {
      target.endSec = Math.min(max, Math.max(rawSec, target.startSec + 1));
    }
    this.segments.set(list);
  }
}
