import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { ReportItem } from './analytics-logic';

/** Categorical palette shared by the reporting bar charts and donuts (same order, same colour per item). */
export const PALETTE = [
  '#5b2188',
  '#a864e8',
  '#1d8cf8',
  '#16a34a',
  '#14b8a6',
  '#f59e0b',
  '#e11d48',
  '#ec4899',
  '#84cc16',
  '#ea580c',
  '#4f6bed',
  '#7c6fd6',
  '#c061e8',
];

const W = 600;
const ROW = 28;
const LABEL_W = 128;
const VALUE_W = 110;

/** Horizontal bars with value and percentage labels. */
@Component({
  selector: 'hermes-analytics-bar-chart',
  imports: [TranslatePipe, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <svg
      [attr.viewBox]="'0 0 ' + w + ' ' + height()"
      role="img"
      [attr.aria-label]="title() + ' — ' + ('ANALYTICS.CHART.CATEGORIES' | translate: { count: items().length })"
    >
      @for (b of bars(); track b.label) {
        <g>
          <text class="label" [attr.x]="labelW - 8" [attr.y]="b.y + 15" text-anchor="end">{{ b.short }}</text>
          <rect class="track" [attr.x]="labelW" [attr.y]="b.y + 3" [attr.width]="trackW" height="20" rx="3" />
          <rect [attr.x]="labelW" [attr.y]="b.y + 3" [attr.width]="b.width" height="20" rx="3" [attr.fill]="b.color">
            <title>{{ b.label }}: {{ b.value | hNumber }}</title>
          </rect>
          <text class="value" [attr.x]="labelW + b.width + 6" [attr.y]="b.y + 17">
            {{ b.value | hNumber }} ({{ b.pct.toFixed(1) }}%)
          </text>
        </g>
      }
    </svg>
    <table class="sr-only">
      <caption>{{ title() }}</caption>
      <tbody>
        @for (i of items(); track i.label) {
          <tr>
            <th scope="row">{{ i.label }}</th>
            <td>{{ i.value }}</td>
            <td>{{ i.pct.toFixed(1) }}%</td>
          </tr>
        }
      </tbody>
    </table>
  `,
  styles: `
    :host {
      display: block;
    }
    svg {
      display: block;
      width: 100%;
      height: auto;
    }
    .label {
      font: 500 11px var(--font-body);
      fill: var(--body);
    }
    .track {
      fill: rgba(231, 219, 246, 0.45);
    }
    .value {
      font: 500 11px var(--font-mono);
      fill: var(--violet-700);
    }
  `,
})
export class AnalyticsBarChart {
  readonly items = input.required<ReportItem[]>();
  readonly title = input.required<string>();

  protected readonly w = W;
  protected readonly labelW = LABEL_W;
  protected readonly trackW = W - LABEL_W - VALUE_W;
  protected readonly height = computed(() => Math.max(1, this.items().length) * ROW + 4);
  protected readonly bars = computed(() => {
    const max = Math.max(1, ...this.items().map((i) => i.value));
    return this.items().map((i, n) => ({
      ...i,
      short: i.label.length > 20 ? `${i.label.slice(0, 19)}…` : i.label,
      y: n * ROW,
      width: Math.max(2, (i.value / max) * this.trackW),
      color: PALETTE[n % PALETTE.length],
    }));
  });
}
