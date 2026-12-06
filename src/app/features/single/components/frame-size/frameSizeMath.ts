import { FrameCropRegion, FrameSizeSettings } from '@core/models';

export type FillType = FrameSizeSettings['fill'];
export type AspectPreset = FrameSizeSettings['aspect'];
export type EdgeHandle = 'n' | 's' | 'e' | 'w';
export type CornerHandle = 'nw' | 'ne' | 'sw' | 'se';
export type DragMode = 'move' | EdgeHandle | CornerHandle;

export const DEFAULT_SOURCE_ASPECT = 16 / 9;
export const MIN_CROP_SIZE = 0.15;

export const EDGES: readonly EdgeHandle[] = ['n', 's', 'e', 'w'];
export const CORNERS: readonly CornerHandle[] = ['nw', 'ne', 'sw', 'se'];

export const FILL_OPTIONS: readonly { value: FillType; label: string }[] = [
  { value: 'crop', label: 'Crop' },
  { value: 'blur', label: 'Blur' },
  { value: 'black', label: 'Black' },
];

export const ASPECT_OPTIONS: readonly {
  value: Exclude<AspectPreset, 'custom'>;
  label: string;
  ratio: number | null;
}[] = [
  { value: 'original', label: 'Original', ratio: null },
  { value: '16:9', label: '16:9', ratio: 16 / 9 },
  { value: '21:9', label: '21:9', ratio: 21 / 9 },
  { value: '4:5', label: '4:5', ratio: 4 / 5 },
  { value: '9:16', label: '9:16', ratio: 9 / 16 },
  { value: '1:1', label: '1:1', ratio: 1 },
  { value: '4:3', label: '4:3', ratio: 4 / 3 },
];

export function round4(n: number): number {
  return Math.round(n * 10000) / 10000;
}

export function round1(n: number): number {
  return Math.round(n * 10) / 10;
}

export function defaultFrameSizeSettings(): FrameSizeSettings {
  return {
    fill: 'crop',
    aspect: 'original',
    customW: 16,
    customH: 9,
    crop: { x: 0, y: 0, width: 1, height: 1 },
  };
}

export function formatCropSummary(crop: FrameCropRegion): string {
  return `${Math.round(crop.x * 100)}%, ${Math.round(crop.y * 100)}% · ${Math.round(crop.width * 100)}×${Math.round(crop.height * 100)}%`;
}

export function resolveAspectRatio(
  aspect: AspectPreset,
  customW?: number,
  customH?: number,
): number | null {
  if (aspect === 'custom') {
    return customW && customW > 0 && customH && customH > 0 ? customW / customH : null;
  }
  return ASPECT_OPTIONS.find((o) => o.value === aspect)?.ratio ?? null;
}

export function fitCropForRatio(ratio: number | null, sourceAspect: number): FrameCropRegion {
  if (!ratio || ratio <= 0) {
    return { x: 0, y: 0, width: 1, height: 1 };
  }
  const rel = ratio / sourceAspect;
  const width = rel >= 1 ? 1 : round4(rel);
  const height = rel >= 1 ? round4(1 / rel) : 1;
  return {
    x: round4((1 - width) / 2),
    y: round4((1 - height) / 2),
    width,
    height,
  };
}

export function ratioFromCrop(
  crop: FrameCropRegion,
  sourceAspect: number,
): { customW: number; customH: number } {
  const ratio = (crop.width * sourceAspect) / Math.max(0.01, crop.height);
  if (ratio >= 1) {
    return { customW: round1(ratio * 9), customH: 9 };
  }
  return { customW: 9, customH: round1(9 / ratio) };
}

export function resizeCornerCrop(
  start: FrameCropRegion,
  corner: CornerHandle,
  dx: number,
  dy: number,
): FrameCropRegion {
  const xSign = corner.includes('e') ? 1 : -1;
  const ySign = corner.includes('s') ? 1 : -1;
  const anchorX = xSign > 0 ? start.x : start.x + start.width;
  const anchorY = ySign > 0 ? start.y : start.y + start.height;
  const maxW = xSign > 0 ? 1 - anchorX : anchorX;
  const maxH = ySign > 0 ? 1 - anchorY : anchorY;

  const scaleX = (start.width + xSign * dx) / start.width;
  const scaleY = (start.height + ySign * dy) / start.height;
  const rawScale = (scaleX + scaleY) / 2;
  const minScale = Math.max(MIN_CROP_SIZE / start.width, MIN_CROP_SIZE / start.height);
  const maxScale = Math.min(maxW / start.width, maxH / start.height);
  const scale = Math.min(maxScale, Math.max(minScale, rawScale));

  const width = round4(start.width * scale);
  const height = round4(start.height * scale);
  const x = xSign > 0 ? anchorX : round4(anchorX - width);
  const y = ySign > 0 ? anchorY : round4(anchorY - height);
  return { x, y, width, height };
}

export function resizeEdgeCrop(
  start: FrameCropRegion,
  edge: EdgeHandle,
  dx: number,
  dy: number,
  sourceAspect: number,
): { crop: FrameCropRegion; customW: number; customH: number } {
  let { x, y, width, height } = start;

  if (edge === 'e') {
    width = round4(Math.max(MIN_CROP_SIZE, Math.min(1 - start.x, start.width + dx)));
  } else if (edge === 's') {
    height = round4(Math.max(MIN_CROP_SIZE, Math.min(1 - start.y, start.height + dy)));
  } else if (edge === 'w') {
    const maxX = start.x + start.width - MIN_CROP_SIZE;
    x = round4(Math.max(0, Math.min(maxX, start.x + dx)));
    width = round4(start.x + start.width - x);
  } else if (edge === 'n') {
    const maxY = start.y + start.height - MIN_CROP_SIZE;
    y = round4(Math.max(0, Math.min(maxY, start.y + dy)));
    height = round4(start.y + start.height - y);
  }

  const crop: FrameCropRegion = { x, y, width, height };
  const { customW, customH } = ratioFromCrop(crop, sourceAspect);
  return { crop, customW, customH };
}

export function applyCropPointerDrag(
  current: FrameSizeSettings,
  start: FrameCropRegion,
  mode: DragMode,
  dx: number,
  dy: number,
  sourceAspect: number,
): FrameSizeSettings {
  if (mode === 'move') {
    const x = round4(Math.min(1 - start.width, Math.max(0, start.x + dx)));
    const y = round4(Math.min(1 - start.height, Math.max(0, start.y + dy)));
    return { ...current, crop: { ...start, x, y } };
  }
  if (mode === 'nw' || mode === 'ne' || mode === 'sw' || mode === 'se') {
    return { ...current, crop: resizeCornerCrop(start, mode, dx, dy) };
  }
  const { crop, customW, customH } = resizeEdgeCrop(start, mode, dx, dy, sourceAspect);
  return { ...current, aspect: 'custom', customW, customH, crop };
}

export function nudgeCropByKey(
  crop: FrameCropRegion,
  key: string,
  shiftKey: boolean,
): FrameCropRegion | null {
  const step = shiftKey ? 0.1 : 0.02;
  let dx = 0;
  let dy = 0;
  if (key === 'ArrowLeft') dx = -step;
  else if (key === 'ArrowRight') dx = step;
  else if (key === 'ArrowUp') dy = -step;
  else if (key === 'ArrowDown') dy = step;
  else return null;

  const x = round4(Math.min(1 - crop.width, Math.max(0, crop.x + dx)));
  const y = round4(Math.min(1 - crop.height, Math.max(0, crop.y + dy)));
  return { ...crop, x, y };
}
