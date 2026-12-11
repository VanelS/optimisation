import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import { Router, RouterLink } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { saveBlob } from '../../../core/api';
import {
  DashboardApiService,
  DashboardStatus,
  ManagerAlert,
  MilestoneItem,
} from '../../../core/api/dashboard-api.service';
import { fmtIsoDay } from '../../../core/format';
import { ToastService } from '../../../core/toast.service';
import { LocalStorage } from '../../../services/local-storage';
import { PeriodService } from '../../../services/period.service';
import { EmptyStateComponent } from '../../../shared/empty-state.component';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { HasRoleDirective } from '../../../shared/has-role.directive';
import { IconComponent } from '../../../shared/icon.component';
import { SpinnerComponent } from '../../../shared/spinner.component';
import { DashboardStatusPillComponent } from '../dashboard-status-pill.component';
import { DASHBOARD_STATUSES, alertTarget, fold, toCsv, toDashboardStatus } from '../dashboard-utils';

const SEGMENTS = ['done', 'in_progress', 'blocked', 'todo'] as const;
const OVERVIEW_KEY = 'manager-overview-open';

@Component({
  selector: 'app-manager-overview',
  imports: [
    RouterLink,
    TranslatePipe,
    ...FORMAT_PIPES,
    IconComponent,
    SpinnerComponent,
    EmptyStateComponent,
    HasRoleDirective,
    DashboardStatusPillComponent,
  ],
  templateUrl: './manager-overview.component.html',
  styleUrl: './manager-overview.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ManagerOverviewComponent {
  private readonly api = inject(DashboardApiService);
  private readonly router = inject(Router);
  private readonly translate = inject(TranslateService);
  private readonly toast = inject(ToastService);
  protected readonly period = inject(PeriodService);
  private readonly storage = inject(LocalStorage);

  /** Milestones, progress, alerts and team: foldable, and the choice is remembered. */
  protected readonly overviewOpen = signal(this.storage.get<boolean>(OVERVIEW_KEY) ?? true);
  protected toggleOverview(): void {
    this.overviewOpen.update((open) => !open);
    this.storage.set(OVERVIEW_KEY, this.overviewOpen());
  }

  /** Reloads whenever the topbar period changes. */
  protected readonly res = rxResource({
    params: () => this.period.period(),
    stream: ({ params }) => this.api.getManager(params),
  });
  protected readonly data = computed(() => (this.res.hasValue() ? this.res.value() : null));

  protected readonly today = fmtIsoDay(new Date());
  protected readonly toStatus = toDashboardStatus;
  protected readonly statuses = DASHBOARD_STATUSES;
  protected readonly kpiTiles = [
    { key: 'planned', label: 'DASHBOARD.MANAGER.KPI.PLANNED', icon: 'calendar', tone: 'violet' },
    { key: 'done', label: 'DASHBOARD.MANAGER.KPI.DONE', icon: 'check-circle', tone: 'ok' },
    { key: 'in_progress', label: 'DASHBOARD.MANAGER.KPI.IN_PROGRESS', icon: 'refresh', tone: 'violet' },
    { key: 'blocked_or_late', label: 'DASHBOARD.MANAGER.KPI.BLOCKED_OR_LATE', icon: 'alert-triangle', tone: 'ko' },
    { key: 'ko_to_judge', label: 'DASHBOARD.MANAGER.KPI.KO_TO_JUDGE', icon: 'x-circle', tone: 'warn' },
    { key: 'to_validate', label: 'DASHBOARD.MANAGER.KPI.TO_VALIDATE', icon: 'shield-check', tone: 'info' },
  ] as const;

  protected readonly segments = computed(() => {
    const d = this.data();
    if (!d) return [];
    const p = d.progress;
    // to_judge occurrences fall in no bucket server-side: the gap stays as empty track.
    const total = Math.max(d.kpis.planned, p.done + p.in_progress + p.blocked + p.todo) || 1;
    return SEGMENTS.map((key) => ({ key, count: p[key], pct: (p[key] / total) * 100 }));
  });

  protected readonly statusFilter = signal<DashboardStatus | ''>('');
  protected readonly query = signal('');
  protected readonly filteredRows = computed(() => {
    const d = this.data();
    if (!d) return [];
    const status = this.statusFilter();
    const q = fold(this.query().trim());
    return d.rows.filter(
      (r) =>
        (!status || toDashboardStatus(r.status) === status) &&
        (!q || fold(`${r.name} ${r.control_id} ${r.owner.name}`).includes(q)),
    );
  });

  protected readonly savingId = signal<number | null>(null);

  private readonly rowsByOwner = computed(
    () => new Map((this.data()?.rows ?? []).map((r) => [`${r.control_id}|${r.owner.name}`, r])),
  );
  /** The occurrence an alert is about: its control's name and KO count. */
  protected alertRow(a: ManagerAlert) {
    return (
      this.rowsByOwner().get(`${a.control_id}|${a.owner.name}`) ??
      this.data()?.rows.find((r) => r.control_id === a.control_id) ??
      null
    );
  }

  pct(part: number, total: number): number {
    return total ? Math.round((part / total) * 100) : 0;
  }

  clearFilters(): void {
    this.statusFilter.set('');
    this.query.set('');
  }

  onAlertAction(alert: ManagerAlert): void {
    const t = alertTarget(alert);
    void this.router.navigate(t.commands, { queryParams: t.queryParams });
  }

  toggleMilestone(m: MilestoneItem): void {
    this.savingId.set(m.id);
    this.api.updateMilestone(m.id, { status: m.status === 'done' ? 'pending' : 'done' }).subscribe({
      next: (saved) => {
        this.savingId.set(null);
        // Writing while another period loads would cancel that load.
        if (this.res.hasValue() && this.res.value().period === saved.period) {
          this.res.value.update(
            (d) => d && { ...d, milestones: d.milestones.map((x) => (x.id === saved.id ? saved : x)) },
          );
        }
        this.toast.show('COMMON.SAVED', true);
      },
      error: () => {
        this.savingId.set(null);
        this.toast.show('COMMON.SAVE_ERROR');
      },
    });
  }

  /** Real CSV of the rows currently shown (filters applied). */
  exportCsv(): void {
    const d = this.data();
    if (!d) return;
    const t = (key: string) => this.translate.instant(key) as string;
    const cols = ['CONTROL_ID', 'CONTROL', 'VERSION', 'FREQUENCY', 'PERIOD', 'STATUS', 'OWNER', 'KO_UNJUDGED', 'DUE', 'LAST_RUN', 'LAST_RUN_AT'];
    const rows = this.filteredRows().map((r) => [
      r.control_id,
      r.name,
      r.version,
      t(`DASHBOARD.FREQ.${r.frequency.toUpperCase()}`),
      r.period_label,
      t(`DASHBOARD.STATUS.${toDashboardStatus(r.status).toUpperCase()}`),
      r.owner.name,
      r.ko_unjudged,
      r.due_at,
      r.last_run?.run_id,
      r.last_run?.at,
    ]);
    const csv = toCsv(cols.map((c) => t(`DASHBOARD.COL.${c}`)), rows);
    saveBlob(new Blob([csv], { type: 'text/csv;charset=utf-8' }), `hermes-closing-${d.period}.csv`);
  }
}
