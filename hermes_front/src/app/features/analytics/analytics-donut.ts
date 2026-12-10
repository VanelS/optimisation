import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { PALETTE } from './analytics-bar-chart';
import { ReportItem } from './analytics-logic';

const R = 52;
const C = 2 * Math.PI * R;

/** Donut (stroke-dash circles) with the total in the centre and a percentage legend. */
@Component({
  selector: 'hermes-analytics-donut',
  imports: [TranslatePipe, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <svg viewBox="0 0 140 140" role="img" [attr.aria-label]="title() + ' — ' + ('ANALYTICS.CHART.TOTAL' | translate) + ' ' + (total() | hNumber)">
      <circle class="bg" cx="70" cy="70" [attr.r]="r" />
      @for (s of segments(); track s.label) {
        <circle
          cx="70"
          cy="70"
          [attr.r]="r"
          [attr.stroke]="s.color"
          [attr.stroke-dasharray]="s.len + ' ' + (c - s.len)"
          [attr.stroke-dashoffset]="-s.offset"
          transform="rotate(-90 70 70)"
        >
          <title>{{ s.label }}: {{ s.pct.toFixed(1) }}%</title>
        </circle>
      }
      <text class="total" x="70" y="72" text-anchor="middle">{{ total() | hNumber }}</text>
      <text class="cap" x="70" y="88" text-anchor="middle">{{ 'ANALYTICS.CHART.TOTAL' | translate }}</text>
    </svg>
    <ul class="legend">
      @for (s of segments(); track s.label) {
        <li>
          <i [style.background]="s.color"></i>
          <span class="truncate">{{ s.label }}</span>
          <span class="pct mono">{{ s.pct.toFixed(1) }}%</span>
        </li>
      }
    </ul>
  `,
  styles: `
    :host {
      display: flex;
      align-items: center;
      gap: var(--space-6);
      flex-wrap: wrap;
    }
    svg {
      width: 168px;
      height: 168px;
      flex: none;
    }
    circle {
      fill: none;
      stroke-width: 20;
    }
    .bg {
      stroke: var(--violet-50);
    }
    .total {
      font: 700 20px var(--font-brand);
      fill: var(--ink);
    }
    .cap {
      font: 500 10px var(--font-mono); /* viewBox units: 12px on screen at 168px */
      letter-spacing: 0.08em;
      fill: var(--muted);
    }
    .legend {
      display: grid;
      gap: 4px;
      margin: 0;
      padding: 0;
      list-style: none;
      font-size: var(--text-xs);
      color: var(--body);
      min-width: 180px;
    }
    .legend li {
      display: grid;
      grid-template-columns: 10px minmax(0, 1fr) auto;
      align-items: center;
      gap: 8px;
    }
    .legend i {
      width: 8px;
      height: 8px;
      border-radius: 50%;
    }
    .pct {
      color: var(--muted);
    }
  `,
})
export class AnalyticsDonut {
  readonly items = input.required<ReportItem[]>();
  readonly title = input.required<string>();

  protected readonly r = R;
  protected readonly c = C;
  protected readonly total = computed(() => this.items().reduce((n, i) => n + i.value, 0));
  protected readonly segments = computed(() => {
    const total = this.total() || 1;
    let offset = 0;
    return this.items().map((i, n) => {
      const len = (i.value / total) * C;
      const seg = { ...i, len, offset, color: PALETTE[n % PALETTE.length] };
      offset += len;
      return seg;
    });
  });
}
