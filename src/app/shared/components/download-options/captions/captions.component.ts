import { ChangeDetectionStrategy, Component, computed, input, model } from '@angular/core';
import type { CaptionSettings, CaptionTrack } from '@core/models';
import { Option, SelectComponent } from '@shared/ui/select';

type BoolChoice = 'off' | 'on';

const BOOL_OPTIONS: Option<BoolChoice>[] = [
  { value: 'off', label: 'off' },
  { value: 'on', label: 'on' },
];

function trackKey(t: CaptionTrack): string {
  return `${t.lang}:${t.auto ? 'auto' : 'manual'}`;
}

@Component({
  selector: 'd4m-captions',
  imports: [SelectComponent],
  templateUrl: './captions.component.html',
  styleUrl: './captions.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class CaptionsComponent {
  readonly value = model.required<CaptionSettings>();
  readonly tracks = input<CaptionTrack[]>([]);
  readonly disabled = input(false);
  readonly lockSeparate = input(false);

  protected readonly boolOptions = BOOL_OPTIONS;
  protected readonly captionEnabled = computed(() => this.value().enabled);

  protected readonly captionOptions = computed<Option<string>[]>(() => {
    const list = this.tracks();
    if (list.length === 0) {
      return [
        { value: 'off', label: 'off' },
        { value: 'on', label: 'on' },
      ];
    }
    return [
      { value: 'off', label: 'off' },
      ...list.map((t) => ({
        value: trackKey(t),
        label: t.auto ? `${t.label} (auto)` : t.label,
      })),
    ];
  });

  protected readonly captionChoice = computed<string>(() => {
    const v = this.value();
    if (!v.enabled) return 'off';
    const list = this.tracks();
    if (list.length === 0) return 'on';
    const matched = list.find((t) => t.lang === v.lang && Boolean(t.auto) === Boolean(v.auto));
    return trackKey(matched ?? list[0]);
  });

  protected readonly separateChoice = computed<BoolChoice>(() =>
    (this.value().enabled && this.value().separateFile) || this.lockSeparate() ? 'on' : 'off',
  );

  protected onCaptionChange(choice: string): void {
    if (choice === 'off') {
      this.value.set({ enabled: false, separateFile: false });
      return;
    }
    const track = this.tracks().find((t) => trackKey(t) === choice);
    this.value.set({
      enabled: true,
      separateFile: this.value().separateFile,
      ...(track ? { lang: track.lang, auto: track.auto } : {}),
    });
  }

  protected onSeparateChange(choice: BoolChoice): void {
    if (!this.captionEnabled() || this.lockSeparate()) return;
    this.value.set({ ...this.value(), separateFile: choice === 'on' });
  }
}
