import { CdkTrapFocus } from '@angular/cdk/a11y';
import { ChangeDetectionStrategy, Component, input, model, output } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';

let nextId = 0;

/** Confirmation modal: Escape or the overlay cancels; an optional checkbox is two-way bound. */
@Component({
  selector: 'hermes-confirm-dialog',
  imports: [CdkTrapFocus, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="overlay" (click)="cancelled.emit()"></div>
    <div
      class="modal"
      role="dialog"
      aria-modal="true"
      [attr.aria-labelledby]="id + '-title'"
      [attr.aria-describedby]="id + '-msg'"
      cdkTrapFocus
      [cdkTrapFocusAutoCapture]="true"
      (keydown.escape)="cancelled.emit()"
    >
      <div class="modal-head">
        <h2 [id]="id + '-title'">{{ title() | translate: params() }}</h2>
      </div>
      <div class="modal-body">
        <p class="msg" [id]="id + '-msg'">{{ message() | translate: params() }}</p>
        @if (optionLabel()) {
          <label class="option">
            <input type="checkbox" [checked]="option()" (change)="option.set($any($event.target).checked)" />
            {{ optionLabel() | translate: params() }}
          </label>
        }
      </div>
      <div class="modal-foot">
        <button type="button" class="btn" (click)="cancelled.emit()">{{ 'COMMON.CANCEL' | translate }}</button>
        <button
          type="button"
          class="btn"
          [class.btn-danger]="danger()"
          [class.btn-primary]="!danger()"
          [disabled]="busy()"
          (click)="confirmed.emit(option())"
          cdkFocusInitial
        >
          {{ confirmLabel() | translate }}
        </button>
      </div>
    </div>
  `,
  styles: `
    .modal {
      width: min(480px, calc(100vw - 32px));
    }
    .msg {
      margin: 0;
      color: var(--body);
    }
    .option {
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: var(--text-sm);
      color: var(--text);
    }
  `,
})
export class ConfirmDialogComponent {
  protected readonly id = `confirm-${nextId++}`;
  readonly title = input.required<string>();
  readonly message = input.required<string>();
  readonly params = input<Record<string, unknown>>({});
  readonly confirmLabel = input('COMMON.CONFIRM');
  readonly danger = input(false);
  readonly busy = input(false);
  readonly optionLabel = input<string | null>(null);
  readonly option = model(true);
  readonly confirmed = output<boolean>();
  readonly cancelled = output<void>();
}
