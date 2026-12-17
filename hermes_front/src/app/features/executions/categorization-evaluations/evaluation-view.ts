import { CdkTrapFocus } from '@angular/cdk/a11y';
import { ChangeDetectionStrategy, Component, computed, inject, input, linkedSignal, signal } from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import { TranslatePipe } from '@ngx-translate/core';
import { catchError, of } from 'rxjs';
import { Api, saveBlob } from '../../../core/api';
import { ToastService } from '../../../core/toast.service';
import { httpErrorDetail, httpStatus } from '../../../execution-audit/audit-utils';
import { EmptyStateComponent } from '../../../shared/empty-state.component';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { SpinnerComponent } from '../../../shared/spinner.component';
import { BulkByFilter } from './bulk-by-filter';
import {
  canCloseAnalysis,
  canEditCategories,
  canReopenAnalysis,
  filtersToParams,
  operatorOptions,
  originOf,
  validateReopenReason,
} from './categorization-evaluation-logic';
import { injectActor } from './evaluation-actor';
import { BulkTarget, EvaluationBulk } from './evaluation-bulk';
import { EvaluationFiltersBar } from './evaluation-filters-bar';
import { EvaluationImport } from './evaluation-import';
import { EvaluationPanel } from './evaluation-panel';
import {
  AnalysisState,
  CommentOption,
  EMPTY_FILTERS,
  EvaluationFilters,
  EvaluationOperators,
  EvaluationPage,
  EvaluationRow,
  EvaluationSummary,
  STATUS_CHIP,
  TaxonomyMacro,
} from './evaluation.model';
import { FullExport } from './full-export';

export const PAGE_SIZE = 100;

/** Categorization evaluations of one run: KPIs, filtered list, bulk actions, Excel round trip, analysis closure. */
@Component({
  selector: 'hermes-categorization-evaluations',
  imports: [
    TranslatePipe,
    CdkTrapFocus,
    IconComponent,
    EmptyStateComponent,
    SpinnerComponent,
    EvaluationFiltersBar,
    EvaluationBulk,
    BulkByFilter,
    EvaluationImport,
    EvaluationPanel,
    FullExport,
    ...FORMAT_PIPES,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './evaluation-view.html',
  styleUrl: './evaluation-view.scss',
})
export class EvaluationView {
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);

  readonly runId = input.required<string>();

  protected readonly actor = injectActor();
  protected readonly pageSize = PAGE_SIZE;
  protected readonly statusChip = STATUS_CHIP;

  protected readonly filters = signal<EvaluationFilters>(EMPTY_FILTERS);
  protected readonly offset = linkedSignal({ source: this.filters, computation: () => 0 });
  /** Ticked rows, kept across pages (row_uid → what a bulk write needs). No cap: writes go in slices. */
  private readonly selection = signal<ReadonlyMap<string, BulkTarget>>(new Map());
  /** Every row of the filters is selected (bulk-by-filter), not only the ticked ones. */
  protected readonly allFiltered = signal(false);

  protected readonly openRow = signal<string | null>(null);
  protected readonly dialog = signal<'bulk-filter' | 'import' | 'close' | 'reopen' | null>(null);
  protected readonly exporting = signal(false);
  protected readonly analysisBusy = signal(false);
  protected readonly analysisError = signal<string | null>(null);
  protected readonly reopenReason = signal('');
  protected readonly reopenTried = signal(false);

  // ---------- Server state ----------
  protected readonly list = rxResource({
    params: () => ({ runId: this.runId(), filters: this.filters(), offset: this.offset(), mine: this.myOperatorId() }),
    stream: ({ params }) =>
      this.api.listCategorizationEvaluations<EvaluationPage>(params.runId, {
        ...filtersToParams(params.filters, params.mine),
        limit: PAGE_SIZE,
        offset: params.offset,
      }),
  });
  protected readonly summary = rxResource({
    params: () => this.runId(),
    stream: ({ params }) => this.api.getCategorizationEvaluationSummary<EvaluationSummary>(params),
  });
  protected readonly analysisRes = rxResource({
    params: () => this.runId(),
    stream: ({ params }) => this.api.getCategorizationAnalysis<AnalysisState>(params),
  });
  // Lookups degrade gracefully: the list stays usable without them.
  private readonly operatorsRes = rxResource({
    params: () => this.runId(),
    stream: ({ params }) =>
      this.api
        .getCategorizationEvaluationOperators<EvaluationOperators>(params)
        .pipe(catchError(() => of<EvaluationOperators>({ operators: [], my_operator_id: null }))),
  });
  private readonly taxonomyRes = rxResource({
    params: () => this.runId(),
    stream: ({ params }) =>
      this.api.getCategorizationTaxonomy<TaxonomyMacro>(params).pipe(catchError(() => of(null))),
  });
  private readonly commentsRes = rxResource({
    params: () => this.runId(),
    stream: ({ params }) =>
      this.api.getCategorizationEvaluationComments<CommentOption>(params).pipe(catchError(() => of([]))),
  });

  /** Last loaded page, kept on screen while the next one loads. */
  protected readonly page = linkedSignal<EvaluationPage | undefined, EvaluationPage | null>({
    source: () => (this.list.hasValue() ? this.list.value() : undefined),
    computation: (next, prev) => next ?? prev?.value ?? null,
  });
  protected readonly rows = computed(() => this.page()?.rows ?? []);
  protected readonly total = computed(() => this.page()?.total ?? 0);
  protected readonly pageCount = computed(() => Math.max(1, Math.ceil(this.total() / PAGE_SIZE)));
  protected readonly pageIndex = computed(() => Math.floor(this.offset() / PAGE_SIZE) + 1);
  protected readonly kpis = computed(() => {
    const s = this.summary.hasValue() ? this.summary.value() : null;
    return [
      { key: 'TOTAL', value: s?.total, icon: 'list', tone: 'violet' },
      { key: 'NEW', value: s?.counts.new, icon: 'clock', tone: 'neutral' },
      { key: 'TO_FOLLOW', value: s?.counts.to_follow, icon: 'send', tone: 'info' },
      { key: 'ACCEPTED', value: s?.counts.accepted, icon: 'check-circle', tone: 'ok' },
      { key: 'MODIFIED', value: s?.modified_evaluated_count, icon: 'edit', tone: 'warn' },
    ] as const;
  });

  protected readonly analysis = computed(() => (this.analysisRes.hasValue() ? this.analysisRes.value() : null));
  protected readonly closed = computed(() => this.analysis()?.status === 'cloturee');
  protected readonly canClose = computed(() => canCloseAnalysis(this.analysis(), this.actor()));
  protected readonly canReopen = computed(() => canReopenAnalysis(this.analysis(), this.actor()));
  protected readonly canEdit = computed(() => !this.closed() && !!this.analysis() && canEditCategories(this.actor()));
  private readonly operatorsWire = computed(() => (this.operatorsRes.hasValue() ? this.operatorsRes.value() : null));
  protected readonly operators = computed(() => operatorOptions(this.operatorsWire()));
  protected readonly myOperatorId = computed(() => this.operatorsWire()?.my_operator_id ?? null);
  protected readonly taxonomy = computed(() => (this.taxonomyRes.hasValue() ? this.taxonomyRes.value() : null));
  protected readonly comments = computed(() => (this.commentsRes.hasValue() ? this.commentsRes.value() : []));

  /** 404: not a categorization run; 409: the run has not succeeded. Both are states, not failures. */
  protected readonly unavailable = computed(() => {
    const status = httpStatus(this.list.error());
    return status === 404 ? 'NOT_AVAILABLE' : status === 409 ? 'RUN_NOT_READY' : null;
  });
  protected readonly listError = computed(() => (this.list.error() && !this.unavailable() ? 'EVALUATIONS.LIST.ERROR' : null));

  /** Selected rows, refreshed from the current page so bulk calls carry current versions. */
  protected readonly selectedRows = computed<BulkTarget[]>(() => {
    const fresh = new Map(this.rows().map((r) => [r.row_uid, r]));
    return [...this.selection().values()].map((t) => {
      const r = fresh.get(t.row_uid);
      return r ? { row_uid: r.row_uid, version: r.version, status: r.status } : t;
    });
  });
  protected readonly selectedCount = computed(() => (this.allFiltered() ? this.total() : this.selection().size));
  protected readonly offerAll = computed(() => this.pageAllSelected() && this.total() > this.selection().size);
  protected readonly pageAllSelected = computed(
    () => this.rows().length > 0 && this.rows().every((r) => this.selection().has(r.row_uid)),
  );
  protected readonly pageSomeSelected = computed(
    () => !this.pageAllSelected() && this.rows().some((r) => this.selection().has(r.row_uid)),
  );

  // ---------- Filters & paging ----------
  protected setFilters(f: EvaluationFilters): void {
    this.clearSelection();
    this.filters.set(f);
  }

  protected goTo(pageIndex: number): void {
    this.offset.set((Math.min(Math.max(pageIndex, 1), this.pageCount()) - 1) * PAGE_SIZE);
  }

  // ---------- Selection ----------
  protected isSelected(uid: string): boolean {
    return this.selection().has(uid);
  }

  protected toggleRow(row: EvaluationRow): void {
    this.allFiltered.set(false);
    const next = new Map(this.selection());
    if (next.has(row.row_uid)) next.delete(row.row_uid);
    else next.set(row.row_uid, { row_uid: row.row_uid, version: row.version, status: row.status });
    this.selection.set(next);
  }

  protected togglePage(): void {
    this.allFiltered.set(false);
    const next = new Map(this.selection());
    const select = !this.pageAllSelected();
    for (const r of this.rows()) {
      if (select) next.set(r.row_uid, { row_uid: r.row_uid, version: r.version, status: r.status });
      else next.delete(r.row_uid);
    }
    this.selection.set(next);
  }

  protected clearSelection(): void {
    this.allFiltered.set(false);
    this.selection.set(new Map());
  }

  /** « Select the N filtered rows »: the pages are not loaded, the server job takes the filters. */
  protected selectAllFiltered(): void {
    this.allFiltered.set(true);
  }

  // ---------- Analysis panel ----------
  /** Next row of the page after the open one (« next entry »), null at the end of the page. */
  protected readonly nextUid = computed(() => {
    const rows = this.rows();
    const i = rows.findIndex((r) => r.row_uid === this.openRow());
    return i >= 0 && i + 1 < rows.length ? rows[i + 1].row_uid : null;
  });

  // ---------- Refresh after writes ----------
  protected refresh(): void {
    this.list.reload();
    this.summary.reload();
  }

  protected onBulkApplied(): void {
    this.clearSelection();
    this.dialog.set(null);
    this.refresh();
  }

  protected onPanelSaved(): void {
    this.refresh();
  }

  protected onImported(): void {
    this.dialog.set(null);
    this.refresh();
  }

  // ---------- Export ----------
  protected exportExcel(): void {
    const runId = this.runId();
    this.exporting.set(true);
    this.api.exportCategorizationEvaluations(runId, filtersToParams(this.filters(), this.myOperatorId())).subscribe({
      next: (blob) => {
        this.exporting.set(false);
        saveBlob(blob, `categorization-evaluations-${runId}.xlsx`);
      },
      error: (e) => {
        this.exporting.set(false);
        // 413: too many rows for a synchronous export, the full export handles it.
        this.toast.error(httpStatus(e) === 413 ? 'EVALUATIONS.EXPORT.TOO_LARGE' : (httpErrorDetail(e) ?? 'EVALUATIONS.EXPORT.ERROR'));
      },
    });
  }

  // ---------- Analysis closure ----------
  protected openDialog(d: 'bulk-filter' | 'import' | 'close' | 'reopen'): void {
    this.analysisError.set(null);
    this.reopenReason.set('');
    this.reopenTried.set(false);
    this.dialog.set(d);
  }

  protected closeDialog(): void {
    if (!this.analysisBusy()) this.dialog.set(null);
  }

  protected readonly reopenError = computed(() => (this.reopenTried() ? validateReopenReason(this.reopenReason()) : null));

  protected confirmClose(): void {
    this.analysisBusy.set(true);
    this.api.closeCategorizationAnalysis<AnalysisState>(this.runId()).subscribe({
      next: (a) => this.analysisDone(a, 'EVALUATIONS.ANALYSIS.CLOSED_TOAST'),
      error: (e) => this.analysisFailed(e),
    });
  }

  protected confirmReopen(): void {
    this.reopenTried.set(true);
    if (validateReopenReason(this.reopenReason())) return;
    this.analysisBusy.set(true);
    this.api.reopenCategorizationAnalysis<AnalysisState>(this.runId(), this.reopenReason().trim()).subscribe({
      next: (a) => this.analysisDone(a, 'EVALUATIONS.ANALYSIS.REOPENED_TOAST'),
      error: (e) => this.analysisFailed(e),
    });
  }

  private analysisDone(a: AnalysisState, toast: string): void {
    this.analysisBusy.set(false);
    this.analysisRes.set(a);
    this.dialog.set(null);
    this.toast.success(toast);
  }

  private analysisFailed(e: unknown): void {
    this.analysisBusy.set(false);
    // 409: someone else closed or reopened it meanwhile; show the current state.
    if (httpStatus(e) === 409) this.analysisRes.reload();
    this.analysisError.set(
      httpStatus(e) === 409 ? 'EVALUATIONS.ANALYSIS.CONFLICT' : (httpErrorDetail(e) ?? 'COMMON.SAVE_ERROR'),
    );
  }

  // ---------- Display helpers ----------
  protected pair(macro: string | null | undefined, submacro: string | null | undefined): string {
    return [macro, submacro].filter(Boolean).join(' › ') || '—';
  }

  protected origin(row: EvaluationRow): string | null {
    return originOf(row.macro_origin);
  }
}
