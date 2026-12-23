import { HttpErrorResponse } from '@angular/common/http';
import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, input, output, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { SpinnerComponent } from '../../../shared/spinner.component';
import { CATEGORIZATION_STEPS, CategorizationStep, StepChoice, defaultChoice } from './fused-gate';
import { CONTINUE_ERROR_KEY, FusedRunApi, continueError } from './fused-run-api';

/**
 * The decision a fused run waits for after its enrichment. The run always stops there: on its coherence KO (`ko`)
 * or, with no KO, for the choice of the categorization steps alone (`choice`).
 *
 * On KO, two ways out, one at a time: fix the sources and rerun (the usual one, shown first), or continue anyway.
 * Continuing is asked twice and recorded: choosing it shows what it means and the steps to play, a second click
 * confirms. The steps are only asked of the one who continues. With no KO the steps are the whole decision: they
 * are laid out as tiles and one click starts the categorization. Pass 1 is always played; the other steps start off.
 */
@Component({
  selector: 'hermes-halt-card',
  imports: [NgTemplateOutlet, TranslatePipe, ...FORMAT_PIPES, IconComponent, SpinnerComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<section class="decide" [class.choice]="reason() === 'choice'" aria-labelledby="halt-title">
    @let choosing = reason() === 'choice';
    <h2 id="halt-title">{{ (choosing ? 'EXECUTIONS.FUSED.STEPS_TITLE' : 'EXECUTIONS.FUSED.DECISION') | translate }}</h2>

    <!-- The steps to play, in the order they are played: a list beside the KO, tiles when they are the whole decision. -->
    <ng-template #stepList>
      <fieldset class="steps" [disabled]="busy()">
        <legend [class.sr-only]="choosing">{{ 'EXECUTIONS.FUSED.STEPS_LEGEND' | translate }}</legend>
        <p class="small muted help">{{ 'EXECUTIONS.FUSED.STEPS_HELP' | translate }}</p>
        <div class="step-set">
          @for (step of steps; track step; let i = $index) {
            @let possible = allowed(step);
            <label class="step" [class.on]="choice()[step]" [class.off]="!possible">
              <span class="rank" aria-hidden="true">{{ i + 1 }}</span>
              <span class="about">
                <span class="name">{{ 'EXECUTIONS.FUSED.STEP_CHOICE.' + step.toUpperCase() | translate }}</span>
                <span class="hint small">
                  {{ (possible ? hintKey() : 'EXECUTIONS.FUSED.STEP_UNAVAILABLE.') + step.toUpperCase() | translate }}
                </span>
              </span>
              <input
                type="checkbox"
                role="switch"
                class="switch"
                [attr.data-step]="step"
                [checked]="choice()[step]"
                [disabled]="step === 'rules_pass1' || !possible"
                (change)="toggle(step, $event)"
              />
            </label>
          }
        </div>
      </fieldset>
    </ng-template>
    <ng-template #order>
      <p class="order">
        <span class="order-label">{{ (choosing ? 'EXECUTIONS.FUSED.ORDER_SAVED' : 'EXECUTIONS.FUSED.ORDER') | translate }}</span>
        <span class="order-steps">
          @for (step of played(); track step; let last = $last) {
            <span class="played">{{ 'EXECUTIONS.FUSED.STEP_CHOICE.' + step.toUpperCase() | translate }}</span>
            @if (!last) {
              <span class="then">{{ 'EXECUTIONS.FUSED.ORDER_THEN' | translate }}</span>
            }
          }
        </span>
      </p>
    </ng-template>
    <ng-template #failure>
      @if (error(); as message) {
        <p class="panel-error small" role="alert">{{ message === fallback ? (message | translate) : message }}</p>
      }
    </ng-template>

    @if (choosing) {
      <!-- Nothing to accept: the choice of the steps is the only decision, one click starts the categorization. -->
      <ng-container [ngTemplateOutlet]="stepList" />
      <ng-container [ngTemplateOutlet]="failure" />
      <div class="launch">
        <ng-container [ngTemplateOutlet]="order" />
        <div class="row launch-actions">
          <button type="button" class="btn" data-action="rerun" [disabled]="busy()" (click)="rerun.emit()">
            <hermes-icon name="refresh" [size]="14" />{{ 'EXECUTIONS.FUSED.RERUN' | translate }}
          </button>
          <button type="button" class="btn btn-primary" data-action="start" [disabled]="busy()" (click)="confirm()">
            @if (busy()) {
              <app-spinner [size]="14" />{{ 'EXECUTIONS.FUSED.CONTINUING' | translate }}
            } @else {
              {{ 'EXECUTIONS.FUSED.START' | translate }}
            }
          </button>
        </div>
      </div>
    } @else {
      <div class="option" [class.selected]="!confirming()">
        <button type="button" class="pick" data-action="fix" [attr.aria-pressed]="!confirming()" [disabled]="busy()" (click)="confirming.set(false)">
          <span class="radio" aria-hidden="true"></span>
          <span class="pick-text">
            <span class="pick-title">{{ 'EXECUTIONS.FUSED.FIX' | translate }}</span>
            <span class="pick-sub">{{ 'EXECUTIONS.FUSED.FIX_TEXT' | translate }}</span>
          </span>
        </button>
        @if (!confirming()) {
          <div class="option-body">
            <button type="button" class="btn btn-primary wide" data-action="rerun" [disabled]="busy()" (click)="rerun.emit()">
              <hermes-icon name="refresh" [size]="14" />{{ 'EXECUTIONS.FUSED.RERUN' | translate }}
            </button>
          </div>
        }
      </div>
      <div class="option" [class.selected]="confirming()">
        <button type="button" class="pick" data-action="continue" [attr.aria-pressed]="confirming()" [disabled]="busy()" (click)="ask()">
          <span class="radio" aria-hidden="true"></span>
          <span class="pick-text">
            <span class="pick-title">
              {{ (ko() > 0 ? 'EXECUTIONS.FUSED.CONTINUE_WITH' : 'EXECUTIONS.FUSED.CONTINUE') | translate: { ko: (ko() | hNumber) } }}
            </span>
            <!-- What continuing means, said before it is chosen: with the KO, or despite the check that blocks. -->
            <span class="pick-sub">
              {{ (ko() > 0 ? 'EXECUTIONS.FUSED.CONFIRM_TEXT' : 'EXECUTIONS.FUSED.CONFIRM_TEXT_ESCALATED') | translate: { ko: (ko() | hNumber) } }}
            </span>
          </span>
        </button>
        @if (confirming()) {
          <div class="option-body">
            <ng-container [ngTemplateOutlet]="stepList" />
            <ng-container [ngTemplateOutlet]="order" />
            <ng-container [ngTemplateOutlet]="failure" />
            <button type="button" class="btn wide" data-action="confirm" [disabled]="busy()" (click)="confirm()">
              @if (busy()) {
                <app-spinner [size]="14" />{{ 'EXECUTIONS.FUSED.CONTINUING' | translate }}
              } @else {
                {{ 'EXECUTIONS.FUSED.CONFIRM' | translate }}
              }
            </button>
          </div>
        }
      </div>
      <p class="small muted traced">{{ 'EXECUTIONS.FUSED.TRACED' | translate }}</p>
    }
  </section>`,
  styles: `
    :host {
      display: block;
    }
    .decide {
      display: flex;
      flex-direction: column;
      gap: var(--space-3);
    }
    h2,
    p {
      margin: 0;
    }

    /* The two ways out: opaque where the user decides, the chosen one outlined in the selection violet. */
    .option {
      display: flex;
      flex-direction: column;
      border: 1.5px solid var(--border-mid);
      border-radius: var(--radius-lg);
      background: var(--surface);
      box-shadow: var(--shadow);
      transition: border-color var(--d-fast) var(--ease-out);
    }
    .option.selected {
      border-color: var(--violet-600);
      box-shadow:
        0 0 0 1px var(--violet-600),
        var(--shadow);
    }
    .pick {
      display: flex;
      align-items: flex-start;
      gap: var(--space-3);
      width: 100%;
      padding: var(--space-4) var(--space-5);
      border: 0;
      border-radius: var(--radius-lg);
      background: none;
      color: inherit;
      font: inherit;
      text-align: left;
      cursor: pointer;
    }
    .pick:disabled {
      cursor: not-allowed;
    }
    .radio {
      flex: none;
      display: grid;
      place-items: center;
      width: 18px;
      height: 18px;
      margin-top: 2px;
      border: 2px solid var(--violet-800);
      border-radius: 50%;
    }
    .option.selected .radio::after {
      content: '';
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: var(--violet-800);
    }
    .pick-text {
      display: flex;
      flex-direction: column;
      gap: var(--space-1);
    }
    .pick-title {
      color: var(--ink);
      font: 600 15px / 1.4 var(--font-brand);
      letter-spacing: -0.01em;
    }
    .pick-sub {
      color: var(--body);
      font-size: var(--text-sm);
      text-wrap: pretty;
    }
    .option-body {
      display: flex;
      flex-direction: column;
      gap: var(--space-3);
      padding: 0 var(--space-5) var(--space-5);
    }
    .btn.wide {
      width: 100%;
      height: 40px;
      justify-content: center;
    }

    /* The steps. A checkbox drawn as a switch: on or off is read at a glance down the list. */
    .steps {
      display: flex;
      flex-direction: column;
      gap: var(--space-2);
      min-width: 0;
      margin: 0;
      padding: var(--space-3) 0 0;
      border: 0;
      border-top: 1px solid var(--border);
    }
    .steps legend {
      float: left;
      width: 100%;
      padding: 0;
      color: var(--ink);
      font-weight: 600;
    }
    .help {
      clear: both;
      text-wrap: pretty;
    }
    .step-set {
      display: flex;
      flex-direction: column;
    }
    .step {
      display: flex;
      align-items: center;
      gap: var(--space-3);
      padding: 6px 0;
      cursor: pointer;
    }
    .step.off,
    .step:has(.switch:disabled) {
      cursor: default;
    }
    .rank {
      flex: none;
      display: grid;
      place-items: center;
      width: 24px;
      height: 24px;
      border-radius: 50%;
      background: var(--violet-50);
      color: var(--violet-800);
      font-size: var(--text-xs);
      font-weight: 700;
      font-variant-numeric: tabular-nums;
    }
    .step.on .rank {
      background: var(--violet-800);
      color: #fff;
    }
    .about {
      flex: 1;
      min-width: 0;
      display: flex;
      flex-direction: column;
    }
    .name {
      color: var(--ink);
      font-weight: 600;
    }
    .hint {
      color: var(--body);
      text-wrap: pretty;
    }
    .switch {
      appearance: none;
      flex: none;
      position: relative;
      width: 38px;
      height: 22px;
      margin: 0;
      border-radius: var(--radius-full);
      background: var(--neutral-bg);
      box-shadow: inset 0 0 0 1.5px var(--muted);
      cursor: pointer;
      transition: background var(--d-fast) var(--ease-out);
    }
    .switch::after {
      content: '';
      position: absolute;
      top: 4px;
      left: 4px;
      width: 14px;
      height: 14px;
      border-radius: 50%;
      background: var(--muted);
      transition: transform var(--d-fast) var(--ease-out);
    }
    .switch:checked {
      background: var(--violet-800);
      box-shadow: none;
    }
    .switch:checked::after {
      background: #fff;
      transform: translateX(16px);
    }
    .switch:disabled {
      cursor: not-allowed;
    }
    /* A step the run cannot play is faded; pass 1, locked on, keeps its full colour. */
    .switch:disabled:not(:checked) {
      opacity: 0.45;
    }
    .switch:focus-visible {
      outline: 2px solid var(--violet-600);
      outline-offset: 2px;
    }
    .order {
      display: flex;
      flex-direction: column;
      gap: 2px;
      padding: var(--space-3) var(--space-4);
      border-radius: var(--radius);
      background: var(--violet-50);
      color: var(--violet-900);
      font-size: var(--text-sm);
    }
    .order-label {
      color: var(--body);
      font-size: var(--text-xs);
    }
    .order-steps {
      font-weight: 600;
    }
    .then {
      font-weight: 400;
    }

    /* No KO: the steps are the whole decision, laid out as tiles in the order they are played. */
    .choice .steps {
      padding: 0;
      border: 0;
      gap: var(--space-4);
    }
    .choice .help {
      max-width: 80ch;
    }
    .choice .step-set {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
      gap: var(--space-3);
    }
    .choice .step {
      display: grid;
      grid-template-columns: 1fr auto;
      grid-template-areas:
        'rank switch'
        'about about';
      align-content: start;
      gap: var(--space-3);
      min-height: 148px;
      padding: var(--space-4);
      border: 1.5px solid var(--border-mid);
      border-radius: var(--radius-lg);
      background: var(--surface);
      box-shadow: var(--shadow);
      transition:
        border-color var(--d-fast) var(--ease-out),
        background var(--d-fast) var(--ease-out);
    }
    .choice .step.on {
      border-color: var(--violet-600);
      background: var(--violet-50);
    }
    .choice .step.off {
      border-style: dashed;
      background: var(--surface-alt);
      box-shadow: none;
    }
    .choice .rank {
      grid-area: rank;
      width: 28px;
      height: 28px;
      font-size: var(--text-sm);
    }
    .choice .switch {
      grid-area: switch;
    }
    .choice .about {
      grid-area: about;
      gap: var(--space-1);
    }
    .choice .name {
      font: 600 15px / 1.3 var(--font-brand);
      letter-spacing: -0.01em;
    }
    .launch {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-3) var(--space-5);
      padding: var(--space-4) var(--space-5);
      border: 1px solid var(--border);
      border-radius: var(--radius-lg);
      background: var(--surface);
      box-shadow: var(--shadow);
    }
    .launch .order {
      flex: 1 1 320px;
      padding: 0;
      background: none;
      color: var(--ink);
      font-size: var(--text-base);
    }
    .launch-actions {
      flex-wrap: wrap;
    }
    .launch .btn {
      height: 40px;
    }
    @media (prefers-reduced-motion: reduce) {
      .option,
      .switch,
      .switch::after,
      .choice .step {
        transition: none;
      }
    }
  `,
})
export class HaltCard {
  private readonly api = inject(FusedRunApi);
  private readonly destroyRef = inject(DestroyRef);

  readonly runId = input.required<string>();
  /** Rows the coherence checks judged KO: what continuing accepts. */
  readonly ko = input(0);
  /** Why the run stopped: its coherence KO, or the choice of the steps alone. */
  readonly reason = input<'ko' | 'choice'>('ko');
  /** Steps that may be chosen for this run; null when the back does not say: every step may. */
  readonly available = input<StepChoice | null>(null);

  /** The user wants to rerun with other sources: the page opens its rerun dialog. */
  readonly rerun = output<void>();
  /** The run was resumed: the page follows it again. */
  readonly continued = output<void>();

  protected readonly fallback = CONTINUE_ERROR_KEY;
  /** On KO: the user chose to continue anyway (the steps and the confirmation show), not to fix and rerun. */
  protected readonly confirming = signal(false);
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly steps = CATEGORIZATION_STEPS;
  /** Steps to play: pass 1 alone until the user checks more. */
  protected readonly choice = signal<StepChoice>(defaultChoice());
  /** What a step does: in full on the tiles, where the steps are the whole decision; in a few words in the list beside the KO. */
  protected readonly hintKey = computed(() => (this.reason() === 'choice' ? 'EXECUTIONS.FUSED.STEP_HINT.' : 'EXECUTIONS.FUSED.STEP_BRIEF.'));
  /** The chosen steps in the order the run plays them, whatever the order they were chosen in. */
  protected readonly played = computed(() => CATEGORIZATION_STEPS.filter((step) => this.choice()[step]));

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
        // The refusal is shown where the user stands, their steps still chosen: they retry or change their mind.
        error: (e: HttpErrorResponse) => {
          this.busy.set(false);
          this.error.set(continueError(e));
        },
      });
  }
}
