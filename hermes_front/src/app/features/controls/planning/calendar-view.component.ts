import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { PlanningStep } from '../../../core/models';
import { IconComponent } from '../../../shared/icon.component';
import { fmtDay, localIsoDay, monthGrid, stepsOnDay } from './planning-logic';

const MAX_PER_DAY = 3;

/** Month calendar (6 weeks, Monday first) showing the steps active on each day. */
@Component({
  selector: 'hermes-calendar-view',
  imports: [TranslatePipe, IconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="head">
      <button type="button" class="btn btn-sm btn-icon" (click)="shift(-1)" [attr.aria-label]="'PLANNING.CALENDAR.PREV' | translate">
        <hermes-icon name="chevron-left" [size]="14" />
      </button>
      <h3 class="title" aria-live="polite">{{ title() }}</h3>
      <button type="button" class="btn btn-sm btn-icon" (click)="shift(1)" [attr.aria-label]="'PLANNING.CALENDAR.NEXT' | translate">
        <hermes-icon name="chevron-right" [size]="14" />
      </button>
      <button type="button" class="btn btn-sm btn-ghost" (click)="goToday()">{{ 'PLANNING.CALENDAR.TODAY' | translate }}</button>
    </div>
    <div class="grid" role="grid" [attr.aria-label]="title()">
      <div class="week" role="row">
        @for (d of weekdays(); track $index) {
          <span class="wd" role="columnheader">{{ d }}</span>
        }
      </div>
      @for (week of weeks(); track week[0].day) {
        <div class="week" role="row">
          @for (c of week; track c.day) {
            <div class="cell" role="gridcell" [class.out]="!c.inMonth" [class.today]="c.day === today">
              <span class="num">{{ +c.day.slice(8) }}</span>
              @for (s of c.steps.slice(0, max); track s.id) {
                <span class="ev s-{{ s.status }} truncate" [title]="s.name">{{ s.name || '—' }}</span>
              }
              @if (c.steps.length > max) {
                <span class="more">{{ 'PLANNING.CALENDAR.MORE' | translate: { count: c.steps.length - max } }}</span>
              }
            </div>
          }
        </div>
      }
    </div>
  `,
  styles: `
    .head {
      display: flex;
      align-items: center;
      gap: 8px;
      margin-bottom: 12px;
    }
    .title {
      min-width: 160px;
      text-align: center;
      text-transform: capitalize;
    }
    .grid {
      border: 1px solid var(--border);
      border-radius: var(--radius);
      overflow: hidden;
      background: rgba(255, 255, 255, 0.6);
    }
    .week {
      display: grid;
      grid-template-columns: repeat(7, minmax(0, 1fr));
    }
    .wd {
      padding: 6px 8px;
      font: 600 11px/1 var(--font-mono);
      text-transform: uppercase;
      color: var(--muted);
      border-bottom: 1px solid var(--border);
    }
    .cell {
      min-height: 86px;
      padding: 6px;
      display: flex;
      flex-direction: column;
      gap: 3px;
      border-right: 1px solid var(--border);
      border-bottom: 1px solid var(--border);
      min-width: 0;
    }
    .cell:nth-child(7n) {
      border-right: none;
    }
    .cell.out {
      background: var(--surface-alt);
    }
    .cell.out .num {
      color: #b9b0c8;
    }
    .num {
      font: 600 12px/1 var(--font-mono);
      color: var(--body);
    }
    .cell.today .num {
      align-self: flex-start;
      padding: 3px 6px;
      border-radius: var(--radius-full);
      background: var(--violet-700);
      color: #fff;
    }
    .ev {
      display: block;
      padding: 2px 6px;
      border-radius: 4px;
      font-size: 11px;
      color: #fff;
    }
    .s-pending {
      background: var(--violet-300);
      color: var(--violet-900);
    }
    .s-in_progress {
      background: var(--violet-700);
    }
    .s-done {
      background: var(--ok);
    }
    .s-blocked {
      background: var(--ko);
    }
    .more {
      font-size: 11px;
      color: var(--muted);
    }
  `,
})
export class CalendarViewComponent {
  readonly steps = input.required<PlanningStep[]>();
  readonly lang = input('en');
  protected readonly max = MAX_PER_DAY;
  protected readonly today = localIsoDay(new Date());
  private readonly month = signal({ y: new Date().getFullYear(), m: new Date().getMonth() });

  protected readonly title = computed(() => {
    const { y, m } = this.month();
    return fmtDay(`${y}-${String(m + 1).padStart(2, '0')}-01`, this.lang(), { month: 'long', year: 'numeric' });
  });
  protected readonly weekdays = computed(() =>
    monthGrid(2026, 11)
      .slice(0, 7)
      .map((d) => fmtDay(d, this.lang(), { weekday: 'short' })),
  );
  protected readonly weeks = computed(() => {
    const { y, m } = this.month();
    const prefix = `${y}-${String(m + 1).padStart(2, '0')}`;
    const cells = monthGrid(y, m).map((day) => ({
      day,
      inMonth: day.startsWith(prefix),
      steps: stepsOnDay(this.steps(), day),
    }));
    return Array.from({ length: 6 }, (_, w) => cells.slice(w * 7, w * 7 + 7));
  });

  protected shift(delta: number): void {
    this.month.update(({ y, m }) => {
      const d = new Date(y, m + delta, 1);
      return { y: d.getFullYear(), m: d.getMonth() };
    });
  }
  protected goToday(): void {
    this.month.set({ y: new Date().getFullYear(), m: new Date().getMonth() });
  }
}
