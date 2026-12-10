import { NgTemplateOutlet } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, input, signal } from '@angular/core';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { catchError, filter, map, of, switchMap, tap } from 'rxjs';
import { Api } from '../../../core/api';
import { EmptyStateComponent } from '../../../shared/empty-state.component';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { SpinnerComponent } from '../../../shared/spinner.component';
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

type Sort = { col: string; dir: 'asc' | 'desc' };

/** Results of a section_setting run: summary, the control families, then the server-paginated detail (search, filters, sort, rule diagnostics). */
@Component({
  selector: 'hermes-section-setting-results',
  imports: [NgTemplateOutlet, TranslatePipe, IconComponent, EmptyStateComponent, SpinnerComponent, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './section-setting-results.html',
  styleUrl: './section-setting-results.scss',
})
export class SectionSettingResults {
  readonly runId = input.required<string>();

  private readonly api = inject(Api);
  private readonly translate = inject(TranslateService);
  protected readonly pageSize = PAGE_SIZE;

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
  private readonly sortOverride = signal<Sort | null>(null);
  protected readonly offset = signal(0);
  private readonly reloadTick = signal(0);

  protected readonly page = signal<SSDataPage | null>(null);
  protected readonly dataLoading = signal(false);
  protected readonly dataError = signal(false);
  protected readonly dataDetail = signal<string | null>(null);
  protected readonly expanded = signal<ReadonlySet<number>>(new Set());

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
    () => !!this.search() || Object.keys(this.filters()).length > 0,
  );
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
        const first = meta.groups.find((g) => g.views.some((v) => v.key === meta.default_view)) ?? meta.groups[0];
        if (first) {
          this.groupKey.set(first.key);
          this.selectView(first.views.some((v) => v.key === meta.default_view) ? meta.default_view : first.views[0].key);
        }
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

    inject(DestroyRef).onDestroy(() => clearTimeout(this.timer));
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
    const col = this.view()?.columns.find((c) => c.kind === 'result')?.name;
    if (!status || !col) return;
    this.filterText.set({ [col]: status });
    this.filters.set({ [col]: status });
  }

  protected selectView(key: string): void {
    this.viewKey.set(key);
    this.filterText.set({});
    this.filters.set({});
    this.sortOverride.set(null);
    this.offset.set(0);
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
  protected clearFilters(): void {
    clearTimeout(this.timer);
    this.searchText.set('');
    this.filterText.set({});
    this.search.set('');
    this.filters.set({});
    this.offset.set(0);
  }
  private debounce(): void {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => {
      this.search.set(this.searchText().trim());
      this.filters.set(
        Object.fromEntries(
          Object.entries(this.filterText())
            .map(([k, v]) => [k, (v ?? '').trim()])
            .filter(([, v]) => v !== ''),
        ),
      );
      this.offset.set(0);
    }, DEBOUNCE_MS);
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
    const text = this.translate.instant(k, { actual: r.actual || '—', expected: r.expected || '—' }) as string;
    return text && text !== k ? text : r.detail;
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
