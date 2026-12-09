import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { PlanningStep } from '../../../core/models';
import { STEP_STATUSES, fmtDay, ganttLayout, localIsoDay } from './planning-logic';

/** HTML/CSS Gantt: bars positioned with percentage widths over the steps' date range. */
@Component({
  selector: 'hermes-gantt-view',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (layout(); as l) {
      <ul class="legend" [attr.aria-label]="'PLANNING.COL.STATUS' | translate">
        @for (s of statuses; track s) {
          <li><span class="swatch s-{{ s }}"></span>{{ 'PLANNING.STEP_STATUS.' + s | translate }}</li>
        }
      </ul>
      <div class="gantt">
        <div class="scale" aria-hidden="true">
          @for (m of l.months; track m.day) {
            <span class="tick" [style.left.%]="m.left">{{ monthLabel(m.day) }}</span>
          }
        </div>
        <ul class="rows">
          @for (b of l.bars; track b.step.id) {
            <li class="row">
              <div class="name">
                <span class="truncate" [title]="b.step.name">{{ b.step.name }}</span>
                @if (b.step.responsible) {
                  <span class="resp truncate">{{ b.step.responsible }}</span>
                }
              </div>
              <div class="track">
                <span
                  class="bar s-{{ b.step.status }}"
                  [style.left.%]="b.left"
                  [style.width.%]="b.width"
                  [title]="day(b.step.start_date) + ' → ' + day(b.step.end_date)"
                ></span>
                <span class="sr-only">
                  {{ day(b.step.start_date) }} → {{ day(b.step.end_date) }},
                  {{ 'PLANNING.STEP_STATUS.' + b.step.status | translate }}
                </span>
              </div>
            </li>
          }
        </ul>
        @if (l.today !== null) {
          <span class="today" [style.left]="'calc(var(--name-w) + (100% - var(--name-w)) * ' + l.today / 100 + ')'">
            <span class="today-label">{{ 'PLANNING.GANTT.TODAY' | translate }}</span>
          </span>
        }
      </div>
      <p class="range mono muted">{{ day(l.start) }} → {{ day(l.end) }}</p>
      @if (l.undated.length) {
        <p class="undated muted">
          {{ 'PLANNING.GANTT.UNDATED' | translate }}
          @for (s of l.undated; track s.id; let last = $last) {
            {{ s.name || '—' }}{{ last ? '' : ', ' }}
          }
        </p>
      }
    } @else {
      <p class="empty">{{ 'PLANNING.GANTT.EMPTY' | translate }}</p>
    }
  `,
  styles: `
    :host {
      display: block;
      --name-w: 220px;
    }
    .legend {
      display: flex;
      flex-wrap: wrap;
      gap: 14px;
      margin: 0 0 12px;
      padding: 0;
      list-style: none;
      font-size: var(--text-xs);
      color: var(--muted);
    }
    .legend li {
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }
    .swatch {
      width: 10px;
      height: 10px;
      border-radius: 3px;
    }
    .gantt {
      position: relative;
    }
    .scale {
      position: relative;
      height: 22px;
      margin-left: var(--name-w);
      border-bottom: 1px solid var(--border);
    }
    .tick {
      position: absolute;
      top: 0;
      padding-left: 4px;
      border-left: 1px solid var(--border-mid);
      font: 500 11px/18px var(--font-mono);
      color: var(--muted);
      white-space: nowrap;
      text-transform: capitalize;
    }
    .rows {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .row {
      display: flex;
      align-items: center;
      min-height: 40px;
      border-bottom: 1px solid var(--border);
    }
    .name {
      width: var(--name-w);
      flex: none;
      display: flex;
      flex-direction: column;
      padding-right: 12px;
      font-size: var(--text-sm);
      color: var(--ink);
    }
    .resp {
      font-size: var(--text-xs);
      color: var(--muted);
    }
    .track {
      position: relative;
      flex: 1;
      height: 18px;
      background: var(--violet-50);
      border-radius: 6px;
    }
    .bar {
      position: absolute;
      top: 0;
      bottom: 0;
      min-width: 4px;
      border-radius: 6px;
    }
    .s-pending {
      background: var(--violet-300);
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
    .today {
      position: absolute;
      top: 0;
      bottom: 0;
      width: 0;
      border-left: 2px dashed var(--warn);
      pointer-events: none;
    }
    .today-label {
      position: absolute;
      top: -2px;
      left: 4px;
      padding: 0 4px;
      border-radius: 4px;
      background: var(--warn-bg);
      color: var(--warn);
      font: 600 10px/16px var(--font-mono);
      white-space: nowrap;
    }
    .range,
    .undated {
      margin: 10px 0 0;
      font-size: var(--text-xs);
    }
  `,
})
export class GanttViewComponent {
  readonly steps = input.required<PlanningStep[]>();
  readonly lang = input('en');
  protected readonly statuses = STEP_STATUSES;
  protected readonly layout = computed(() => ganttLayout(this.steps(), localIsoDay(new Date())));

  protected day(iso: string | null | undefined): string {
    return fmtDay(iso, this.lang());
  }
  protected monthLabel(iso: string): string {
    return fmtDay(iso, this.lang(), { month: 'short', year: 'numeric' });
  }
}
