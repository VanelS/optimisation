import { ChangeDetectionStrategy, Component, computed, inject, input, output, signal } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { Observable } from 'rxjs';
import { Api } from '../../../core/api';
import { Json } from '../../../core/models';
import { ToastService } from '../../../core/toast.service';
import { httpErrorDetail, httpErrorObject, httpStatus } from '../../../execution-audit/audit-utils';
import { IconComponent } from '../../../shared/icon.component';
import { Actor, eligibleForDecision, frozenRows } from './categorization-evaluation-logic';
import { BulkAction, EvaluationBulkForm } from './evaluation-bulk-form';
import {
  CommentOption,
  EvaluationBulkRequest,
  EvaluationBulkResponse,
  EvaluationRow,
  TaxonomyMacro,
  WorkflowBulkDecisionRequest,
  WorkflowDecisionResult,
} from './evaluation.model';

/** Server limit of one atomic bulk update (save_evaluations / decide). */
export const MAX_BULK_TARGETS = 100;

@Component({
  selector: 'hermes-evaluation-bulk',
  imports: [TranslatePipe, IconComponent, EvaluationBulkForm],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="bar" role="region" [attr.aria-label]="'EVALUATIONS.BULK.SELECTION' | translate">
      <span class="count">
        <hermes-icon name="check-circle" [size]="15" />
        {{ 'EVALUATIONS.BULK.SELECTED' | translate: { count: selected().length, max: max } }}
      </span>
      <button type="button" class="btn btn-ghost btn-sm" (click)="cleared.emit()">{{ 'EVALUATIONS.BULK.CLEAR' | translate }}</button>
      <span class="spacer"></span>
      @if (blockedReason(); as reason) {
        <span class="muted small">{{ reason | translate }}</span>
      } @else {
        <button type="button" class="btn btn-sm" [class.btn-primary]="!open()" [attr.aria-expanded]="open()" (click)="open.set(!open())">
          <hermes-icon [name]="open() ? 'chevron-up' : 'edit'" [size]="13" />
          {{ (open() ? 'EVALUATIONS.BULK.HIDE_FORM' : 'EVALUATIONS.BULK.EDIT_SELECTION') | translate }}
        </button>
      }
    </div>
    @if (open() && !blockedReason()) {
      <div class="form">
        <hermes-evaluation-bulk-form
          idPrefix="sel-bulk"
          [canCcc]="actor().isCcc"
          [canDatr]="actor().isDatr"
          [taxonomy]="taxonomy()"
          [comments]="comments()"
          [busy]="busy()"
          submitLabel="EVALUATIONS.BULK.APPLY_SELECTION"
          [submitParams]="{ count: selected().length }"
          (submitted)="apply($event)"
        >
          @if (notice(); as n) {
            <span class="panel-warn small">{{ n.key | translate: n.params }}</span>
          }
        </hermes-evaluation-bulk-form>
        @if (error(); as e) {
          <p class="panel-error" role="alert">{{ e.key | translate: e.params }}</p>
        }
      </div>
    }
  `,
  styles: `
    :host {
      display: block;
      border-bottom: 1px solid var(--border);
      background: linear-gradient(90deg, var(--violet-50), rgba(241, 233, 250, 0.35));
    }
    .bar {
      display: flex;
      align-items: center;
      gap: var(--space-3);
      padding: 10px var(--space-5);
    }
    .count {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-weight: 600;
      color: var(--violet-800);
      font-size: var(--text-sm);
    }
    .form {
      padding: 0 var(--space-5) var(--space-4);
      display: flex;
      flex-direction: column;
      gap: var(--space-3);
    }
    .panel-warn.small {
      padding: 6px 10px;
    }
    .panel-error {
      margin: 0;
    }
  `,
})
export class EvaluationBulk {
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);

  readonly runId = input.required<string>();
  readonly selected = input<EvaluationRow[]>([]);
  readonly actor = input.required<Actor>();
  readonly taxonomy = input<TaxonomyMacro[] | null>(null);
  readonly comments = input<CommentOption[]>([]);
  readonly analysisClosed = input(false);
  readonly cleared = output<void>();
  readonly applied = output<void>();

  protected readonly max = MAX_BULK_TARGETS;
  protected readonly open = signal(false);
  protected readonly busy = signal(false);
  protected readonly error = signal<{ key: string; params?: Record<string, unknown> } | null>(null);

  protected readonly blockedReason = computed(() => {
    if (this.analysisClosed()) return 'EVALUATIONS.BULK.CLOSED';
    if (!this.actor().isCcc && !this.actor().isDatr) return 'EVALUATIONS.BULK.NO_PROFILE';
    if (this.selected().length > MAX_BULK_TARGETS) return 'EVALUATIONS.BULK.TOO_MANY';
    return null;
  });
  /** Rows the action will leave out, announced before applying. */
  protected readonly notice = computed(() => {
    const frozen = frozenRows(this.selected()).length;
    return frozen && this.actor().isCcc ? { key: 'EVALUATIONS.BULK.FROZEN_SKIPPED', params: { count: frozen } } : null;
  });

  protected apply(action: BulkAction): void {
    this.error.set(null);
    if (action.kind === 'ccc') {
      const targets = this.selected()
        .filter((r) => r.status !== 'accepted')
        .map((r) => ({ row_uid: r.row_uid, expected_version: r.version }));
      if (!targets.length) return this.error.set({ key: 'EVALUATIONS.BULK.NOTHING_ELIGIBLE' });
      const body: EvaluationBulkRequest = { profile: 'ccc', targets, changes: action.changes };
      this.run(
        this.api.bulkCategorizationEvaluations<EvaluationBulkResponse>(this.runId(), body as unknown as Json),
        (r) => r.updated,
      );
    } else {
      const eligible = eligibleForDecision(this.selected(), action.decision, this.actor());
      if (!eligible.length) return this.error.set({ key: 'EVALUATIONS.BULK.NOTHING_ELIGIBLE' });
      const body: WorkflowBulkDecisionRequest = {
        row_uids: eligible.map((r) => r.row_uid),
        decision: action.decision,
        reason: action.reason,
      };
      this.run(
        this.api.decideCategorizationRows<WorkflowDecisionResult>(this.runId(), body as unknown as Json),
        (r) => r.decided.length,
        this.selected().length - eligible.length,
      );
    }
  }

  private run<T>(
    req: Observable<T>,
    count: (r: T) => number,
    skipped = frozenRows(this.selected()).length,
  ): void {
    this.busy.set(true);
    req.subscribe({
      next: (r) => {
        this.busy.set(false);
        this.open.set(false);
        this.toast.success('EVALUATIONS.BULK.DONE', { count: count(r), skipped });
        this.applied.emit();
      },
      error: (e) => {
        this.busy.set(false);
        const status = httpStatus(e);
        const detail = httpErrorObject<{ row_uids?: string[] }>(e);
        if (status === 409 && detail?.row_uids)
          this.error.set({ key: 'EVALUATIONS.BULK.CONFLICT', params: { count: detail.row_uids.length } });
        else if (status === 409) this.error.set({ key: 'EVALUATIONS.ERRORS.ANALYSIS_CLOSED' });
        else this.error.set({ key: httpErrorDetail(e) ?? 'COMMON.SAVE_ERROR' });
      },
    });
  }
}
