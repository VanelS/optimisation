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
  signal,
  untracked,
} from '@angular/core';
import { takeUntilDestroyed, toObservable, toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, ParamMap } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { catchError, filter, map, of, switchMap, tap } from 'rxjs';
import { Api, saveBlob } from '../../../core/api';
import { PageContextService } from '../../../core/page-context.service';
import { ToastService } from '../../../core/toast.service';
import { UrlStateService } from '../../../services/url-state.service';
import { EmptyStateComponent } from '../../../shared/empty-state.component';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { SpinnerComponent } from '../../../shared/spinner.component';
import { TopScrollDirective } from '../../../shared/top-scroll.directive';
import { ruleCauses } from './rule-causes';
import {
  SSColumnMeta,
  SSDataPage,
  SSFamilyMeta,
  SSResultsMeta,
  SSRow,
  SSRowDiagnostic,
  SSRuleDiag,
  SSStatus,
} from './section-setting.models';

const PAGE_SIZE = 50;
const DEBOUNCE_MS = 300;
const STATUSES = ['', 'KO', 'PENDING', 'OK'] as const;

type Sort = { col: string; dir: 'asc' | 'desc' };

/** Results of a section_setting run: summary, the control families, then the server-paginated detail (search, filters, sort, rule diagnostics). */
@Component({
  selector: 'hermes-section-setting-results',
  imports: [
    NgTemplateOutlet,
    TranslatePipe,
    IconComponent,
    EmptyStateComponent,
    SpinnerComponent,
    TopScrollDirective,
    ...FORMAT_PIPES,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './section-setting-results.html',
  styleUrl: './section-setting-results.scss',
})
export class SectionSettingResults {
  readonly runId = input.required<string>();

  private readonly api = inject(Api);
  private readonly translate = inject(TranslateService);
  private readonly toast = inject(ToastService);
  private readonly route = inject(ActivatedRoute);
  private readonly urlState = inject(UrlStateService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly urlParams = toSignal(this.route.queryParamMap, { initialValue: this.route.snapshot.queryParamMap });
  protected readonly pageSize = PAGE_SIZE;
  protected readonly statuses = STATUSES;

  protected readonly meta = signal<SSResultsMeta | null>(null);
  protected readonly metaLoading = signal(true);
  protected readonly metaError = signal(false);
  protected readonly metaDetail = signal<string | null>(null);

  protected readonly groupKey = signal('');
  protected readonly viewKey = signal('');
  protected readonly searchText = signal('');
  protected readonly filterText = signal<Partial<Record<string, string>>>({});
  private readonly search = signal('');
  private readonly filters = signal<Record<string, string>>({});
  /** Filters and search keep only the cells equal to the term, instead of those containing it. */
  protected readonly exact = signal(false);
  private readonly sortOverride = signal<Sort | null>(null);
  protected readonly offset = signal(0);
  private readonly reloadTick = signal(0);

  protected readonly page = signal<SSDataPage | null>(null);
  protected readonly dataLoading = signal(false);
  protected readonly dataError = signal(false);
  protected readonly dataDetail = signal<string | null>(null);
  protected readonly expanded = signal<ReadonlySet<number>>(new Set());
  /** Rule ids: keep the sections where at least one of them is KO. */
  protected readonly koRules = signal<readonly string[]>([]);
  /** Selected section codes; `allFiltered` selects every row matching the filters, across pages. */
  protected readonly selected = signal<ReadonlySet<string>>(new Set());
  protected readonly allFiltered = signal(false);
  protected readonly exporting = signal(false);

  protected readonly group = computed(() => this.meta()?.groups.find((g) => g.key === this.groupKey()) ?? null);
  protected readonly view = computed(
    () => this.meta()?.groups.flatMap((g) => g.views).find((v) => v.key === this.viewKey()) ?? null,
  );
  protected readonly sort = computed<Sort | null>(() => {
    const v = this.view();
    const def = v?.default_sort_column ? { col: v.default_sort_column, dir: v.default_sort_direction } : null;
    return this.sortOverride() ?? def;
  });
  protected readonly families = computed(() => this.meta()?.families ?? []);
  protected readonly family = computed(() => this.families().find((f) => f.view_key === this.viewKey()) ?? null);
  /** The historical views, kept reachable behind a collapsed block. */
  protected readonly rawGroups = computed(() => (this.meta()?.groups ?? []).filter((g) => g.key !== 'families'));
  /** Frozen columns first: the result, then the pinned identifier. */
  protected readonly columns = computed(() => {
    const pinned = this.view()?.pinned_column;
    const rank = (c: SSColumnMeta) => (c.kind === 'result' ? 0 : c.name === pinned ? 1 : 2);
    return [...(this.view()?.columns ?? [])].sort((a, b) => rank(a) - rank(b));
  });
  protected readonly hasComputed = computed(() => this.columns().some((c) => c.kind === 'computed'));
  protected readonly hasFilters = computed(
    () => !!this.search() || Object.keys(this.filters()).length > 0 || this.koRules().length > 0,
  );
  private readonly resultCol = computed(() => this.view()?.columns.find((c) => c.kind === 'result')?.name ?? null);
  /** The result filter of a family view ('' = all). */
  protected readonly status = computed(() => {
    const col = this.resultCol();
    const value = col ? (this.filters()[col] ?? '') : '';
    return (STATUSES as readonly string[]).includes(value) ? value : '';
  });
  protected readonly selectable = computed(() => !!this.family() && !!this.page()?.pinned_column);
  protected readonly pageSelected = computed(() => {
    const rows = this.page()?.rows ?? [];
    return rows.length > 0 && rows.every((r) => this.isSelected(r));
  });
  protected readonly selectedCount = computed(() => (this.allFiltered() ? (this.page()?.total ?? 0) : this.selected().size));
  protected readonly pager = computed(() => {
    const p = this.page();
    if (!p) return null;
    return {
      from: p.total ? p.offset + 1 : 0,
      to: p.offset + p.rows.length,
      total: p.total,
      page: Math.floor(p.offset / PAGE_SIZE) + 1,
      pages: Math.max(1, Math.ceil(p.total / PAGE_SIZE)),
    };
  });

  private readonly query = computed(() => ({
    runId: this.runId(),
    view: this.viewKey(),
    search: this.search(),
    filters: this.filters(),
    koRules: this.koRules().join(','),
    exact: this.exact(),
    sort: this.sortOverride(),
    offset: this.offset(),
    tick: this.reloadTick(),
  }));
  private timer?: ReturnType<typeof setTimeout>;

  constructor() {
    toObservable(this.runId)
      .pipe(
        tap(() => {
          this.metaLoading.set(true);
          this.metaError.set(false);
          this.viewKey.set('');
          this.page.set(null);
        }),
        switchMap((id) =>
          this.api.getSectionSettingMeta<SSResultsMeta>(id).pipe(
            map((meta) => ({ meta, err: null })),
            catchError((err: HttpErrorResponse) => of({ meta: null, err })),
          ),
        ),
        takeUntilDestroyed(),
      )
      .subscribe(({ meta, err }) => {
        this.metaLoading.set(false);
        this.meta.set(meta);
        if (!meta) {
          this.metaError.set(true);
          this.metaDetail.set(detailOf(err));
          return;
        }
        this.applyUrl(this.urlParams(), meta);
      });

    // The view and its filters live in the URL: a link reopens the same rows, and another
    // component (the assistant) can set them by navigating.
    effect(() => {
      const params = this.urlParams();
      const meta = this.meta();
      if (meta) untracked(() => this.applyUrl(params, meta));
    });
    effect(() => {
      const meta = this.meta();
      const view = this.viewKey();
      if (!meta || !view) return;
      const next = {
        ssView: view === meta.default_view ? null : view,
        ssStatus: this.status() || null,
        ssRules: this.koRules().join(',') || null,
        ssQ: this.search() || null,
      };
      const current = untracked(this.urlParams);
      if (Object.entries(next).some(([k, v]) => current.get(k) !== v)) this.urlState.setParams(this.route, next);
    });

    toObservable(this.query)
      .pipe(
        filter((q) => !!q.view),
        tap(() => {
          this.dataLoading.set(true);
          this.dataError.set(false);
        }),
        switchMap((q) =>
          this.api
            .getSectionSettingData<SSDataPage>(q.runId, q.view, {
              limit: PAGE_SIZE,
              offset: q.offset,
              search: q.search || undefined,
              sort: q.sort?.col,
              direction: q.sort?.dir,
              filters: Object.keys(q.filters).length ? JSON.stringify(q.filters) : undefined,
              ko_rules: q.koRules || undefined,
              exact: q.exact || undefined,
            })
            .pipe(
              map((page) => ({ page, err: null })),
              catchError((err: HttpErrorResponse) => of({ page: null, err })),
            ),
        ),
        takeUntilDestroyed(),
      )
      .subscribe(({ page, err }) => {
        this.dataLoading.set(false);
        this.expanded.set(new Set());
        if (page) this.page.set(page);
        else {
          this.dataError.set(true);
          this.dataDetail.set(detailOf(err));
        }
      });

    // What the assistant may read about this screen: the open control, its filters, the
    // selection, and the full diagnostic of the rows the user has expanded.
    const pageContext = inject(PageContextService);
    effect(() => {
      const view = this.view();
      const page = this.page();
      pageContext.set(
        'results',
        view && page
          ? {
              run_id: this.runId(),
              view: view.label,
              control: this.family()?.label ?? null,
              status_filter: this.status() || 'all',
              failing_rule_filter: this.koRules(),
              search: this.search() || null,
              column_filters: this.filters(),
              exact_match: this.exact(),
              rows_matching: page.total,
              sections_on_page: page.rows.map((r) => this.keyOf(r)).filter(Boolean),
              selected_count: this.selectedCount(),
              selected_sections: this.allFiltered() ? 'all rows matching the filters' : [...this.selected()].slice(0, 200),
              expanded_sections: [...this.expanded()].map((i) => page.rows[i] && this.diagnostic(page.rows[i])).filter(Boolean),
            }
          : null,
      );
    });

    this.destroyRef.onDestroy(() => {
      clearTimeout(this.timer);
      pageContext.set('results', null);
    });
  }

  private applyUrl(params: ParamMap, meta: SSResultsMeta): void {
    const views = meta.groups.flatMap((g) => g.views);
    const target =
      views.find((v) => v.key === params.get('ssView')) ?? views.find((v) => v.key === meta.default_view) ?? views[0];
    if (!target) return;
    if (target.key !== this.viewKey()) {
      this.groupKey.set(target.group);
      this.selectView(target.key);
    }
    const status = params.get('ssStatus') ?? '';
    if (status !== this.status() && (STATUSES as readonly string[]).includes(status)) this.setStatus(status);
    const rules = (params.get('ssRules') ?? '').split(',').filter(Boolean);
    if (rules.join(',') !== this.koRules().join(',')) this.setKoRules(rules);
    const q = params.get('ssQ') ?? '';
    if (q !== this.search()) {
      clearTimeout(this.timer);
      this.searchText.set(q);
      this.search.set(q);
      this.resetPaging();
    }
  }

  protected selectGroup(key: string): void {
    const g = this.meta()?.groups.find((x) => x.key === key);
    if (!g || key === this.groupKey()) return;
    this.groupKey.set(key);
    this.selectView(g.views[0].key);
  }

  /** Opens a family's detail rows, optionally narrowed to one result (e.g. its KO rows). */
  protected openFamily(f: SSFamilyMeta, status?: string): void {
    this.groupKey.set('families');
    this.selectView(f.view_key);
    if (status) this.setStatus(status);
  }

  protected setStatus(status: string): void {
    const col = this.resultCol();
    if (!col) return;
    const next = { ...this.filterText() };
    if (status) next[col] = status;
    else delete next[col];
    this.filterText.set(next);
    this.applyFilters();
  }

  protected toggleRule(id: string): void {
    const rules = this.koRules();
    this.setKoRules(rules.includes(id) ? rules.filter((r) => r !== id) : [...rules, id]);
  }
  private setKoRules(rules: readonly string[]): void {
    this.koRules.set(rules);
    this.resetPaging();
  }
  /** A new set of rows: back to the first page, and the selection no longer describes what is shown. */
  private resetPaging(): void {
    this.offset.set(0);
    this.clearSelection();
  }

  protected selectView(key: string): void {
    this.viewKey.set(key);
    this.filterText.set({});
    this.filters.set({});
    this.koRules.set([]);
    this.sortOverride.set(null);
    this.resetPaging();
    this.page.set(null);
  }

  protected onSearch(e: Event): void {
    this.searchText.set((e.target as HTMLInputElement).value);
    this.debounce();
  }
  protected onFilter(col: string, e: Event): void {
    const value = (e.target as HTMLInputElement).value;
    this.filterText.update((f) => ({ ...f, [col]: value }));
    this.debounce();
  }
  protected setExact(on: boolean): void {
    this.exact.set(on);
    this.resetPaging();
  }
  protected clearFilters(): void {
    clearTimeout(this.timer);
    this.searchText.set('');
    this.filterText.set({});
    this.search.set('');
    this.filters.set({});
    this.koRules.set([]);
    this.resetPaging();
  }
  private debounce(): void {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.applyFilters(), DEBOUNCE_MS);
  }
  private applyFilters(): void {
    clearTimeout(this.timer);
    this.search.set(this.searchText().trim());
    this.filters.set(
      Object.fromEntries(
        Object.entries(this.filterText())
          .map(([k, v]) => [k, (v ?? '').trim()])
          .filter(([, v]) => v !== ''),
      ),
    );
    this.resetPaging();
  }

  private keyOf(row: SSRow): string {
    const pinned = this.page()?.pinned_column;
    return pinned ? String(row[pinned] ?? '') : '';
  }
  protected isSelected(row: SSRow): boolean {
    return this.allFiltered() || this.selected().has(this.keyOf(row));
  }
  protected toggleRow(row: SSRow): void {
    // Unticking one row of "all filtered" falls back to the rows of this page.
    const base = this.allFiltered() ? (this.page()?.rows ?? []).map((r) => this.keyOf(r)) : this.selected();
    const next = new Set(base);
    const key = this.keyOf(row);
    if (!next.delete(key)) next.add(key);
    this.allFiltered.set(false);
    this.selected.set(next);
  }
  protected togglePage(): void {
    const keys = (this.page()?.rows ?? []).map((r) => this.keyOf(r));
    const next = new Set(this.allFiltered() ? [] : this.selected());
    if (this.pageSelected()) keys.forEach((k) => next.delete(k));
    else keys.forEach((k) => next.add(k));
    this.allFiltered.set(false);
    this.selected.set(next);
  }
  protected clearSelection(): void {
    this.allFiltered.set(false);
    this.selected.set(new Set());
  }

  protected exportSelection(): void {
    const q = this.query();
    this.exporting.set(true);
    this.api
      .exportSectionSettingRows(q.runId, q.view, {
        search: q.search || undefined,
        sort: q.sort?.col,
        direction: q.sort?.dir,
        filters: Object.keys(q.filters).length ? JSON.stringify(q.filters) : undefined,
        ko_rules: q.koRules || undefined,
        exact: q.exact || undefined,
        keys: this.allFiltered() ? undefined : [...this.selected()].join(','),
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (blob) => {
          this.exporting.set(false);
          saveBlob(blob, `${q.view}_${q.runId}.csv`);
        },
        error: () => {
          this.exporting.set(false);
          this.toast.error('PLANNING.SS.EXPORT_ERROR');
        },
      });
  }

  protected toggleSort(col: string): void {
    const current = this.sort();
    this.sortOverride.set({ col, dir: current?.col === col && current.dir === 'asc' ? 'desc' : 'asc' });
    this.offset.set(0);
  }
  protected ariaSort(col: string): 'ascending' | 'descending' | 'none' {
    const s = this.sort();
    return s?.col !== col ? 'none' : s.dir === 'asc' ? 'ascending' : 'descending';
  }

  protected goTo(offset: number): void {
    this.offset.set(Math.max(0, offset));
  }
  protected retry(): void {
    this.reloadTick.update((n) => n + 1);
  }

  protected toggle(index: number): void {
    this.expanded.update((set) => {
      const next = new Set(set);
      if (!next.delete(index)) next.add(index);
      return next;
    });
  }

  protected diagnostic(row: SSRow) {
    const p = this.page();
    const pinned = p?.pinned_column;
    return pinned ? (p.diagnostics[String(row[pinned] ?? '')] ?? null) : null;
  }

  /** Status-like cells (result and check columns, Statut, Check_*) render as chips. */
  protected cellStatus(c: SSColumnMeta, value: unknown): 'ok' | 'ko' | 'pending' | null {
    if (c.kind !== 'result' && c.kind !== 'check' && c.name !== 'Statut' && !c.name.startsWith('Check_')) return null;
    if (value === true || value === 'OK') return 'ok';
    if (value === false || value === 'KO') return 'ko';
    if (value === 'PENDING') return 'pending';
    return null;
  }
  protected statusChip(status: SSStatus): string {
    return status === 'OK' ? 'chip-ok' : status === 'KO' ? 'chip-ko' : 'chip-warn';
  }

  /** The open family's own result for a row: it can differ from the section status, which spans every control. */
  protected familyResult(row: SSRow): SSStatus | null {
    const col = this.family() && this.view()?.columns.find((c) => c.kind === 'result')?.name;
    return col ? String(row[col] ?? '') || null : null;
  }

  /** The open family's rules first; the other controls' rules after. */
  protected rulesOf(d: SSRowDiagnostic): { own: SSRuleDiag[]; other: SSRuleDiag[] } {
    const ids = new Set(this.family()?.rule_counts?.map((r) => r.rule_id));
    if (!ids.size) return { own: d.rules, other: [] };
    return { own: d.rules.filter((r) => ids.has(r.rule_id)), other: d.rules.filter((r) => !ids.has(r.rule_id)) };
  }

  /** A business sentence when one exists for this rule and status, else the back end's detail. */
  protected explain(r: SSRuleDiag): string {
    const k = `PLANNING.SS.EXPLAIN.${r.rule_id}.${r.status}`;
    const params = { actual: r.actual || '—', expected: r.expected || '—' };
    const text = this.translate.instant(k, params) as string;
    if (text && text !== k) return text;
    // Otherwise sentence by sentence: a known cause in business words, an unknown message as it is.
    return ruleCauses(r.detail)
      .map(({ part, cause }) => (cause ? (this.translate.instant(`PLANNING.SS.CAUSE.${cause}`, params) as string) : part))
      .join(' ');
  }

  protected label(prefix: string, key: string, fallback: string): string {
    const k = `PLANNING.SS.${prefix}.${key}`;
    const text = this.translate.instant(k) as string;
    return text && text !== k ? text : fallback;
  }
}

function detailOf(err: HttpErrorResponse | null): string | null {
  const detail: unknown = err?.error?.detail;
  return typeof detail === 'string' ? detail : null;
}
