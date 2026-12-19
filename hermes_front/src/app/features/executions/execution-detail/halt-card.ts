import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, DestroyRef, inject, input, output, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { SpinnerComponent } from '../../../shared/spinner.component';
import { CONTINUE_ERROR_KEY, FusedRunApi, continueError } from './fused-run-api';

/**
 * A fused run stopped at its enrichment: why, the two ways out, then the coherence checks with where their
 * anomalies come from (projected by the page). Rerunning with other sources is the usual way out; continuing
 * anyway is asked twice and recorded.
 */
@Component({
  selector: 'hermes-halt-card',
  imports: [TranslatePipe, ...FORMAT_PIPES, IconComponent, SpinnerComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<section class="card halt" aria-labelledby="halt-title">
    <div class="row">
      <hermes-icon name="alert-triangle" [size]="20" class="text-warn" />
      <h2 id="halt-title">{{ 'EXECUTIONS.FUSED.HALT_TITLE' | translate }}</h2>
    </div>
    <p>
      {{ 'EXECUTIONS.FUSED.HALT_TEXT' | translate: { ko: (ko() | hNumber), rows: (rows() | hNumber) } }}
      {{ 'EXECUTIONS.FUSED.HALT_CHOICE' | translate }}
    </p>
    @if (error(); as message) {
      <p class="panel-error small" role="alert">{{ message === fallback ? (message | translate) : message }}</p>
    }
    @if (confirming()) {
      <div class="panel-warn confirm" role="group" [attr.aria-label]="'EXECUTIONS.FUSED.CONTINUE' | translate">
        <p>{{ 'EXECUTIONS.FUSED.CONFIRM_TEXT' | translate: { ko: (ko() | hNumber) } }}</p>
        <div class="row">
          <button type="button" class="btn btn-sm" data-action="confirm" [disabled]="busy()" (click)="confirm()">
            @if (busy()) {
              <app-spinner [size]="14" />{{ 'EXECUTIONS.FUSED.CONTINUING' | translate }}
            } @else {
              {{ 'EXECUTIONS.FUSED.CONFIRM' | translate }}
            }
          </button>
          <button type="button" class="btn btn-sm btn-ghost" data-action="cancel" [disabled]="busy()" (click)="confirming.set(false)">
            {{ 'COMMON.CANCEL' | translate }}
          </button>
        </div>
      </div>
    }
    <div class="row actions">
      <button type="button" class="btn btn-primary btn-sm" data-action="rerun" [disabled]="busy()" (click)="rerun.emit()">
        <hermes-icon name="refresh" [size]="14" />{{ 'EXECUTIONS.FUSED.RERUN' | translate }}
      </button>
      @if (!confirming()) {
        <button type="button" class="btn btn-sm" data-action="continue" (click)="ask()">
          {{ 'EXECUTIONS.FUSED.CONTINUE' | translate }}
        </button>
      }
    </div>
    <ng-content />
  </section>`,
  styles: `
    .halt {
      display: flex;
      flex-direction: column;
      gap: var(--space-3);
      border-color: var(--warn-brd);
    }
    h2,
    p {
      margin: 0;
    }
    .halt > p {
      max-width: 75ch;
      color: var(--body);
    }
    .confirm {
      display: flex;
      flex-direction: column;
      gap: var(--space-3);
    }
    .actions {
      flex-wrap: wrap;
    }
  `,
})
export class HaltCard {
  private readonly api = inject(FusedRunApi);
  private readonly destroyRef = inject(DestroyRef);

  readonly runId = input.required<string>();
  /** Rows the coherence checks judged KO, and rows the enrichment judged in all. */
  readonly ko = input(0);
  readonly rows = input<number | null>(null);

  /** The user wants to rerun with other sources: the page opens its rerun dialog. */
  readonly rerun = output<void>();
  /** The run was resumed: the page follows it again. */
  readonly continued = output<void>();

  protected readonly fallback = CONTINUE_ERROR_KEY;
  protected readonly confirming = signal(false);
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);

  protected ask(): void {
    this.error.set(null);
    this.confirming.set(true);
  }

  protected confirm(): void {
    if (this.busy()) return;
    this.busy.set(true);
    this.error.set(null);
    this.api
      .continue(this.runId())
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => this.continued.emit(),
        error: (e: HttpErrorResponse) => {
          this.busy.set(false);
          this.confirming.set(false);
          this.error.set(continueError(e));
        },
      });
  }
}
