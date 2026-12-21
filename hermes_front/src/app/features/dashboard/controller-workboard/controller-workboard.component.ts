import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import { Router, RouterLink } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { DashboardApiService, OccRow } from '../../../core/api/dashboard-api.service';
import { fmtIsoDay } from '../../../core/format';
import { Authenticate } from '../../../services/authenticate';
import { PeriodService } from '../../../services/period.service';
import { EmptyStateComponent } from '../../../shared/empty-state.component';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { HasRoleDirective } from '../../../shared/has-role.directive';
import { IconComponent } from '../../../shared/icon.component';
import { SpinnerComponent } from '../../../shared/spinner.component';
import { DashboardStatusPillComponent } from '../dashboard-status-pill.component';
import { actionTarget, toDashboardStatus } from '../dashboard-utils';

type Tab = 'today' | 'all' | 'anomalies';

@Component({
  selector: 'app-controller-workboard',
  imports: [
    RouterLink,
    TranslatePipe,
    ...FORMAT_PIPES,
    IconComponent,
    SpinnerComponent,
    EmptyStateComponent,
    DashboardStatusPillComponent,
    HasRoleDirective,
  ],
  templateUrl: './controller-workboard.component.html',
  styleUrl: './controller-workboard.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ControllerWorkboardComponent {
  private readonly api = inject(DashboardApiService);
  private readonly period = inject(PeriodService);
  private readonly auth = inject(Authenticate);
  private readonly router = inject(Router);

  /** Reloads whenever the topbar period changes. */
  protected readonly res = rxResource({
    params: () => this.period.period(),
    stream: ({ params }) => this.api.getController(params),
  });
  protected readonly data = computed(() => (this.res.hasValue() ? this.res.value() : null));

  protected readonly firstName = computed(() => {
    const u = this.auth.currentUser();
    return u?.given_name || this.auth.fullname().split(/\s+/)[0] || '';
  });

  protected readonly today = fmtIsoDay(new Date());
  protected readonly toStatus = toDashboardStatus;
  protected readonly kpiTiles = [
    { key: 'assigned', label: 'DASHBOARD.KPI.ASSIGNED', icon: 'shield', tone: 'violet' },
    { key: 'ko_to_judge', label: 'DASHBOARD.KPI.KO_TO_JUDGE', icon: 'x-circle', tone: 'ko' },
    { key: 'due_48h', label: 'DASHBOARD.KPI.DUE_48H', icon: 'clock', tone: 'warn' },
    { key: 'runs_30d', label: 'DASHBOARD.KPI.RUNS_30D', icon: 'check', tone: 'ok' },
  ] as const;

  private readonly selectedTab = signal<Tab>('today');
  protected readonly anomalies = computed(() => {
    const a = this.data()?.anomalies;
    return a?.run_id && a.by_rule.length ? a : null;
  });
  /** The anomalies tab disappears when a period has none; fall back to today. */
  protected readonly tab = computed<Tab>(() =>
    this.selectedTab() === 'anomalies' && !this.anomalies() ? 'today' : this.selectedTab(),
  );
  protected readonly rows = computed<OccRow[]>(() => {
    const d = this.data();
    if (!d) return [];
    return this.tab() === 'all' ? d.all : d.today;
  });

  selectTab(tab: Tab): void {
    this.selectedTab.set(tab);
  }

  isOverdue(row: OccRow): boolean {
    return row.due_at < this.today && toDashboardStatus(row.status) !== 'done';
  }

  onAction(row: OccRow): void {
    const t = actionTarget(row);
    void this.router.navigate(t.commands, { queryParams: t.queryParams, fragment: t.fragment });
  }
}
