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
import { rxResource } from '@angular/core/rxjs-interop';
import { TranslatePipe } from '@ngx-translate/core';
import { Subscription, catchError, of } from 'rxjs';
import { Api } from '../../../core/api';
import { JudgedRow } from '../../../core/models';
import { EmptyStateComponent } from '../../../shared/empty-state.component';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { SpinnerComponent } from '../../../shared/spinner.component';
import { TopScrollDirective } from '../../../shared/top-scroll.directive';
import { BulkByFilter } from '../categorization-evaluations/bulk-by-filter';
import { filtersToParams, operatorOptions } from '../categorization-evaluations/categorization-evaluation-logic';
import { injectActor } from '../categorization-evaluations/evaluation-actor';
import { BulkTarget, EvaluationBulk } from '../categorization-evaluations/evaluation-bulk';
import { EvaluationFiltersBar } from '../categorization-evaluations/evaluation-filters-bar';
import {
  AnalysisState,
  CommentOption,
  EMPTY_FILTERS,
  EvaluationFilters,
  EvaluationOperators,
  STATUS_CHIP,
  TaxonomyMacro,
} from '../categorization-evaluations/evaluation.model';
import { RowsExplorer } from '../rows-explorer/rows-explorer';
import {
  EvaluateRequest,
  ProcessedRow,
  ProcessedRowsPage,
  bulkTarget,
  isAnalysisClosed,
  pageColumns,
  pageRows,
  rowValues,
} from './evaluation-rows';

export const EVAL_PAGE_SIZE = 100;

/**
 * Lines of a run. Judged mode is the rows explorer (every column, server-side filters, batch actions).
 * Categorization mode lists the processed rows with the filters, the selection (a page, ticked rows or
 * every filtered row) and the bulk actions of the categorization evaluation, for CC&C and DATR alike.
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
    EvaluationFiltersBar,
    EvaluationBulk,
    BulkByFilter,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[class.compact]': 'isManualEntries()' },
  templateUrl: './rows-grid.html',
  styleUrl: './rows-grid.scss',
})
export class RowsGrid {
  private readonly api = inject(Api);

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
  readonly evaluateRow = output<EvaluateRequest>();
  readonly evaluationsChanged = output<void>();

  private readonly explorer = viewChild(RowsExplorer);
  protected readonly actor = injectActor();
  protected readonly statusChip = STATUS_CHIP;

  // ---- categorization mode ----
  protected readonly filters = signal<EvaluationFilters>(EMPTY_FILTERS);
  /** Back to the first page when the filters or the mode change. */
  protected readonly pageIndex = linkedSignal(() => (this.evaluationMode(), this.filters(), 0));
  protected readonly loading = signal(false);
  protected readonly error = signal<string | null>(null);
  private readonly reloadTick = signal(0);
  private sub?: Subscription;

  protected readonly evalPage = signal<ProcessedRowsPage | null>(null);
  protected readonly evalRows = computed(() => pageRows(this.evalPage()));
  protected readonly evalColumns = computed(() => pageColumns(this.evalPage()));
  protected readonly rowValues = rowValues;
  protected readonly pageSize = signal(EVAL_PAGE_SIZE);
  protected readonly total = computed(() => this.evalPage()?.total ?? 0);
  protected readonly pageCount = computed(() => Math.max(1, Math.ceil(this.total() / this.pageSize())));

  // Lookups of the evaluation: they degrade gracefully, the table stays usable without them.
  private readonly operatorsRes = rxResource({
    params: () => (this.evaluationMode() ? this.runId() : undefined),
    stream: ({ params }) =>
      this.api
        .getCategorizationEvaluationOperators<EvaluationOperators>(params)
        .pipe(catchError(() => of<EvaluationOperators>({ operators: [], my_operator_id: null }))),
  });
  private readonly analysisRes = rxResource({
    params: () => (this.evaluationMode() ? { runId: this.runId(), tick: this.reloadTick() } : undefined),
    stream: ({ params }) => this.api.getCategorizationAnalysis<AnalysisState>(params.runId).pipe(catchError(() => of(null))),
  });
  private readonly taxonomyRes = rxResource({
    params: () => (this.evaluationMode() ? this.runId() : undefined),
    stream: ({ params }) => this.api.getCategorizationTaxonomy<TaxonomyMacro>(params).pipe(catchError(() => of(null))),
  });
  private readonly commentsRes = rxResource({
    params: () => (this.evaluationMode() ? this.runId() : undefined),
    stream: ({ params }) =>
      this.api.getCategorizationEvaluationComments<CommentOption>(params).pipe(catchError(() => of([]))),
  });
  private readonly operatorsWire = computed(() => (this.operatorsRes.hasValue() ? this.operatorsRes.value() : null));
  protected readonly operators = computed(() => operatorOptions(this.operatorsWire()));
  protected readonly myOperatorId = computed(() => this.operatorsWire()?.my_operator_id ?? null);
  protected readonly analysisClosed = computed(() =>
    isAnalysisClosed(this.analysisRes.hasValue() ? this.analysisRes.value() : null),
  );
  protected readonly taxonomy = computed(() => (this.taxonomyRes.hasValue() ? this.taxonomyRes.value() : null));
  protected readonly comments = computed(() => (this.commentsRes.hasValue() ? this.commentsRes.value() : []));

  // ---- selection: ticked rows (kept across pages) or every filtered row ----
  private readonly selection = signal<ReadonlyMap<string, BulkTarget>>(new Map());
  protected readonly allFiltered = signal(false);
  protected readonly byFilterOpen = signal(false);
  private readonly pageTargets = computed(() => this.evalRows().flatMap((r) => bulkTarget(r) ?? []));
  protected readonly selectedRows = computed<BulkTarget[]>(() => {
    const fresh = new Map(this.pageTargets().map((t) => [t.row_uid, t]));
    return [...this.selection().values()].map((t) => fresh.get(t.row_uid) ?? t);
  });
  protected readonly selectedCount = computed(() => (this.allFiltered() ? this.total() : this.selection().size));
  protected readonly pageAllSelected = computed(
    () => this.pageTargets().length > 0 && this.pageTargets().every((t) => this.selection().has(t.row_uid)),
  );
  protected readonly pageSomeSelected = computed(
    () => !this.pageAllSelected() && this.pageTargets().some((t) => this.selection().has(t.row_uid)),
  );
  protected readonly offerAll = computed(() => this.pageAllSelected() && this.total() > this.selection().size);

  constructor() {
    effect(() => {
      if (!this.evaluationMode()) return;
      const runId = this.runId();
      const params = {
        ...filtersToParams(this.filters(), this.myOperatorId()),
        limit: EVAL_PAGE_SIZE,
        offset: this.pageIndex() * EVAL_PAGE_SIZE,
      };
      this.reloadTick();
      untracked(() => this.fetch(runId, params));
    });
    inject(DestroyRef).onDestroy(() => this.sub?.unsubscribe());
  }

  reload(): void {
    this.explorer()?.reload();
    this.reloadTick.update((n) => n + 1);
  }

  clearSelection(): void {
    this.explorer()?.clearSelection();
    this.allFiltered.set(false);
    this.selection.set(new Map());
  }

  /** The row after `uid` on the current page (« next entry » of the analysis panel). */
  nextEntry(uid: string): EvaluateRequest | null {
    const rows = this.evalRows();
    const i = rows.findIndex((r) => r.row_uid === uid);
    const next = i < 0 ? undefined : rows.slice(i + 1).find((r) => !!bulkTarget(r));
    return next?.row_uid ? { uid: next.row_uid, values: rowValues(next) } : null;
  }

  private fetch(runId: string, params: Record<string, string | number | null>): void {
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

  // ---- filters / paging ----
  protected setFilters(f: EvaluationFilters): void {
    this.clearSelection();
    this.filters.set(f);
  }

  protected goTo(index: number): void {
    this.pageIndex.set(Math.min(Math.max(0, index), this.pageCount() - 1));
  }

  // ---- selection ----
  protected isSelected(r: ProcessedRow): boolean {
    return this.allFiltered() || (!!r.row_uid && this.selection().has(r.row_uid));
  }

  protected toggleRow(r: ProcessedRow): void {
    const target = bulkTarget(r);
    if (!target) return;
    this.allFiltered.set(false);
    const next = new Map(this.selection());
    if (!next.delete(target.row_uid)) next.set(target.row_uid, target);
    this.selection.set(next);
  }

  protected togglePage(): void {
    this.allFiltered.set(false);
    const select = !this.pageAllSelected();
    const next = new Map(this.selection());
    for (const t of this.pageTargets()) {
      if (select) next.set(t.row_uid, t);
      else next.delete(t.row_uid);
    }
    this.selection.set(next);
  }

  protected onBulkDone(): void {
    this.clearSelection();
    this.byFilterOpen.set(false);
    this.reload();
    this.evaluationsChanged.emit();
  }

  protected onWritten(): void {
    this.reload();
    this.evaluationsChanged.emit();
  }

  protected evaluate(r: ProcessedRow): void {
    if (r.row_uid && r.linked) this.evaluateRow.emit({ uid: r.row_uid, values: rowValues(r) });
  }
}
