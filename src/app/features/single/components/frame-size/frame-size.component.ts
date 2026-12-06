import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  input,
  model,
  signal,
  viewChild,
} from '@angular/core';
import { FrameCropRegion, FrameSizeSettings } from '@core/models';
import { IconComponent } from '@shared/ui/icon';
import { TogglePanelComponent } from '../toggle-panel';
import {
  ASPECT_OPTIONS,
  AspectPreset,
  CORNERS,
  CornerHandle,
  DEFAULT_SOURCE_ASPECT,
  DragMode,
  EDGES,
  EdgeHandle,
  FILL_OPTIONS,
  FillType,
  applyCropPointerDrag,
  defaultFrameSizeSettings,
  fitCropForRatio,
  formatCropSummary,
  nudgeCropByKey,
  resolveAspectRatio,
  round1,
} from './frameSizeMath';

export type { AspectPreset, CornerHandle, DragMode, EdgeHandle, FillType };
export { defaultFrameSizeSettings };

const PREVIEW_MAX_W = 184;
const PREVIEW_MAX_H = 120;

@Component({
  selector: 'd4m-frame-size',
  imports: [TogglePanelComponent, IconComponent],
  templateUrl: './frame-size.component.html',
  styleUrl: './frame-size.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FrameSizeComponent {
  readonly open = model(false);
  readonly value = model<FrameSizeSettings>(defaultFrameSizeSettings());
  readonly thumbnailUrl = input<string | null>(null);
  readonly sourceAspect = input<number>(DEFAULT_SOURCE_ASPECT);
  readonly disabled = input(false);

  protected readonly safeSourceAspect = computed(() => {
    const r = this.sourceAspect();
    return Number.isFinite(r) && r > 0 ? r : DEFAULT_SOURCE_ASPECT;
  });

  protected readonly previewWidthPx = computed(() =>
    Math.round(Math.min(PREVIEW_MAX_W, PREVIEW_MAX_H * this.safeSourceAspect())),
  );

  private readonly previewRef = viewChild<ElementRef<HTMLElement>>('preview');
  protected readonly dragging = signal<DragMode | null>(null);

  private dragStartClientX = 0;
  private dragStartClientY = 0;
  private dragStartCrop: FrameCropRegion = { x: 0, y: 0, width: 1, height: 1 };

  protected readonly fillOptions = FILL_OPTIONS;
  protected readonly aspectOptions = ASPECT_OPTIONS;
  protected readonly edges = EDGES;
  protected readonly corners = CORNERS;

  protected readonly crop = computed<FrameCropRegion>(
    () => this.value().crop ?? { x: 0, y: 0, width: 1, height: 1 },
  );

  protected readonly cropSummary = computed(() => formatCropSummary(this.crop()));

  protected setFill(fill: FillType): void {
    this.value.update((v) => ({ ...v, fill }));
  }

  protected setAspect(aspect: AspectPreset): void {
    const srcAspect = this.safeSourceAspect();
    this.value.update((v) => {
      const ratio = resolveAspectRatio(aspect, v.customW, v.customH);
      return { ...v, aspect, crop: fitCropForRatio(ratio, srcAspect) };
    });
  }

  protected onCustomChange(dim: 'customW' | 'customH', event: Event): void {
    const raw = Number((event.target as HTMLInputElement).value);
    const num = Number.isFinite(raw) && raw > 0 ? round1(raw) : undefined;
    const srcAspect = this.safeSourceAspect();
    this.value.update((v) => {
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

  protected onFramePointerDown(mode: DragMode, event: PointerEvent): void {
    event.preventDefault();
    event.stopPropagation();
    (event.target as HTMLElement).setPointerCapture(event.pointerId);
    this.dragging.set(mode);
    this.dragStartClientX = event.clientX;
    this.dragStartClientY = event.clientY;
    this.dragStartCrop = { ...this.crop() };
  }

  protected onFramePointerMove(event: PointerEvent): void {
    const mode = this.dragging();
    if (!mode) return;
    const preview = this.previewRef()?.nativeElement;
    if (!preview) return;
    const rect = preview.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;

    const dx = (event.clientX - this.dragStartClientX) / rect.width;
    const dy = (event.clientY - this.dragStartClientY) / rect.height;
    this.value.update((v) =>
      applyCropPointerDrag(v, this.dragStartCrop, mode, dx, dy, this.safeSourceAspect()),
    );
  }

  protected onFramePointerUp(event: PointerEvent): void {
    if (this.dragging()) {
      (event.target as HTMLElement).releasePointerCapture(event.pointerId);
      this.dragging.set(null);
    }
  }

  protected onFrameKeyDown(event: KeyboardEvent): void {
    const nextCrop = nudgeCropByKey(this.crop(), event.key, event.shiftKey);
    if (!nextCrop) return;
    event.preventDefault();
    this.value.update((v) => ({ ...v, crop: nextCrop }));
  }
}
