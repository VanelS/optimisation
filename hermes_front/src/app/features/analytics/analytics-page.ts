import { ChangeDetectionStrategy, Component, DestroyRef, computed, effect, inject, signal } from '@angular/core';
import { takeUntilDestroyed, toObservable, toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import {
  EMPTY,
  Observable,
  catchError,
  distinctUntilChanged,
  expand,
  filter,
  forkJoin,
  map,
  of,
  reduce,
  switchMap,
  tap,
} from 'rxjs';
import { Api } from '../../core/api';
import { ControlSummary, ExecutionSummary } from '../../core/models';
import { EmptyStateComponent } from '../../shared/empty-state.component';
import { IconComponent } from '../../shared/icon.component';
import { SpinnerComponent } from '../../shared/spinner.component';
import { AnalyticsBarChart } from './analytics-bar-chart';
import { AnalyticsChart, ChartPoint } from './analytics-chart';
import { AnalyticsComparisonChart } from './analytics-comparison-chart';
import { AnalyticsDonut } from './analytics-donut';
import { AnalyticsKpiCard } from './analytics-kpi-card';
import {
  CompareRow,
  Grouping,
  Period,
  ReportItem,
  SSReporting,
  addDays,
  aggregate,
  compareItems,
  periodRange,
  reportItems,
  totals,
} from './analytics-logic';

const PAGE = 200;
const MAX_PAGES = 50;
const SS_CONTROL = 'section_setting';

interface Report {
  service: ReportItem[];
  area: ReportItem[];
}

const toReport = (r: SSReporting): Report => ({
  service: reportItems(r.reporting_service, 'Service'),
  area: reportItems(r.reporting_carto_ccc, 'Localization'),
});

function today(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

/** Trends & Analytics: execution KPIs and evolution, section_setting reporting dashboards and run comparison. */
@Component({
  selector: 'hermes-analytics-page',
  imports: [
    TranslatePipe,
    IconComponent,
    EmptyStateComponent,
    SpinnerComponent,
    AnalyticsKpiCard,
    AnalyticsChart,
    AnalyticsBarChart,
    AnalyticsDonut,
    AnalyticsComparisonChart,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './analytics-page.html',
  styleUrl: './analytics-page.scss',
})
export class AnalyticsPage {
  private readonly api = inject(Api);
  private readonly translate = inject(TranslateService);
  private readonly today = today();

  protected readonly lang = toSignal(this.translate.onLangChange.pipe(map((e) => e.lang)), {
    initialValue: this.translate.getCurrentLang() ?? 'en',
  });
  private readonly fragment = toSignal(inject(ActivatedRoute).fragment);

  protected readonly periods: { value: Period; key: string }[] = [
    { value: '7d', key: 'ANALYTICS.PERIOD.7D' },
    { value: '30d', key: 'ANALYTICS.PERIOD.30D' },
    { value: '90d', key: 'ANALYTICS.PERIOD.90D' },
    { value: 'custom', key: 'ANALYTICS.PERIOD.CUSTOM' },
  ];
  protected readonly groupings: { value: Grouping; key: string }[] = [
    { value: 'execution', key: 'ANALYTICS.GROUP.EXECUTION' },
    { value: 'control', key: 'ANALYTICS.GROUP.CONTROL' },
    { value: 'all', key: 'ANALYTICS.GROUP.ALL' },
  ];

  // ---- filters
  protected readonly period = signal<Period>('30d');
  protected readonly grouping = signal<Grouping>('execution');
  protected readonly customFrom = signal(addDays(this.today, -30));
  protected readonly customTo = signal(this.today);
  protected readonly customInvalid = computed(
    () => this.period() === 'custom' && (!this.customFrom() || !this.customTo() || this.customFrom() > this.customTo()),
  );
  protected readonly range = computed(() =>
    periodRange(this.period(), this.today, { from: this.customFrom(), to: this.customTo() }),
  );
  protected readonly rangeLabel = computed(() => `${this.day(this.range().from)} → ${this.day(this.range().to)}`);

  // ---- executions
  protected readonly controls = signal<ControlSummary[]>([]);
  protected readonly runs = signal<ExecutionSummary[]>([]);
  protected readonly loading = signal(true);
  protected readonly error = signal(false);
  private readonly reloadTick = signal(0);
  protected readonly selected = signal<ReadonlySet<string>>(new Set());

  private readonly controlById = computed(() => new Map(this.controls().map((c) => [c.control_id, c])));
  protected readonly chips = computed(() => {
    const ids = new Set([...this.runs().map((r) => r.control_id), ...this.selected()]);
    return [...ids]
      .map((id) => {
        const c = this.controlById().get(id);
        return { id, code: c?.section_code ?? null, label: c?.label ?? id };
      })
      .sort((a, b) => a.label.localeCompare(b.label));
  });
  /** The section_setting reporting is hidden when the filter targets other controls only. */
  protected readonly showSsReporting = computed(() => !this.selected().size || this.selected().has(SS_CONTROL));
  private readonly visibleRuns = computed(() => {
    const sel = this.selected();
    return sel.size ? this.runs().filter((r) => sel.has(r.control_id)) : this.runs();
  });
  protected readonly totals = computed(() => totals(this.visibleRuns()));
  protected readonly points = computed<ChartPoint[]>(() => {
    this.lang();
    return aggregate(this.visibleRuns(), this.grouping(), this.range()).map((p) => {
      const control = p.controlId ? this.controlById().get(p.controlId) : undefined;
      const name = control?.section_code ?? control?.label ?? p.controlId ?? '';
      const base = { ok: p.ok, ko: p.ko, pending: p.pending };
      switch (this.grouping()) {
        case 'execution':
          return { ...base, label: this.dateTime(p.date ?? ''), detail: `${name} · ${p.key.slice(0, 10)}` };
        case 'control':
          return { ...base, label: name.length > 18 ? `${name.slice(0, 17)}…` : name, detail: control?.label };
        default:
          return { ...base, label: this.day(p.key, { day: 'numeric', month: 'short' }) };
      }
    });
  });
  protected readonly chartKeys = computed(() => {
    const g = this.grouping().toUpperCase();
    return { title: `ANALYTICS.CHART.TITLE_${g}`, sub: `ANALYTICS.CHART.SUB_${g}` };
  });

  // ---- reporting
  protected readonly ssRuns = signal<ExecutionSummary[]>([]);
  protected readonly ssRunsLoading = signal(true);
  protected readonly ssRunsError = signal(false);
  protected readonly reportRun = signal<string | null>(null);
  protected readonly report = signal<Report | null>(null);
  protected readonly reportLoading = signal(false);
  protected readonly reportError = signal(false);
  protected readonly reportCards = computed(() => [
    { key: 'SERVICE', items: this.report()?.service ?? [] },
    { key: 'AREA', items: this.report()?.area ?? [] },
  ]);

  protected readonly compareA = signal<string | null>(null);
  protected readonly compareB = signal<string | null>(null);
  protected readonly comparison = signal<{ service: CompareRow[]; area: CompareRow[] } | null>(null);
  protected readonly compareLoading = signal(false);
  protected readonly compareError = signal(false);
  protected readonly compareReady = computed(() => !!this.compareA() && !!this.compareB() && this.compareA() !== this.compareB());

  constructor() {
    this.api
      .listControls()
      .pipe(catchError(() => of([] as ControlSummary[])), takeUntilDestroyed())
      .subscribe((c) => this.controls.set(c));

    toObservable(computed(() => (this.customInvalid() ? null : { ...this.range(), tick: this.reloadTick() })))
      .pipe(
        filter((r): r is { from: string; to: string; tick: number } => r !== null),
        distinctUntilChanged((a, b) => a.from === b.from && a.to === b.to && a.tick === b.tick),
        tap(() => {
          this.loading.set(true);
          this.error.set(false);
        }),
        switchMap((r) =>
          this.allRuns(r.from, r.to).pipe(
            map((runs) => ({ runs })),
            catchError(() => of({ runs: null })),
          ),
        ),
        takeUntilDestroyed(),
      )
      .subscribe(({ runs }) => {
        this.loading.set(false);
        if (runs) this.runs.set(runs);
        else this.error.set(true);
      });

    this.api
      .listExecutions({ control_id: SS_CONTROL, status: 'succeeded', limit: PAGE })
      .pipe(takeUntilDestroyed())
      .subscribe({
        next: (runs) => {
          const sorted = [...runs].sort((a, b) => (b.started_at ?? '').localeCompare(a.started_at ?? ''));
          this.ssRuns.set(sorted);
          this.ssRunsLoading.set(false);
          this.reportRun.set(sorted[0]?.run_id ?? null);
        },
        error: () => {
          this.ssRunsLoading.set(false);
          this.ssRunsError.set(true);
        },
      });

    toObservable(this.reportRun)
      .pipe(
        filter((id): id is string => !!id),
        tap(() => {
          this.reportLoading.set(true);
          this.reportError.set(false);
        }),
        switchMap((id) =>
          this.api.getSectionSettingReporting<SSReporting>(id).pipe(
            map(toReport),
            catchError(() => of(null)),
          ),
        ),
        takeUntilDestroyed(),
      )
      .subscribe((report) => {
        this.reportLoading.set(false);
        this.report.set(report);
        this.reportError.set(!report);
      });

    toObservable(computed(() => (this.compareReady() ? [this.compareA()!, this.compareB()!] : null)))
      .pipe(
        tap((pair) => {
          this.comparison.set(null);
          this.compareError.set(false);
          this.compareLoading.set(!!pair);
        }),
        switchMap((pair) =>
          pair
            ? forkJoin(pair.map((id) => this.api.getSectionSettingReporting<SSReporting>(id).pipe(map(toReport)))).pipe(
                map(([a, b]) => ({ service: compareItems(a.service, b.service), area: compareItems(a.area, b.area) })),
                catchError(() => {
                  this.compareError.set(true);
                  return of(null);
                }),
              )
            : of(null),
        ),
        takeUntilDestroyed(),
      )
      .subscribe((c) => {
        this.compareLoading.set(false);
        this.comparison.set(c);
      });

    // The sidebar "Reports" entry links to /analytics#reporting; scroll once the content above has its final height.
    // Scroll once per fragment navigation, not again when a later filter change reloads the data.
    let timer: ReturnType<typeof setTimeout> | undefined;
    let scrolledFor: string | null | undefined;
    effect(() => {
      const fragment = this.fragment();
      if (fragment !== 'reporting') scrolledFor = fragment;
      if (scrolledFor === fragment || this.loading() || this.ssRunsLoading()) return;
      scrolledFor = fragment;
      clearTimeout(timer);
      timer = setTimeout(() => document.getElementById('reporting')?.scrollIntoView({ block: 'start' }));
    });
    inject(DestroyRef).onDestroy(() => clearTimeout(timer));
  }

  /** Every run of the range, fetched in pages of 200 (the back-end maximum). */
  private allRuns(since: string, until: string): Observable<ExecutionSummary[]> {
    const page = (n: number) => this.api.listExecutions({ since, until, limit: PAGE, offset: n * PAGE });
    return page(0).pipe(
      expand((rows, i) => (rows.length === PAGE && i + 1 < MAX_PAGES ? page(i + 1) : EMPTY)),
      reduce((all, rows) => all.concat(rows), [] as ExecutionSummary[]),
    );
  }

  protected setPeriod(p: Period): void {
    if (p === 'custom' && this.period() !== 'custom') {
      this.customFrom.set(this.range().from);
      this.customTo.set(this.range().to);
    }
    this.period.set(p);
  }
  protected setCustom(which: 'from' | 'to', e: Event): void {
    (which === 'from' ? this.customFrom : this.customTo).set((e.target as HTMLInputElement).value);
  }
  protected retry(): void {
    this.reloadTick.update((n) => n + 1);
  }

  protected toggleControl(id: string): void {
    this.selected.update((set) => {
      const next = new Set(set);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  }
  protected clearSelection(): void {
    this.selected.set(new Set());
  }

  protected selectValue(e: Event): string | null {
    return (e.target as HTMLSelectElement).value || null;
  }
  protected swap(): void {
    const a = this.compareA();
    this.compareA.set(this.compareB());
    this.compareB.set(a);
  }
  protected runLabel(id: string | null): string {
    const r = this.ssRuns().find((x) => x.run_id === id);
    // Run IDs share their leading (time) characters: the tail is what tells two runs apart.
    return r ? `${(r.started_at ?? '').slice(0, 16).replace('T', ' ')} — …${r.run_id.slice(-6)}` : '';
  }

  private locale(): string {
    return this.lang() === 'fr' ? 'fr-FR' : 'en-GB';
  }
  private day(iso: string, opts: Intl.DateTimeFormatOptions = { day: 'numeric', month: 'short', year: 'numeric' }): string {
    const [y, m, d] = iso.split('-').map(Number);
    return y ? new Date(y, m - 1, d).toLocaleDateString(this.locale(), opts) : '—';
  }
  private dateTime(iso: string): string {
    const d = new Date(iso);
    return Number.isNaN(d.getTime())
      ? '—'
      : d.toLocaleString(this.locale(), { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  }
}
