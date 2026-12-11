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
} from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { Subscription } from 'rxjs';
import { Api } from '../../../core/api';
import { JudgedRow, RowsPage } from '../../../core/models';
import { ToastService } from '../../../core/toast.service';
import { AuthService } from '../../../services/auth.service';
import { EmptyStateComponent } from '../../../shared/empty-state.component';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { SpinnerComponent } from '../../../shared/spinner.component';
import { StatusBadgeComponent } from '../../../shared/status-badge.component';
import { TopScrollDirective } from '../../../shared/top-scroll.directive';
import { isJudgeable, rowKey } from '../../disposition/judgeable';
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

export const PAGE_SIZE = 200;
export const EVAL_PAGE_SIZE = 100;
export type RowStatusFilter = '' | 'ko' | 'pending' | 'ok';
export type SortKey = string; // 'status' | 'rule' | 'detail' | 'disposition' | `id:${column}`
type EvalQuery = Record<string, string | number | boolean | null | readonly string[]>;
type RowsQuery = { status: string | null; rule_name: string | null; limit: number; offset: number };
type Query = { evaluation: true; params: EvalQuery } | { evaluation: false; params: RowsQuery };
export interface SortState {
  key: SortKey;
  dir: 1 | -1;
}

function sortValue(row: JudgedRow, key: SortKey): unknown {
  if (key.startsWith('id:')) return row.identity[key.slice(3)];
  if (key === 'status') return row.control_status;
  if (key === 'rule') return row.control_rule;
  if (key === 'detail') return row.control_detail;
  if (key === 'disposition') return row.disposition?.judgment;
  return null;
}

/** Client-side sort of the loaded page; empty values always last. */
export function sortRows(rows: JudgedRow[], sort: SortState | null): JudgedRow[] {
  if (!sort) return rows;
  return [...rows].sort((a, b) => {
    const va = sortValue(a, sort.key);
    const vb = sortValue(b, sort.key);
    const ea = va === null || va === undefined || va === '';
    const eb = vb === null || vb === undefined || vb === '';
    if (ea || eb) return ea === eb ? 0 : ea ? 1 : -1;
    const cmp =
      typeof va === 'number' && typeof vb === 'number'
        ? va - vb
        : String(va).localeCompare(String(vb), undefined, { numeric: true });
    return cmp * sort.dir;
  });
}

/** Judged rows of a run (paged server-side) or, in evaluation mode, its categorization rows. */
@Component({
  selector: 'hermes-rows-grid',
  imports: [
    NgTemplateOutlet,
    TranslatePipe,
    ...FORMAT_PIPES,
    IconComponent,
    SpinnerComponent,
    StatusBadgeComponent,
    EmptyStateComponent,
    TopScrollDirective,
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
  /** Rule names for the rule filter (from the rules summary). */
  readonly ruleNames = input<string[]>([]);
  /** Incremented by the host to show KO rows and open the first unjudged one. */
  readonly focusKo = input(0);
  /** Set by the host to show the KO rows of one rule (no row is opened). */
  readonly focusRule = input('');

  readonly judgeRow = output<JudgedRow>();
  readonly bulkJudge = output<JudgedRow[]>();
  readonly evaluateRow = output<string>();
  readonly evaluationsChanged = output<void>();

  protected readonly statuses: RowStatusFilter[] = ['', 'ko', 'pending', 'ok'];
  protected readonly origins = EVALUATION_ORIGINS;
  protected readonly decisions = GRID_DECISIONS;
  protected readonly maxDecisionRows = MAX_DECISION_ROWS;

  // ---- shared state ----
  /** Back to the first page when the host refocuses the grid or switches mode. */
  protected readonly pageIndex = linkedSignal(() => (this.focusKo(), this.focusRule(), this.evaluationMode(), 0));
  protected readonly loading = signal(false);
  protected readonly error = signal<string | null>(null);
  private readonly reloadTick = signal(0);
  private sub?: Subscription;

  // ---- judged rows ----
  protected readonly status = linkedSignal<RowStatusFilter>(() => (this.focusKo() > 0 || this.focusRule() ? 'ko' : ''));
  protected readonly rule = linkedSignal(() => (this.focusKo(), this.focusRule()));
  protected readonly page = signal<RowsPage | null>(null);
  protected readonly sort = signal<SortState | null>(null);
  protected readonly selection = signal(new Map<string, JudgedRow>());
  protected readonly rows = computed(() => sortRows(this.page()?.rows ?? [], this.sort()));
  protected readonly identityColumns = computed(() => this.page()?.identity_columns ?? []);
  private focusHandled = 0;

  // ---- evaluation mode ----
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
  protected readonly judgeable = isJudgeable;

  protected readonly pageSize = computed(() => (this.evaluationMode() ? EVAL_PAGE_SIZE : PAGE_SIZE));
  protected readonly total = computed(() =>
    this.evaluationMode() ? (this.evalPage()?.total ?? 0) : (this.page()?.total ?? 0),
  );
  protected readonly pageCount = computed(() => Math.max(1, Math.ceil(this.total() / this.pageSize())));

  protected readonly pageJudgeable = computed(() => this.rows().filter(isJudgeable));
  protected readonly allPageSelected = computed(
    () => this.pageJudgeable().length > 0 && this.pageJudgeable().every((r) => this.selection().has(rowKey(r))),
  );
  protected readonly somePageSelected = computed(
    () => !this.allPageSelected() && this.pageJudgeable().some((r) => this.selection().has(rowKey(r))),
  );
  protected readonly allEvalSelected = computed(
    () => this.evalRows().length > 0 && this.evalRows().every((r) => this.evalSelection().has(r.row_uid)),
  );

  constructor() {
    effect(() => {
      const runId = this.runId();
      const query: Query = this.evaluationMode()
        ? {
            evaluation: true,
            params: {
              origins: this.originFilter(),
              operator_id: this.operatorFilter() || null,
              my_lines: this.myLines() || null,
              categories_modified: this.modifiedOnly() || null,
              limit: EVAL_PAGE_SIZE,
              offset: this.pageIndex() * EVAL_PAGE_SIZE,
            },
          }
        : {
            evaluation: false,
            params: {
              status: this.status() || null,
              rule_name: this.rule() || null,
              limit: PAGE_SIZE,
              offset: this.pageIndex() * PAGE_SIZE,
            },
          };
      this.reloadTick();
      untracked(() => this.fetch(runId, query));
    });
    effect(() => {
      if (!this.evaluationMode()) return;
      const runId = this.runId();
      untracked(() => this.loadEvaluationContext(runId));
    });
    inject(DestroyRef).onDestroy(() => this.sub?.unsubscribe());
  }

  reload(): void {
    this.reloadTick.update((n) => n + 1);
  }

  clearSelection(): void {
    this.selection.set(new Map());
    this.evalSelection.set(new Set());
  }

  private fetch(runId: string, query: Query): void {
    this.sub?.unsubscribe();
    this.loading.set(true);
    this.error.set(null);
    const done = () => this.loading.set(false);
    const fail = (e: HttpErrorResponse) => {
      done();
      this.error.set(
        query.evaluation && e.status === 404 ? 'EXECUTIONS.GRID.EVAL_UNAVAILABLE' : 'EXECUTIONS.GRID.LOAD_ERROR',
      );
    };
    if (query.evaluation) {
      this.sub = this.api.listCategorizationProcessedRows<ProcessedRowsPage>(runId, query.params).subscribe({
        next: (p) => {
          this.evalPage.set(p);
          done();
        },
        error: fail,
      });
      return;
    }
    this.sub = this.api.listRows(runId, query.params).subscribe({
      next: (p) => {
        this.page.set(p);
        done();
        this.openFocusedRow(p);
      },
      error: fail,
    });
  }

  private openFocusedRow(p: RowsPage): void {
    if (this.focusKo() <= this.focusHandled) return;
    this.focusHandled = this.focusKo();
    const first = p.rows.find(isJudgeable);
    if (first) this.judgeRow.emit(first);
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
  protected setStatus(s: RowStatusFilter): void {
    this.status.set(s);
    this.pageIndex.set(0);
  }
  protected setRule(r: string): void {
    this.rule.set(r);
    this.pageIndex.set(0);
  }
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
  protected toggleSort(key: SortKey): void {
    this.sort.update((s) => (s?.key !== key ? { key, dir: 1 } : s.dir === 1 ? { key, dir: -1 } : null));
  }
  protected ariaSort(key: SortKey): string {
    const s = this.sort();
    return s?.key !== key ? 'none' : s.dir === 1 ? 'ascending' : 'descending';
  }

  // ---- judged-row selection ----
  protected isSelected(r: JudgedRow): boolean {
    return this.selection().has(rowKey(r));
  }
  protected toggleRow(r: JudgedRow): void {
    this.selection.update((m) => {
      const next = new Map(m);
      if (next.has(rowKey(r))) next.delete(rowKey(r));
      else next.set(rowKey(r), r);
      return next;
    });
  }
  protected togglePage(): void {
    const select = !this.allPageSelected();
    this.selection.update((m) => {
      const next = new Map(m);
      for (const r of this.pageJudgeable()) {
        if (select) next.set(rowKey(r), r);
        else next.delete(rowKey(r));
      }
      return next;
    });
  }
  protected judgeSelection(): void {
    this.bulkJudge.emit([...this.selection().values()]);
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

  protected judgmentChip(j: string): string {
    return j === 'accepted' ? 'chip-ok' : j === 'rejected' ? 'chip-ko' : 'chip-warn';
  }
}
