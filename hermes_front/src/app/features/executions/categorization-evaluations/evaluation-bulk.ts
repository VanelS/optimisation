import { ChangeDetectionStrategy, Component, computed, inject, input, output, signal } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { Observable, concatMap, from, reduce } from 'rxjs';
import { Api } from '../../../core/api';
import { Json } from '../../../core/models';
import { ToastService } from '../../../core/toast.service';
import { httpErrorDetail, httpErrorObject, httpStatus } from '../../../execution-audit/audit-utils';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { Actor, canEditCategories, chunk, frozenRows } from './categorization-evaluation-logic';
import { BulkAction, EvaluationBulkForm } from './evaluation-bulk-form';
import {
  CommentOption,
  EvaluationBulkRequest,
  EvaluationBulkResponse,
  EvaluationStatus,
  TaxonomyMacro,
  WorkflowBulkDecisionRequest,
  WorkflowDecisionResult,
} from './evaluation.model';

/** Back-end limit of one atomic bulk call: a larger selection is sent in successive slices. */
export const MAX_BULK_TARGETS = 100;

/** What a bulk write needs from a selected row, whichever table it was ticked in. */
export interface BulkTarget {
  row_uid: string;
  version: number;
  status: EvaluationStatus | null;
}

type Message = { key: string; params?: Record<string, unknown> };

/**
 * Selection bar of both evaluation tables. Ticked rows are written here, in slices of 100; « every
 * filtered row » goes to the server-side job of bulk-by-filter (the parent opens it on `byFilter`).
 */
@Component({
  selector: 'hermes-evaluation-bulk',
  imports: [TranslatePipe, ...FORMAT_PIPES, IconComponent, EvaluationBulkForm],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="bar" role="region" [attr.aria-label]="'EVALUATIONS.BULK.SELECTION' | translate">
      <span class="count">
        <hermes-icon name="check-circle" [size]="15" />
        @if (allFiltered()) {
          {{ 'EVALUATIONS.BULK.ALL_FILTERED' | translate: { count: (filteredTotal() | hNumber) } }}
        } @else {
          {{ 'EVALUATIONS.BULK.SELECTED' | translate: { count: (selected().length | hNumber) } }}
        }
      </span>
      @if (allFiltered()) {
        <button type="button" class="link-btn small" (click)="pageOnly.emit()">{{ 'EVALUATIONS.BULK.PAGE_ONLY' | translate }}</button>
      } @else if (offerAll()) {
        <button type="button" class="link-btn small strong" (click)="selectAll.emit()">
          {{ 'EVALUATIONS.BULK.SELECT_ALL_FILTERED' | translate: { count: (filteredTotal() | hNumber) } }}
        </button>
      }
      <button type="button" class="btn btn-ghost btn-sm" (click)="cleared.emit()">{{ 'EVALUATIONS.BULK.CLEAR' | translate }}</button>
      <span class="spacer"></span>
      @if (blockedReason(); as reason) {
        <span class="muted small">{{ reason | translate }}</span>
      } @else if (allFiltered()) {
        <button type="button" class="btn btn-sm btn-primary" (click)="byFilter.emit()">
          <hermes-icon name="layers" [size]="13" />
          {{ 'EVALUATIONS.BULK.ANALYSE_ALL' | translate: { count: (filteredTotal() | hNumber) } }}
        </button>
      } @else {
        <button type="button" class="btn btn-sm" [class.btn-primary]="!open()" [attr.aria-expanded]="open()" (click)="open.set(!open())">
          <hermes-icon [name]="open() ? 'chevron-up' : 'edit'" [size]="13" />
          {{ (open() ? 'EVALUATIONS.BULK.HIDE_FORM' : 'EVALUATIONS.BULK.EDIT_SELECTION') | translate }}
        </button>
      }
    </div>
    @if (open() && !blockedReason() && !allFiltered()) {
      <div class="form">
        <hermes-evaluation-bulk-form
          idPrefix="sel-bulk"
          [canCcc]="canEdit()"
          [canDatr]="actor().isDatr"
          [taxonomy]="taxonomy()"
          [comments]="comments()"
          [busy]="busy()"
          submitLabel="EVALUATIONS.BULK.APPLY_SELECTION"
          [submitParams]="{ count: selected().length }"
          (submitted)="apply($event)"
        >
          @if (progress(); as p) {
            <span class="muted small" role="status">{{ 'EVALUATIONS.BULK.PROGRESS' | translate: p }}</span>
          } @else if (notice(); as n) {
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
      border-radius: var(--radius);
      border: 1px solid var(--violet-100);
      background: linear-gradient(90deg, var(--violet-50), rgba(241, 233, 250, 0.35));
      position: sticky;
      top: 0;
      z-index: 6;
      animation: fade-in 0.2s both;
    }
    .bar {
      display: flex;
      align-items: center;
      gap: var(--space-3);
      padding: 8px 12px;
      flex-wrap: wrap;
    }
    .count {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-weight: 600;
      color: var(--violet-800);
      font-size: var(--text-sm);
      font-variant-numeric: tabular-nums;
    }
    .strong {
      font-weight: 600;
    }
    .form {
      padding: 0 12px 12px;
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
  readonly selected = input<BulkTarget[]>([]);
  readonly actor = input.required<Actor>();
  readonly taxonomy = input<TaxonomyMacro[] | null>(null);
  readonly comments = input<CommentOption[]>([]);
  readonly analysisClosed = input(false);
  /** Every row of the filters is selected, not only the ticked ones. */
  readonly allFiltered = input(false);
  /** Rows matching the filters. */
  readonly filteredTotal = input(0);
  /** The whole page is ticked and more rows match: offer them all. */
  readonly offerAll = input(false);
  readonly cleared = output<void>();
  readonly applied = output<void>();
  /** Some slices were written before a failure: the list must refresh, the selection stays. */
  readonly written = output<void>();
  readonly selectAll = output<void>();
  readonly pageOnly = output<void>();
  readonly byFilter = output<void>();

  protected readonly open = signal(false);
  protected readonly busy = signal(false);
  protected readonly progress = signal<{ done: number; total: number } | null>(null);
  protected readonly error = signal<Message | null>(null);
  protected readonly canEdit = computed(() => canEditCategories(this.actor()));

  protected readonly blockedReason = computed(() => {
    if (this.analysisClosed()) return 'EVALUATIONS.BULK.CLOSED';
    if (!this.actor().isCcc && !this.actor().isDatr) return 'EVALUATIONS.BULK.NO_PROFILE';
    return null;
  });
  /** Rows the action will leave out, announced before applying. */
  protected readonly notice = computed(() => {
    const frozen = frozenRows(this.selected()).length;
    return frozen ? { key: 'EVALUATIONS.BULK.FROZEN_SKIPPED', params: { count: frozen } } : null;
  });

  protected apply(action: BulkAction): void {
    this.error.set(null);
    if (action.kind === 'ccc') {
      const targets = this.selected()
        .filter((r) => r.status !== 'accepted')
        .map((r) => ({ row_uid: r.row_uid, expected_version: r.version }));
      if (!targets.length) return this.error.set({ key: 'EVALUATIONS.BULK.NOTHING_ELIGIBLE' });
      this.run(
        chunk(targets, MAX_BULK_TARGETS),
        (slice) =>
          this.api.bulkCategorizationEvaluations<EvaluationBulkResponse>(this.runId(), {
            targets: slice,
            ...action.fields,
          } satisfies EvaluationBulkRequest as unknown as Json),
        (r) => r.rows.length,
        frozenRows(this.selected()).length,
      );
    } else {
      const uids = this.selected().map((r) => ({ row_uid: r.row_uid }));
      this.run(
        chunk(uids, MAX_BULK_TARGETS),
        (slice) =>
          this.api.decideCategorizationRows<WorkflowDecisionResult>(this.runId(), {
            targets: slice,
            decision: action.decision,
            reason: action.reason,
          } satisfies WorkflowBulkDecisionRequest as unknown as Json),
        (r) => r.row_uids.length,
        0,
      );
    }
  }

  /** Slices one after the other: a failure stops the rest and says how many rows were already written. */
  private run<S, T>(slices: S[][], send: (slice: S[]) => Observable<T>, count: (r: T) => number, skipped: number): void {
    const total = slices.reduce((n, s) => n + s.length, 0);
    let done = 0;
    this.busy.set(true);
    this.progress.set(slices.length > 1 ? { done: 0, total } : null);
    from(slices)
      .pipe(
        concatMap((slice) => send(slice)),
        reduce((n, r) => {
          done += count(r);
          if (slices.length > 1) this.progress.set({ done, total });
          return n + 1;
        }, 0),
      )
      .subscribe({
        next: () => {
          this.busy.set(false);
          this.progress.set(null);
          this.open.set(false);
          this.toast.success('EVALUATIONS.BULK.DONE', { count: done, skipped });
          this.applied.emit();
        },
        error: (e) => {
          this.busy.set(false);
          this.progress.set(null);
          const status = httpStatus(e);
          const detail = httpErrorObject<{ row_uids?: string[] }>(e);
          if (status === 409 && detail?.row_uids)
            this.error.set({ key: 'EVALUATIONS.BULK.CONFLICT', params: { count: detail.row_uids.length, done } });
          else if (done) this.error.set({ key: 'EVALUATIONS.BULK.PARTIAL', params: { done, total } });
          else if (status === 409) this.error.set({ key: 'EVALUATIONS.ERRORS.ANALYSIS_CLOSED' });
          else this.error.set({ key: httpErrorDetail(e) ?? 'COMMON.SAVE_ERROR' });
          if (done) this.written.emit();
        },
      });
  }
}
