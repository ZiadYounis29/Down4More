import { computed, inject, Injectable, linkedSignal } from '@angular/core';
import {
  DownloadOptionsCatalog,
  DownloadRequest,
  DownloadSettings,
  FetchResult,
  MediaItem,
} from '@core/models';
import { FetchInfoService } from '@core/services/fetch-info.service';
import { SettingsService } from '@core/services/settings.service';
import {
  defaultDownloadSettings,
  estimateSizeBytes,
  formatSize,
  sameSettings,
  settingsTag,
} from '@core/utils';

@Injectable({ providedIn: 'root' })
export class PlaylistStateService {
  private readonly fetchInfo = inject(FetchInfoService);
  private readonly prefs = inject(SettingsService);

  /** The guards guarantee a result before any page exists. */
  private readonly result = computed(() => {
    const r = this.fetchInfo.lastResult();
    if (!r) throw new Error('PlaylistStateService used without a fetch result');
    return r;
  });

  readonly items = computed(() => this.result().items);
  readonly catalog = computed(() => this.result().catalog);
  readonly failedCount = computed(() => this.result().failed.length);

  /** ids the user wants in the batch. All selected when a result arrives. */
  readonly chosenIds = linkedSignal<FetchResult, string[]>({
    source: this.result,
    computation: (r) => r.items.map((i) => i.id),
  });

  readonly chosenItems = computed(() => {
    const ids = new Set(this.chosenIds());
    return this.items().filter((i) => ids.has(i.id));
  });

  /** rows ticked on the Options page. Empty means Global (all chosen items). */
  readonly selectedIds = linkedSignal<string[], string[]>({
    source: this.chosenIds,
    computation: () => [],
  });

  readonly isGlobal = computed(() => this.selectedIds().length === 0);

  /** the rows Apply acts on */
  readonly targetItems = computed(() => {
    if (this.isGlobal()) return this.chosenItems();
    const ids = new Set(this.selectedIds());
    return this.chosenItems().filter((i) => ids.has(i.id));
  });

  catalogFor(item: MediaItem): DownloadOptionsCatalog {
    return item.catalog ?? this.catalog();
  }

  readonly effectiveCatalog = computed(() => {
    const rows = this.targetItems();
    return rows.length === 1 ? this.catalogFor(rows[0]) : this.catalog();
  });

  private defaultsFor(item: MediaItem): DownloadSettings {
    const g = this.globalSettings();
    const resolved = defaultDownloadSettings(this.catalogFor(item), {
      mode: g.mode,
      quality: g.quality ?? undefined,
      videoFormat: g.mode === 'audio-only' ? undefined : g.format,
      audioFormat: g.mode === 'audio-only' ? g.format : undefined,
      bitrate: g.bitrate ?? undefined,
    });
    return { ...resolved, captions: g.captions };
  }

  /** what the options panel currently shows (two-way bound to d4m-download-options) */
  readonly draft = linkedSignal<FetchResult, DownloadSettings>({
    source: this.result,
    computation: (r) => this.prefs.defaultSettingsFor(r.catalog),
  });

  /** the active global settings applied to all non-custom items */
  readonly globalSettings = linkedSignal<FetchResult, DownloadSettings>({
    source: this.result,
    computation: (r) => this.prefs.defaultSettingsFor(r.catalog),
  });

  /** the draft as it was the last time Apply was pressed */
  private readonly appliedDraft = linkedSignal<FetchResult, DownloadSettings>({
    source: this.result,
    computation: (r) => this.prefs.defaultSettingsFor(r.catalog),
  });

  /** settings stamped on a row by Apply. A missing id means the row follows global */
  readonly applied = linkedSignal<FetchResult, Record<string, DownloadSettings>>({
    source: this.result,
    computation: () => ({}),
  });

  /** true when the panel differs from what was last applied */
  readonly dirty = computed(() => !sameSettings(this.draft(), this.appliedDraft()));

  /** true when at least one chosen item has per-video custom settings */
  readonly hasCustomSettings = computed(() =>
    this.chosenItems().some((i) => Boolean(this.applied()[i.id])),
  );

  /** true when at least one selected item has per-video custom settings */
  readonly canReturnToGlobal = computed(() =>
    this.selectedIds().some((id) => Boolean(this.applied()[id])),
  );

  isCustom(id: string): boolean {
    return Boolean(this.applied()[id]);
  }

  /** text for the row tag showing the active quality & format, e.g. "1080p · mp4" */
  tagFor(id: string): string {
    return settingsTag(this.settingsFor(id));
  }

  settingsFor(id: string): DownloadSettings {
    const item = this.items().find((i) => i.id === id)!;
    return this.applied()[id] ?? this.defaultsFor(item);
  }

  sizeFor(id: string): number | null {
    const item = this.chosenItems().find((i) => i.id === id);
    if (!item) return null;
    const applied = this.applied()[id] ?? this.defaultsFor(item);
    return estimateSizeBytes(item.sizeBytes ?? null, applied, this.defaultsFor(item), item);
  }

  /** Apply: global mode updates globalSettings without touching custom rows; selection mode stamps selected rows. */
  apply(): void {
    const s = this.draft();
    if (this.isGlobal()) {
      this.globalSettings.set(s);
      this.appliedDraft.set(s);
      return;
    }
    const stamp = Object.fromEntries(this.targetItems().map((i) => [i.id, s]));
    this.applied.update((a) => ({ ...a, ...stamp }));
    this.appliedDraft.set(s);
  }

  /** Return selected (or all, in Global mode) custom videos back to global settings. */
  returnToGlobal(): void {
    if (this.isGlobal()) {
      this.applied.set({});
      return;
    }
    const sel = new Set(this.selectedIds());
    this.applied.update((cur) => {
      const next = { ...cur };
      for (const id of sel) delete next[id];
      return next;
    });
  }

  /** what Download sends: one request per chosen video, each with its own settings */
  requests(): DownloadRequest[] {
    return this.chosenItems().map((item) => ({ item, settings: this.settingsFor(item.id) }));
  }

  /** text for the right side of the list header, built from the target rows */
  readonly summary = computed(() => {
    const rows = this.targetItems();
    const known = rows.map((r) => this.sizeFor(r.id)).filter((b): b is number => b != null);
    const size = known.length ? ` · ${formatSize(known.reduce((a, b) => a + b, 0))}` : '';
    const n = rows.length;
    return this.isGlobal()
      ? `Global · ${n} ${n === 1 ? 'video' : 'videos'}${size}`
      : `${n} of ${this.chosenItems().length} selected${size}`;
  });
}
