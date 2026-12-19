import { HttpErrorResponse } from '@angular/common/http';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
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
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { Subscription } from 'rxjs';
import { saveBlob } from '../../../core/api';
import { fmtDate, fmtNumber } from '../../../core/format';
import { JudgedRow } from '../../../core/models';
import { ToastService } from '../../../core/toast.service';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { StatusBadgeComponent } from '../../../shared/status-badge.component';
import { isJudgeable, rowKey } from '../../disposition/judgeable';
import { BatchJudgeDialog } from './batch-judge-dialog';
import { ColumnFilter } from './column-filter';
import { ColumnPicker } from './column-picker';
import {
  CONFIDENCE_COLUMNS,
  COUNT_ONLY,
  DEFAULT_PAGE_SIZE,
  ExplorerColumn,
  ExplorerFilter,
  ExplorerPage,
  ExplorerRow,
  ExplorerScope,
  ExplorerSort,
  MONO_COLUMNS,
  Overrides,
  PAGE_SIZES,
  QueryParams,
  TAG_COLUMNS,
  bandsOf,
  columnLabel,
  confidenceRatio,
  displayColumns,
  filterOf,
  groupsOf,
  isFilterable,
  readOverrides,
  requestedColumns,
  sameColumns,
  scopeParams,
  setVisibility,
  summarize,
  valueLabel,
  withFilter,
  writeOverrides,
} from './explorer.model';
import { RowsExplorerApi } from './rows-explorer.service';

export type RowStatusFilter = '' | 'ko' | 'pending' | 'ok';
type Popover = { kind: 'filter'; column: ExplorerColumn } | { kind: 'columns' };
interface Batch {
  count: number;
  total: number;
  scope: ExplorerScope;
  chips: string[];
}

const SKELETON_ROWS = Array.from({ length: 9 }, (_, i) => i);
const SKELETON_COLS = Array.from({ length: 9 }, (_, i) => i);
const POP_MARGIN = 12;

/**
 * Lines of a run: every column of the judged result, the control verdict and the categorization first,
 * filtered, sorted and paged by the back (a manual-entries run holds close to 200 000 rows), plus
 * actions on the whole filtered batch (CSV export, one judgement for every row still to judge).
 */
@Component({
  selector: 'hermes-rows-explorer',
  imports: [TranslatePipe, ...FORMAT_PIPES, IconComponent, StatusBadgeComponent, ColumnFilter, ColumnPicker, BatchJudgeDialog],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[class.read-only]': 'readOnly()' },
  templateUrl: './rows-explorer.html',
  styleUrl: './rows-explorer.scss',
})
export class RowsExplorer {
  private readonly api = inject(RowsExplorerApi);
  private readonly toast = inject(ToastService);
  private readonly translate = inject(TranslateService);

  readonly runId = input.required<string>();
  /** Incremented by the host to show KO rows and open the first unjudged one. */
  readonly focusKo = input(0);
  /** Set by the host to show the KO rows of one rule (no row is opened). */
  readonly focusRule = input('');
  /** Rows that are read, never judged (enrichment phase of a fused run): no selection, no batch, no row opening. */
  readonly readOnly = input(false);

  readonly judgeRow = output<JudgedRow>();
  readonly bulkJudge = output<JudgedRow[]>();
  /** A batch judgement was recorded: the host refreshes what depends on dispositions. */
  readonly batchJudged = output<void>();

  protected readonly statuses: RowStatusFilter[] = ['', 'ko', 'pending', 'ok'];
  protected readonly pageSizes = PAGE_SIZES;
  protected readonly skeletonRows = SKELETON_ROWS;
  protected readonly skeletonCols = SKELETON_COLS;

  // ---- query state ----
  protected readonly status = linkedSignal<RowStatusFilter>(() => (this.focusKo() > 0 || this.focusRule() ? 'ko' : ''));
  protected readonly filters = linkedSignal<ExplorerFilter[]>(() => {
    this.focusKo();
    const rule = this.focusRule();
    return rule ? [{ column: 'control_rule', op: 'in', values: [rule] }] : [];
  });
  protected readonly sort = signal<ExplorerSort | null>(null);
  protected readonly pageSize = signal<number>(DEFAULT_PAGE_SIZE);
  protected readonly pageIndex = linkedSignal(() => (this.focusKo(), this.focusRule(), this.runId(), 0));
  protected readonly overrides = signal<Overrides>({});
  protected readonly scope = computed<ExplorerScope>(() => ({ status: this.status(), filters: this.filters() }));
  private prefsFor: string | null = null;

  // ---- loaded page ----
  protected readonly page = signal<ExplorerPage | null>(null);
  protected readonly loading = signal(false);
  protected readonly error = signal<string | null>(null);
  private readonly reloadTick = signal(0);
  private sub?: Subscription;
  private lastKey: string | null = null;
  private focusHandled = 0;

  protected readonly catalog = computed(() => this.page()?.columns ?? []);
  protected readonly pinned = computed(() => this.page()?.identity_columns[0] ?? null);
  protected readonly shown = computed(() => {
    const p = this.page();
    return p ? displayColumns(p.columns, p.selected, this.pinned()) : [];
  });
  protected readonly bands = computed(() => bandsOf(this.shown(), this.pinned()));
  protected readonly groups = computed(() => groupsOf(this.catalog(), this.overrides()));
  private readonly requested = computed(() =>
    this.catalog().length ? requestedColumns(this.catalog(), this.overrides(), this.pinned()) : null,
  );
  protected readonly shownCount = computed(() => this.requested()?.length ?? this.shown().length);
  protected readonly rows = computed(() => this.page()?.rows ?? []);
  protected readonly total = computed(() => this.page()?.total ?? 0);
  protected readonly totalAll = computed(() => this.page()?.total_all ?? 0);
  protected readonly narrowed = computed(() => !!this.status() || this.filters().length > 0);
  protected readonly pageCount = computed(() => Math.max(1, Math.ceil(this.total() / this.pageSize())));
  protected readonly rangeStart = computed(() => (this.total() ? this.pageIndex() * this.pageSize() + 1 : 0));
  protected readonly rangeEnd = computed(() => Math.min(this.total(), (this.pageIndex() + 1) * this.pageSize()));

  // ---- selection (rows of the page, judged in the side panel) ----
  protected readonly selection = signal(new Map<string, JudgedRow>());
  protected readonly pageJudgeable = computed(() => this.rows().filter(isJudgeable));
  protected readonly allPageSelected = computed(
    () => this.pageJudgeable().length > 0 && this.pageJudgeable().every((r) => this.selection().has(rowKey(r))),
  );
  protected readonly somePageSelected = computed(
    () => !this.allPageSelected() && this.pageJudgeable().some((r) => this.selection().has(rowKey(r))),
  );

  // ---- popover (column filter, column picker) ----
  protected readonly pop = signal<Popover | null>(null);
  private readonly popEl = viewChild<ElementRef<HTMLElement>>('popover');
  private anchor: HTMLElement | null = null;
  private closedAnchor: HTMLElement | null = null;
  private closedAt = 0;

  // ---- batch actions ----
  protected readonly exporting = signal(false);
  protected readonly counting = signal(false);
  protected readonly batch = signal<Batch | null>(null);

  protected readonly judgeable = isJudgeable;

  constructor() {
    effect(() => {
      const controlId = this.page()?.control_id;
      if (!controlId || controlId === this.prefsFor) return;
      this.prefsFor = controlId;
      untracked(() => this.overrides.set(readOverrides(controlId)));
    });
    effect(() => {
      const overrides = this.overrides();
      if (this.prefsFor) writeOverrides(this.prefsFor, overrides);
    });
    effect(() => {
      const runId = this.runId();
      const sort = this.sort();
      const params: QueryParams = {
        ...scopeParams(this.scope()),
        sort: sort?.column ?? null,
        desc: sort?.desc ? true : null,
        limit: this.pageSize(),
        offset: this.pageIndex() * this.pageSize(),
      };
      const columns = this.requested();
      const tick = this.reloadTick();
      untracked(() => this.fetch(runId, params, columns, tick));
    });
    inject(DestroyRef).onDestroy(() => this.sub?.unsubscribe());
  }

  reload(): void {
    this.reloadTick.update((n) => n + 1);
  }

  clearSelection(): void {
    this.selection.set(new Map());
  }

  private fetch(runId: string, params: QueryParams, requested: string[] | null, tick: number): void {
    const current = this.page();
    // A catalogue from another run would name columns this run may not have.
    const columns = current?.run_id === runId ? requested : null;
    const key = JSON.stringify([runId, params, tick]);
    if (key === this.lastKey && (columns === null || sameColumns(columns, current?.selected ?? null))) return;
    this.lastKey = key;
    this.sub?.unsubscribe();
    this.loading.set(true);
    this.error.set(null);
    this.sub = this.api.page(runId, { ...params, columns: columns ? JSON.stringify(columns) : null }).subscribe({
      next: (p) => {
        this.page.set(p);
        this.loading.set(false);
        this.openFocusedRow(p);
      },
      error: (e: HttpErrorResponse) => {
        this.loading.set(false);
        this.lastKey = null;
        this.error.set(
          e.status === 422 && typeof e.error?.detail === 'string' ? e.error.detail : 'EXECUTIONS.GRID.LOAD_ERROR',
        );
      },
    });
  }

  private openFocusedRow(p: ExplorerPage): void {
    if (this.focusKo() <= this.focusHandled) return;
    this.focusHandled = this.focusKo();
    const first = p.rows.find(isJudgeable);
    if (first) this.openRow(first);
  }

  /** Opens a row for its judgement; a read-only table opens nothing. */
  protected openRow(row: JudgedRow): void {
    if (!this.readOnly()) this.judgeRow.emit(row);
  }

  // ---- labels ----
  private t = (key: string, params?: Record<string, unknown>): string => this.translate.instant(key, params) as string;

  protected label(name: string): string {
    return columnLabel(name, this.t);
  }

  private columnOf(name: string): ExplorerColumn | undefined {
    return this.catalog().find((c) => c.name === name);
  }

  protected chipLabel(f: ExplorerFilter): string {
    return this.label(f.column);
  }

  protected chipText(f: ExplorerFilter): string {
    const kind = this.columnOf(f.column)?.kind ?? 'text';
    const s = summarize(f);
    const lang = this.translate.getCurrentLang() ?? 'fr';
    const bound = (v: number | string | null) =>
      v === null ? '' : kind === 'date' ? fmtDate(String(v), lang) : typeof v === 'number' ? fmtNumber(v, lang) : String(v);
    switch (s.kind) {
      case 'values': {
        const list = s.values.map((v) => valueLabel(kind, v, this.t)).join(', ');
        const more = s.more ? ` ${this.t('EXECUTIONS.EXPLORER.CHIP_MORE', { count: s.more })}` : '';
        return s.negated ? this.t('EXECUTIONS.EXPLORER.CHIP_NOT', { values: list + more }) : list + more;
      }
      case 'contains':
        return this.t('EXECUTIONS.EXPLORER.CHIP_CONTAINS', { value: s.value });
      case 'range':
        if (s.min !== null && s.max !== null)
          return this.t('EXECUTIONS.EXPLORER.CHIP_BETWEEN', { min: bound(s.min), max: bound(s.max) });
        return s.min !== null
          ? this.t('EXECUTIONS.EXPLORER.CHIP_MIN', { min: bound(s.min) })
          : this.t('EXECUTIONS.EXPLORER.CHIP_MAX', { max: bound(s.max) });
      case 'empty':
        return this.t('EXECUTIONS.EXPLORER.CHIP_EMPTY');
      default:
        return this.t('EXECUTIONS.EXPLORER.CHIP_NOT_EMPTY');
    }
  }

  // ---- query changes ----
  protected setStatus(s: RowStatusFilter): void {
    this.status.set(s);
    this.pageIndex.set(0);
  }

  protected applyFilter(column: string, filter: ExplorerFilter | null): void {
    this.filters.update((list) => withFilter(list, column, filter));
    this.pageIndex.set(0);
    this.closePop();
  }

  protected clearFilters(): void {
    this.filters.set([]);
    this.status.set('');
    this.pageIndex.set(0);
  }

  protected hasFilter(column: string): boolean {
    return !!filterOf(this.filters(), column);
  }

  protected filterOf(column: string): ExplorerFilter | null {
    return filterOf(this.filters(), column);
  }

  protected toggleSort(column: string): void {
    this.sort.update((s) => (s?.column !== column ? { column, desc: false } : !s.desc ? { column, desc: true } : null));
    this.pageIndex.set(0);
  }

  protected ariaSort(column: string): string {
    const s = this.sort();
    return s?.column !== column ? 'none' : s.desc ? 'descending' : 'ascending';
  }

  protected setPageSize(size: number): void {
    this.pageSize.set(size);
    this.pageIndex.set(0);
  }

  protected goTo(index: number): void {
    this.pageIndex.set(Math.min(Math.max(0, index), this.pageCount() - 1));
  }

  protected setOverrides(o: Overrides): void {
    this.overrides.set(o);
  }

  protected toggleGroup(columns: ExplorerColumn[], shown: number): void {
    this.overrides.update((o) => setVisibility(o, columns.filter((c) => c.name !== this.pinned()), shown === 0));
  }

  protected isFilterable = isFilterable;

  // ---- cells ----
  protected cellClass(c: ExplorerColumn, index: number): string {
    const classes = [`k-${c.kind}`];
    if (index === 0 && c.name === this.pinned()) classes.push('key');
    if (MONO_COLUMNS.has(c.name)) classes.push('mono');
    if (index > 0 && this.shown()[index - 1]?.group !== c.group) classes.push('group-start');
    return classes.join(' ');
  }

  protected isConfidence(c: ExplorerColumn): boolean {
    return CONFIDENCE_COLUMNS.has(c.name);
  }

  protected isTag(c: ExplorerColumn): boolean {
    return TAG_COLUMNS.has(c.name);
  }

  protected confidence(value: unknown): number | null {
    return confidenceRatio(value);
  }

  protected pct(ratio: number): number {
    return Math.round(ratio * 100);
  }

  protected text(value: unknown): string {
    return value === null || value === undefined || value === '' ? '' : String(value);
  }

  protected judgmentChip(j: string): string {
    return j === 'accepted' ? 'chip-ok' : j === 'rejected' ? 'chip-ko' : 'chip-warn';
  }

  protected value(r: ExplorerRow, c: ExplorerColumn): unknown {
    return r.values[c.name];
  }

  protected asNumber(value: unknown): number | null {
    return typeof value === 'number' ? value : null;
  }

  // ---- selection ----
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

  // ---- popover ----
  protected openFilter(column: ExplorerColumn, event: Event): void {
    this.openPop({ kind: 'filter', column }, event.currentTarget as HTMLElement);
  }

  /** A chip reopens its column's filter, even for a column hidden from the table. */
  protected openChip(f: ExplorerFilter, event: Event): void {
    const column = this.columnOf(f.column) ?? { name: f.column, group: 'other', kind: 'text', default_visible: false };
    this.openPop({ kind: 'filter', column }, event.currentTarget as HTMLElement);
  }

  protected openColumns(event: Event): void {
    this.openPop({ kind: 'columns' }, event.currentTarget as HTMLElement);
  }

  private openPop(state: Popover, anchor: HTMLElement): void {
    const el = this.popEl()?.nativeElement;
    if (!el) return;
    // The same button pressed while its popover was open: light dismiss already closed it.
    if (anchor === this.closedAnchor && performance.now() - this.closedAt < 300) return;
    this.anchor = anchor;
    this.pop.set(state);
    if (!el.matches(':popover-open')) el.showPopover();
    requestAnimationFrame(() => this.place());
  }

  /**
   * Under its button, left edges aligned, kept inside the window. Above it when only that side has room;
   * when neither has, on the roomier side, shortened (it scrolls inside): it never covers its own button.
   */
  private place(): void {
    const el = this.popEl()?.nativeElement;
    const anchor = this.anchor;
    if (!el || !anchor || !el.matches(':popover-open')) return;
    el.style.maxHeight = '';
    const r = anchor.getBoundingClientRect();
    const w = el.offsetWidth;
    const h = el.offsetHeight;
    const below = window.innerHeight - r.bottom - 6 - POP_MARGIN;
    const above = r.top - 6 - POP_MARGIN;
    const under = h <= below || (h > above && below >= above);
    if (h > (under ? below : above)) el.style.maxHeight = `${Math.max(160, under ? below : above)}px`;
    const height = Math.min(h, under ? below : above);
    const left = Math.min(Math.max(POP_MARGIN, r.left - 8), window.innerWidth - w - POP_MARGIN);
    el.style.left = `${Math.max(POP_MARGIN, left)}px`;
    el.style.top = `${under ? r.bottom + 6 : Math.max(POP_MARGIN, r.top - 6 - height)}px`;
  }

  protected onPopToggle(event: Event): void {
    if ((event as ToggleEvent).newState !== 'closed') return;
    this.closedAnchor = this.anchor;
    this.closedAt = performance.now();
    this.pop.set(null);
    this.anchor?.focus({ preventScroll: true });
    this.anchor = null;
  }

  protected closePop(): void {
    const el = this.popEl()?.nativeElement;
    if (el?.matches(':popover-open')) el.hidePopover();
  }

  // ---- batch actions ----
  protected exportCsv(): void {
    const p = this.page();
    if (!p || this.exporting()) return;
    const sort = this.sort();
    this.exporting.set(true);
    this.api
      .exportCsv(this.runId(), {
        ...scopeParams(this.scope()),
        sort: sort?.column ?? null,
        desc: sort?.desc ? true : null,
        columns: JSON.stringify(this.requested() ?? p.selected),
      })
      .subscribe({
        next: (blob) => {
          this.exporting.set(false);
          saveBlob(blob, `${p.control_id}_${p.run_id}_lignes.csv`);
          this.toast.success('EXECUTIONS.EXPLORER.EXPORTED', { count: fmtNumber(this.total(), this.translate.getCurrentLang() ?? 'fr') });
        },
        error: () => {
          this.exporting.set(false);
          this.toast.error('EXECUTIONS.EXPLORER.EXPORT_ERROR');
        },
      });
  }

  protected startBatch(): void {
    if (this.counting()) return;
    const scope = this.scope();
    const chips = scope.filters.map((f) => `${this.chipLabel(f)} : ${this.chipText(f)}`);
    const total = this.total();
    this.counting.set(true);
    this.api.page(this.runId(), { ...scopeParams(scope), ...COUNT_ONLY, judgeable: true }).subscribe({
      next: (p) => {
        this.counting.set(false);
        if (!p.total) this.toast.show('EXECUTIONS.EXPLORER.NOTHING_TO_JUDGE');
        else this.batch.set({ count: p.total, total, scope, chips });
      },
      error: () => {
        this.counting.set(false);
        this.toast.error('EXECUTIONS.EXPLORER.COUNT_ERROR');
      },
    });
  }

  protected onBatchDone(): void {
    this.batch.set(null);
    this.clearSelection();
    this.reload();
    this.batchJudged.emit();
  }
}
