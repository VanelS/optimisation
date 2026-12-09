import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { DashboardStatus } from '../../core/api/dashboard-api.service';

/** "● Late", "● In progress"… — occurrence status on the dashboards. */
@Component({
  selector: 'app-dashboard-status-pill',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[class]': 'status()' },
  template: `<span class="dot" aria-hidden="true"></span>{{
      'DASHBOARD.STATUS.' + status().toUpperCase() | translate
    }}`,
  styles: `
    :host {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      height: 22px;
      padding: 0 9px;
      border-radius: var(--radius-full);
      background: var(--neutral-bg);
      color: var(--body);
      font: 500 11.5px / 1 var(--font-body);
      white-space: nowrap;
    }
    :host(.late) {
      background: var(--ko-bg);
      color: var(--ko);
    }
    :host(.in_progress) {
      background: var(--violet-50);
      color: var(--violet-700);
    }
    :host(.to_judge) {
      background: var(--warn-bg);
      color: var(--warn);
    }
    :host(.blocked) {
      background: #f6dde1;
      color: #8e1b1b;
    }
    :host(.done) {
      background: var(--ok-bg);
      color: var(--ok);
    }
  `,
})
export class DashboardStatusPillComponent {
  readonly status = input.required<DashboardStatus>();
}
