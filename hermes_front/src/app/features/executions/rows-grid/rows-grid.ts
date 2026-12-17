import { NgTemplateOutlet } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  linkedSignal,
  output,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { Subscription } from 'rxjs';
import { Api } from '../../../core/api';
import { JudgedRow } from '../../../core/models';
import { ToastService } from '../../../core/toast.service';
import { AuthService } from '../../../services/auth.service';
import { EmptyStateComponent } from '../../../shared/empty-state.component';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { SpinnerComponent } from '../../../shared/spinner.component';
import { TopScrollDirective } from '../../../shared/top-scroll.directive';
import { RowsExplorer } from '../rows-explorer/rows-explorer';
import {
  EVALUATION_ORIGINS,
  GRID_DECISIONS,
  MAX_DECISION_ROWS,
  OperatorOption,
  ProcessedRowsPage,
  isAnalysisClosed,
  operatorList,
  pageColumns,
  pageRows,
  rowValues,
} from './evaluation-rows';
import type { WorkflowDecision } from '../categorization-evaluations/evaluation.model';

export const EVAL_PAGE_SIZE = 100;
type EvalQuery = Record<string, string | number | boolean | null | readonly string[]>;

/**
 * Lines of a run. Judged mode is the rows explorer (every column, server-side filters, batch actions);
 * evaluation mode lists the categorization rows with their workflow decisions.
 */
@Component({
  selector: 'hermes-rows-grid',
  imports: [
    NgTemplateOutlet,
    TranslatePipe,
    ...FORMAT_PIPES,
    IconComponent,
    SpinnerComponent,
    EmptyStateComponent,
    TopScrollDirective,
    RowsExplorer,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[class.compact]': 'isManualEntries()' },
  templateUrl: './rows-grid.html',
  styleUrl: './rows-grid.scss',
})
export class RowsGrid {
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);
  protected readonly auth = inject(AuthService);

  readonly runId = input.required<string>();
  readonly isManualEntries = input(false);
  readonly evaluationMode = input(false);
  /** Incremented by the host to show KO rows and open the first unjudged one. */
  readonly focusKo = input(0);
  /** Set by the host to show the KO rows of one rule (no row is opened). */
  readonly focusRule = input('');

  readonly judgeRow = output<JudgedRow>();
  readonly bulkJudge = output<JudgedRow[]>();
  /** Every row still to judge under the explorer's filters received one decision. */
  readonly batchJudged = output<void>();
  readonly evaluateRow = output<string>();
  readonly evaluationsChanged = output<void>();

  private readonly explorer = viewChild(RowsExplorer);
  protected readonly origins = EVALUATION_ORIGINS;
  protected readonly decisions = GRID_DECISIONS;
  protected readonly maxDecisionRows = MAX_DECISION_ROWS;

  // ---- evaluation mode ----
  /** Back to the first page when the host switches mode. */
  protected readonly pageIndex = linkedSignal(() => (this.evaluationMode(), 0));
  protected readonly loading = signal(false);
  protected readonly error = signal<string | null>(null);
  private readonly reloadTick = signal(0);
  private sub?: Subscription;
  protected readonly evalPage = signal<ProcessedRowsPage | null>(null);
  protected readonly evalRows = computed(() => pageRows(this.evalPage()));
  protected readonly evalColumns = computed(() => pageColumns(this.evalPage()));
  protected readonly operators = signal<OperatorOption[]>([]);
  protected readonly analysisClosed = signal(false);
  protected readonly originFilter = signal<string[]>([]);
  protected readonly operatorFilter = signal('');
  protected readonly myLines = signal(false);
  protected readonly modifiedOnly = signal(false);
  protected readonly evalSelection = signal(new Set<string>());
  protected readonly deciding = signal(false);
  protected readonly rowValues = rowValues;

  protected readonly pageSize = signal(EVAL_PAGE_SIZE);
  protected readonly total = computed(() => this.evalPage()?.total ?? 0);
  protected readonly pageCount = computed(() => Math.max(1, Math.ceil(this.total() / this.pageSize())));

  protected readonly allEvalSelected = computed(
    () => this.evalRows().length > 0 && this.evalRows().every((r) => this.evalSelection().has(r.row_uid)),
  );

  constructor() {
    effect(() => {
      if (!this.evaluationMode()) return;
      const runId = this.runId();
      const params: EvalQuery = {
        origins: this.originFilter(),
        operator_id: this.operatorFilter() || null,
        my_lines: this.myLines() || null,
        categories_modified: this.modifiedOnly() || null,
        limit: EVAL_PAGE_SIZE,
        offset: this.pageIndex() * EVAL_PAGE_SIZE,
      };
      this.reloadTick();
      untracked(() => this.fetch(runId, params));
    });
    effect(() => {
      if (!this.evaluationMode()) return;
      const runId = this.runId();
      untracked(() => this.loadEvaluationContext(runId));
    });
    inject(DestroyRef).onDestroy(() => this.sub?.unsubscribe());
  }

  reload(): void {
    this.explorer()?.reload();
    this.reloadTick.update((n) => n + 1);
  }

  clearSelection(): void {
    this.explorer()?.clearSelection();
    this.evalSelection.set(new Set());
  }

  private fetch(runId: string, params: EvalQuery): void {
    this.sub?.unsubscribe();
    this.loading.set(true);
    this.error.set(null);
    this.sub = this.api.listCategorizationProcessedRows<ProcessedRowsPage>(runId, params).subscribe({
      next: (p) => {
        this.evalPage.set(p);
        this.loading.set(false);
      },
      error: (e: HttpErrorResponse) => {
        this.loading.set(false);
        this.error.set(e.status === 404 ? 'EXECUTIONS.GRID.EVAL_UNAVAILABLE' : 'EXECUTIONS.GRID.LOAD_ERROR');
      },
    });
  }

  private loadEvaluationContext(runId: string): void {
    this.api.getCategorizationEvaluationOperators(runId).subscribe({
      next: (o) => this.operators.set(operatorList(o)),
      error: () => this.operators.set([]),
    });
    this.api.getCategorizationAnalysis(runId).subscribe({
      next: (a) => this.analysisClosed.set(isAnalysisClosed(a)),
      error: () => this.analysisClosed.set(false),
    });
  }

  // ---- filters / paging ----
  protected toggleOrigin(o: string): void {
    this.originFilter.update((list) => (list.includes(o) ? list.filter((x) => x !== o) : [...list, o]));
    this.pageIndex.set(0);
  }
  protected setOperator(id: string): void {
    this.operatorFilter.set(id);
    this.pageIndex.set(0);
  }
  protected setMyLines(v: boolean): void {
    this.myLines.set(v);
    this.pageIndex.set(0);
  }
  protected setModified(v: boolean): void {
    this.modifiedOnly.set(v);
    this.pageIndex.set(0);
  }
  protected goTo(index: number): void {
    this.pageIndex.set(Math.min(Math.max(0, index), this.pageCount() - 1));
  }

  // ---- evaluation selection / decisions ----
  protected toggleEval(uid: string): void {
    this.evalSelection.update((s) => {
      const next = new Set(s);
      if (!next.delete(uid)) next.add(uid);
      return next;
    });
  }
  protected toggleEvalPage(): void {
    const select = !this.allEvalSelected();
    this.evalSelection.update((s) => {
      const next = new Set(s);
      for (const r of this.evalRows()) {
        if (select) next.add(r.row_uid);
        else next.delete(r.row_uid);
      }
      return next;
    });
  }
  protected decide(decision: WorkflowDecision): void {
    const rowUids = [...this.evalSelection()];
    if (!rowUids.length || rowUids.length > MAX_DECISION_ROWS || this.deciding()) return;
    this.deciding.set(true);
    this.api.decideCategorizationRows(this.runId(), { row_uids: rowUids, decision, reason: null }).subscribe({
      next: () => {
        this.deciding.set(false);
        this.toast.success('EXECUTIONS.GRID.DECIDED', { count: rowUids.length });
        this.evalSelection.set(new Set());
        this.reload();
        this.evaluationsChanged.emit();
      },
      error: (e: HttpErrorResponse) => {
        this.deciding.set(false);
        const blocked = (e.error?.detail as { row_uids?: unknown } | undefined)?.row_uids;
        if (e.status === 409 && Array.isArray(blocked))
          this.toast.error('EXECUTIONS.GRID.DECIDE_CONFLICT', { count: blocked.length });
        else this.toast.error(e.status === 409 ? 'EXECUTIONS.GRID.ANALYSIS_CLOSED' : 'EXECUTIONS.GRID.DECIDE_ERROR');
      },
    });
  }

  protected operatorLabel(o: OperatorOption): string {
    return o.label || o.name || o.email || o.id;
  }
}
