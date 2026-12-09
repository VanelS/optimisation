import { ChangeDetectionStrategy, Component, computed, input, linkedSignal, output, signal } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { BulkCccForm, REASON_MAX, bulkCccChanges, validateBulkCcc } from './categorization-evaluation-logic';
import { CccChanges, CommentOption, TaxonomyMacro, WorkflowDecision } from './evaluation.model';
import { TaxonomyFields } from './taxonomy-fields';

export type BulkAction =
  | { kind: 'ccc'; changes: CccChanges }
  | { kind: 'decision'; decision: WorkflowDecision; reason: string | null };

const DECISIONS: WorkflowDecision[] = ['ccc', 'app', 'return'];

/** CC&C proposes categories in bulk; DATR decides. Shared by the selection bar and bulk-by-filter. */
@Component({
  selector: 'hermes-evaluation-bulk-form',
  imports: [TranslatePipe, TaxonomyFields],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (canCcc() && canDatr()) {
      <div class="segmented violet" role="group" [attr.aria-label]="'EVALUATIONS.BULK.MODE' | translate">
        <button type="button" [class.active]="mode() === 'ccc'" [attr.aria-pressed]="mode() === 'ccc'" (click)="mode.set('ccc')">
          {{ 'EVALUATIONS.BULK.MODE_CCC' | translate }}
        </button>
        <button type="button" [class.active]="mode() === 'decision'" [attr.aria-pressed]="mode() === 'decision'" (click)="mode.set('decision')">
          {{ 'EVALUATIONS.BULK.MODE_DATR' | translate }}
        </button>
      </div>
    }

    @if (mode() === 'ccc') {
      <p class="hint">{{ 'EVALUATIONS.BULK.CCC_HINT' | translate }}</p>
      <hermes-taxonomy-fields
        [idPrefix]="idPrefix() + '-tax'"
        [taxonomy]="taxonomy()"
        [(macro)]="form.macro"
        [(submacro)]="form.submacro"
        emptyLabel="EVALUATIONS.BULK.UNCHANGED"
        [macroError]="shownErrors().macro"
        [submacroError]="shownErrors().submacro"
        [disabled]="busy()"
      />
      <div class="grid">
        <div class="field">
          <label [for]="idPrefix() + '-comment'">{{ 'EVALUATIONS.FIELDS.COMMENT' | translate }}</label>
          <select class="input" [id]="idPrefix() + '-comment'" [disabled]="busy()" (change)="form.comment_code.set($any($event.target).value)">
            <option value="" [selected]="!form.comment_code()">{{ 'EVALUATIONS.BULK.UNCHANGED' | translate }}</option>
            @for (c of comments(); track c.code) {
              <option [value]="c.code" [selected]="form.comment_code() === c.code">{{ c.label }}</option>
            }
          </select>
        </div>
        <div class="field">
          <label [for]="idPrefix() + '-ticket'">{{ 'EVALUATIONS.FIELDS.TICKET' | translate }}</label>
          <input
            class="input"
            type="text"
            maxlength="2000"
            [id]="idPrefix() + '-ticket'"
            [value]="form.ticket_link()"
            [disabled]="busy()"
            [class.invalid]="!!shownErrors().ticket_link"
            [placeholder]="'EVALUATIONS.BULK.UNCHANGED' | translate"
            (input)="form.ticket_link.set($any($event.target).value)"
          />
          @if (shownErrors().ticket_link) {
            <p class="field-error">{{ 'EVALUATIONS.ERRORS.' + shownErrors().ticket_link | translate }}</p>
          }
        </div>
      </div>
      <div class="field">
        <label [for]="idPrefix() + '-reason'">{{ 'EVALUATIONS.FIELDS.REASON' | translate }}</label>
        <textarea
          class="input"
          rows="2"
          [id]="idPrefix() + '-reason'"
          [value]="form.reason()"
          [disabled]="busy()"
          [class.invalid]="!!shownErrors().reason"
          [placeholder]="'EVALUATIONS.BULK.UNCHANGED' | translate"
          (input)="form.reason.set($any($event.target).value)"
        ></textarea>
        @if (shownErrors().reason) {
          <p class="field-error">{{ 'EVALUATIONS.ERRORS.' + shownErrors().reason | translate }}</p>
        }
      </div>
    } @else {
      <fieldset class="decisions" [disabled]="busy()">
        <legend class="label">{{ 'EVALUATIONS.BULK.DECISION' | translate }}</legend>
        @for (d of decisions; track d) {
          <label class="radio">
            <input type="radio" [name]="idPrefix() + '-decision'" [value]="d" [checked]="decision() === d" (change)="decision.set(d)" />
            <span>
              <strong>{{ 'EVALUATIONS.DECISIONS.' + d.toUpperCase() | translate }}</strong>
              <span class="muted small">{{ 'EVALUATIONS.DECISIONS.' + d.toUpperCase() + '_HINT' | translate }}</span>
            </span>
          </label>
        }
      </fieldset>
      <div class="field">
        <label [for]="idPrefix() + '-dreason'">{{ 'EVALUATIONS.FIELDS.REASON_OPTIONAL' | translate }}</label>
        <textarea
          class="input"
          rows="2"
          [id]="idPrefix() + '-dreason'"
          [value]="decisionReason()"
          [disabled]="busy()"
          [class.invalid]="decisionReasonTooLong()"
          (input)="decisionReason.set($any($event.target).value)"
        ></textarea>
        @if (decisionReasonTooLong()) {
          <p class="field-error">{{ 'EVALUATIONS.ERRORS.REASON_TOO_LONG' | translate }}</p>
        }
      </div>
    }

    @if (tried() && cccErrors().form && mode() === 'ccc') {
      <p class="field-error">{{ 'EVALUATIONS.ERRORS.' + cccErrors().form | translate }}</p>
    }
    <div class="actions">
      <ng-content />
      <span class="spacer"></span>
      <button type="button" class="btn btn-primary" [disabled]="busy() || disabled()" (click)="submit()">
        {{ submitLabel() | translate: submitParams() }}
      </button>
    </div>
  `,
  styles: `
    :host {
      display: flex;
      flex-direction: column;
      gap: var(--space-3);
    }
    .segmented {
      align-self: flex-start;
    }
    .hint {
      margin: 0;
      font-size: var(--text-xs);
      color: var(--muted);
    }
    .grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: var(--space-3) var(--space-4);
    }
    .decisions {
      border: none;
      margin: 0;
      padding: 0;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .decisions legend {
      margin-bottom: 4px;
      font-size: var(--text-xs);
      font-weight: 600;
      color: var(--label);
    }
    .radio {
      display: flex;
      align-items: flex-start;
      gap: 8px;
      padding: 8px 10px;
      border-radius: var(--radius);
      border: 1px solid var(--border);
      background: rgba(255, 255, 255, 0.7);
      cursor: pointer;
      font-size: var(--text-sm);
    }
    .radio input {
      margin-top: 3px;
      accent-color: var(--violet-700);
    }
    .radio span {
      display: flex;
      flex-direction: column;
    }
    .actions {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      flex-wrap: wrap;
    }
    .field-error {
      margin: 0;
    }
    @media (max-width: 560px) {
      .grid {
        grid-template-columns: 1fr;
      }
    }
  `,
})
export class EvaluationBulkForm {
  readonly canCcc = input(false);
  readonly canDatr = input(false);
  readonly taxonomy = input<TaxonomyMacro[] | null>(null);
  readonly comments = input<CommentOption[]>([]);
  readonly busy = input(false);
  readonly disabled = input(false);
  readonly idPrefix = input('bulk');
  readonly submitLabel = input('EVALUATIONS.BULK.APPLY');
  readonly submitParams = input<Record<string, unknown>>({});
  readonly submitted = output<BulkAction>();

  protected readonly decisions = DECISIONS;
  protected readonly mode = linkedSignal<'ccc' | 'decision'>(() => (this.canCcc() ? 'ccc' : 'decision'));
  protected readonly form = {
    macro: signal(''),
    submacro: signal(''),
    comment_code: signal(''),
    reason: signal(''),
    ticket_link: signal(''),
  };
  protected readonly decision = signal<WorkflowDecision>('ccc');
  protected readonly decisionReason = signal('');
  protected readonly tried = signal(false);

  private readonly values = computed<BulkCccForm>(() => ({
    macro: this.form.macro(),
    submacro: this.form.submacro(),
    comment_code: this.form.comment_code(),
    reason: this.form.reason(),
    ticket_link: this.form.ticket_link(),
  }));
  protected readonly cccErrors = computed(() => validateBulkCcc(this.values()));
  protected readonly shownErrors = computed(() => (this.tried() ? this.cccErrors() : {}));
  protected readonly decisionReasonTooLong = computed(() => this.decisionReason().trim().length > REASON_MAX);

  protected submit(): void {
    this.tried.set(true);
    if (this.mode() === 'ccc') {
      if (Object.keys(this.cccErrors()).length) return;
      this.submitted.emit({ kind: 'ccc', changes: bulkCccChanges(this.values()) });
    } else {
      if (this.decisionReasonTooLong()) return;
      this.submitted.emit({ kind: 'decision', decision: this.decision(), reason: this.decisionReason().trim() || null });
    }
  }
}
