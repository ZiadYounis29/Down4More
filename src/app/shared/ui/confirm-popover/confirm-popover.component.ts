import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  HostListener,
  inject,
  input,
  model,
  output,
} from '@angular/core';

@Component({
  selector: 'd4m-confirm-popover',
  templateUrl: './confirm-popover.component.html',
  styleUrl: './confirm-popover.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ConfirmPopoverComponent {
  private readonly host = inject(ElementRef<HTMLElement>);

  readonly open = model(false);
  readonly message = input.required<string>();
  readonly confirmLabel = input('Yes');
  readonly cancelLabel = input('Cancel');
  readonly placement = input<'top' | 'bottom'>('top');

  readonly confirmed = output<void>();

  @HostListener('document:keydown.escape')
  onEscape(): void {
    if (this.open()) this.open.set(false);
  }

  @HostListener('document:click', ['$event'])
  onDocumentClick(event: MouseEvent): void {
    if (!this.open()) return;
    if (!this.host.nativeElement.contains(event.target as Node)) {
      this.open.set(false);
    }
  }

  protected onCancel(): void {
    this.open.set(false);
  }

  protected onConfirm(): void {
    this.open.set(false);
    this.confirmed.emit();
  }
}
