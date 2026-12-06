import { TrimSegment } from '@core/models';

/**
 * Build sorted, non-overlapping playback ranges for TrimVideoComponent.
 *
 * - Specific segment selected: plays just that segment.
 * - "All segments": sorts and merges overlapping/touching segments so
 *   overlapping boundaries are skipped seamlessly.
 */
export function mergePlayRanges(
  segments: readonly TrimSegment[],
  activeIndex: number,
  maxSec: number,
): TrimSegment[] {
  if (maxSec <= 0) return [];
  if (activeIndex >= 0 && segments[activeIndex]) {
    const seg = segments[activeIndex];
    return [{ startSec: seg.startSec, endSec: seg.endSec }];
  }

  const valid = segments
    .filter((s) => s.startSec < s.endSec)
    .map((s) => ({ startSec: s.startSec, endSec: s.endSec }))
    .sort((a, b) => a.startSec - b.startSec || a.endSec - b.endSec);

  if (valid.length === 0) {
    return [{ startSec: 0, endSec: maxSec }];
  }

  const merged: TrimSegment[] = [valid[0]];
  for (const seg of valid.slice(1)) {
    const last = merged[merged.length - 1];
    if (seg.startSec <= last.endSec) {
      last.endSec = Math.max(last.endSec, seg.endSec);
    } else {
      merged.push(seg);
    }
  }
  return merged;
}

/**
 * Return the timestamp to jump to during playback, or null if `currentSec` is
 * still inside an active range. Loops back to `ranges[0].startSec` at the end.
 */
export function nextSeekTarget(
  currentSec: number,
  ranges: readonly TrimSegment[],
): number | null {
  if (ranges.length === 0) return null;

  for (const r of ranges) {
    if (currentSec >= r.startSec && currentSec < r.endSec) {
      return null;
    }
  }

  const next = ranges.find((r) => r.startSec > currentSec);
  return next ? next.startSec : ranges[0].startSec;
}

/**
 * Choose which segment index `Pin start` / `Pin end` should modify.
 *
 * When on "All segments", prefers the segment containing `currentSec`; if
 * multiple segments overlap at `currentSec`, picks `lastTouched` if it is one
 * of the overlapping segments.
 */
export function resolvePinTargetIndex(
  segments: readonly TrimSegment[],
  activeIndex: number,
  currentSec: number,
  lastTouched: number | null,
): number {
  if (activeIndex >= 0) return activeIndex;
  if (segments.length === 0) return 0;

  const matching: number[] = [];
  for (let i = 0; i < segments.length; i++) {
    const s = segments[i];
    if (currentSec >= s.startSec && currentSec <= s.endSec) {
      matching.push(i);
    }
  }

  if (matching.length > 0) {
    if (lastTouched !== null && matching.includes(lastTouched)) {
      return lastTouched;
    }
    return matching[0];
  }

  if (lastTouched !== null && lastTouched >= 0 && lastTouched < segments.length) {
    return lastTouched;
  }
  return 0;
}
