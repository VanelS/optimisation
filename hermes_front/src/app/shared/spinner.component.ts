import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';

/** Inline spinner, or a centered block with `overlay`. */
@Component({
  selector: 'app-spinner',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[class.overlay]': 'overlay()', role: 'status' },
  template: `<span class="ring" [style.width.px]="size()" [style.height.px]="size()"></span>
    @if (label()) {
      <span class="label">{{ label() | translate }}</span>
    } @else {
      <span class="sr-only">{{ 'COMMON.LOADING' | translate }}</span>
    }`,
  styles: `
    :host {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      color: var(--muted);
      font-size: var(--text-sm);
    }
    :host(.overlay) {
      display: flex;
      justify-content: center;
      padding: 48px 0;
      width: 100%;
    }
    .ring {
      border-radius: 50%;
      border: 2px solid var(--violet-100);
      border-top-color: var(--violet-700);
      animation: spin 0.8s linear infinite;
    }
  `,
})
export class SpinnerComponent {
  readonly size = input(18);
  readonly overlay = input(false);
  readonly label = input<string>('');
}
