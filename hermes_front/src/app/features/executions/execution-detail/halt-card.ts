import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, DestroyRef, inject, input, output, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { SpinnerComponent } from '../../../shared/spinner.component';
import { CATEGORIZATION_STEPS, CategorizationStep, StepChoice, defaultChoice } from './fused-gate';
import { CONTINUE_ERROR_KEY, FusedRunApi, continueError } from './fused-run-api';

/**
 * A fused run stopped after its enrichment: why, the categorization steps to play, the two ways out, then the
 * coherence checks with where their anomalies come from (projected by the page). The run always stops here: on its
 * coherence KO (`ko`: rerunning with other sources is the usual way out, continuing anyway is asked twice and
 * recorded) or, with no KO, for the choice of the steps alone (`choice`: starting the categorization is one click).
 * Pass 1 is always played; the other steps start unchecked.
 */
@Component({
  selector: 'hermes-halt-card',
  imports: [TranslatePipe, ...FORMAT_PIPES, IconComponent, SpinnerComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<section class="card halt" aria-labelledby="halt-title">
    @let choosing = reason() === 'choice';
    <div class="row">
      <hermes-icon [name]="choosing ? 'info' : 'alert-triangle'" [size]="20" [class.text-warn]="!choosing" />
      <h2 id="halt-title">{{ (choosing ? 'EXECUTIONS.FUSED.GATE_TITLE' : 'EXECUTIONS.FUSED.HALT_TITLE') | translate }}</h2>
    </div>
    <p>
      @if (choosing) {
        {{ 'EXECUTIONS.FUSED.GATE_TEXT' | translate: { rows: (rows() | hNumber) } }}
      } @else if (ko() > 0) {
        {{ 'EXECUTIONS.FUSED.HALT_TEXT' | translate: { ko: (ko() | hNumber), rows: (rows() | hNumber) } }}
        {{ 'EXECUTIONS.FUSED.HALT_CHOICE' | translate }}
      } @else {
        <!-- No entry judged KO: a check "to review" blocks because a categorization rule reads its column. -->
        {{ 'EXECUTIONS.FUSED.HALT_TEXT_ESCALATED' | translate: { rows: (rows() | hNumber) } }}
        {{ 'EXECUTIONS.FUSED.HALT_CHOICE' | translate }}
      }
    </p>
    <fieldset class="steps" [disabled]="busy()">
      <legend>{{ 'EXECUTIONS.FUSED.STEPS_LEGEND' | translate }}</legend>
      <p class="small muted">{{ 'EXECUTIONS.FUSED.STEPS_HELP' | translate }}</p>
      @for (step of steps; track step) {
        @let possible = allowed(step);
        <label class="step" [class.off]="!possible">
          <input
            type="checkbox"
            [attr.data-step]="step"
            [checked]="choice()[step]"
            [disabled]="step === 'rules_pass1' || !possible"
            (change)="toggle(step, $event)"
          />
          <span class="name">{{ 'EXECUTIONS.FUSED.STEP_CHOICE.' + step.toUpperCase() | translate }}</span>
          <span class="hint small muted">
            {{ (possible ? 'EXECUTIONS.FUSED.STEP_HINT.' : 'EXECUTIONS.FUSED.STEP_UNAVAILABLE.') + step.toUpperCase() | translate }}
          </span>
        </label>
      }
    </fieldset>
    @if (error(); as message) {
      <p class="panel-error small" role="alert">{{ message === fallback ? (message | translate) : message }}</p>
    }
    @if (confirming()) {
      <div class="panel-warn confirm" role="group" [attr.aria-label]="'EXECUTIONS.FUSED.CONTINUE' | translate">
        <p>
          {{ (ko() > 0 ? 'EXECUTIONS.FUSED.CONFIRM_TEXT' : 'EXECUTIONS.FUSED.CONFIRM_TEXT_ESCALATED') | translate: { ko: (ko() | hNumber) } }}
        </p>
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
      @if (choosing) {
        <!-- Nothing to accept: the choice of the steps is the only decision, one click starts the categorization. -->
        <button type="button" class="btn btn-primary btn-sm" data-action="start" [disabled]="busy()" (click)="confirm()">
          @if (busy()) {
            <app-spinner [size]="14" />{{ 'EXECUTIONS.FUSED.CONTINUING' | translate }}
          } @else {
            {{ 'EXECUTIONS.FUSED.START' | translate }}
          }
        </button>
      }
      <button type="button" class="btn btn-sm" [class.btn-primary]="!choosing" data-action="rerun" [disabled]="busy()" (click)="rerun.emit()">
        <hermes-icon name="refresh" [size]="14" />{{ 'EXECUTIONS.FUSED.RERUN' | translate }}
      </button>
      @if (!choosing && !confirming()) {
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
    .steps {
      display: grid;
      gap: var(--space-2);
      margin: 0;
      padding: var(--space-3);
      border: 1px solid var(--border);
      border-radius: var(--radius);
    }
    .steps legend {
      padding: 0 var(--space-2);
      font-weight: 600;
    }
    .step {
      display: grid;
      grid-template-columns: auto minmax(10rem, 14rem) 1fr;
      align-items: baseline;
      gap: var(--space-2);
    }
    .step.off .name {
      color: var(--muted);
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
  /** Why the run stopped: its coherence KO, or the choice of the steps alone. */
  readonly reason = input<'ko' | 'choice'>('ko');
  /** Steps that may be chosen for this run; null when the back does not say: every step may. */
  readonly available = input<StepChoice | null>(null);

  /** The user wants to rerun with other sources: the page opens its rerun dialog. */
  readonly rerun = output<void>();
  /** The run was resumed: the page follows it again. */
  readonly continued = output<void>();

  protected readonly fallback = CONTINUE_ERROR_KEY;
  protected readonly confirming = signal(false);
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly steps = CATEGORIZATION_STEPS;
  /** Steps to play: pass 1 alone until the user checks more. */
  protected readonly choice = signal<StepChoice>(defaultChoice());

  protected allowed(step: CategorizationStep): boolean {
    return this.available()?.[step] !== false;
  }

  protected toggle(step: CategorizationStep, event: Event): void {
    if (step === 'rules_pass1' || !this.allowed(step)) return;
    const checked = (event.target as HTMLInputElement).checked;
    this.choice.update((current) => ({ ...current, [step]: checked }));
  }

  protected ask(): void {
    this.error.set(null);
    this.confirming.set(true);
  }

  protected confirm(): void {
    if (this.busy()) return;
    this.busy.set(true);
    this.error.set(null);
    this.api
      .continue(this.runId(), this.choice())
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
