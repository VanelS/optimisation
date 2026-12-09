import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { CompareRow } from './analytics-logic';

const W = 600;
const ROW = 34;
const LABEL_W = 128;
const VALUE_W = 64;
export const SERIES_A = '#7a35b0';
export const SERIES_B = '#3b82f6';

/** Grouped horizontal bars: execution A vs execution B for each category. */
@Component({
  selector: 'hermes-analytics-comparison-chart',
  imports: [...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <ul class="legend">
      <li><i [style.background]="colorA"></i><span class="mono">{{ labelA() }}</span></li>
      <li><i [style.background]="colorB"></i><span class="mono">{{ labelB() }}</span></li>
    </ul>
    <svg [attr.viewBox]="'0 0 ' + w + ' ' + height()" role="img" [attr.aria-label]="title() + ' — ' + labelA() + ' / ' + labelB()">
      @for (r of bars(); track r.label) {
        <g>
          <text class="label" [attr.x]="labelW - 8" [attr.y]="r.y + 19" text-anchor="end">{{ r.short }}</text>
          <rect [attr.x]="labelW" [attr.y]="r.y + 5" [attr.width]="r.wa" height="11" rx="2" [attr.fill]="colorA">
            <title>{{ r.label }} — {{ labelA() }}: {{ r.a | hNumber }}</title>
          </rect>
          <text class="value" [attr.x]="labelW + r.wa + 5" [attr.y]="r.y + 14">{{ r.a | hNumber }}</text>
          <rect [attr.x]="labelW" [attr.y]="r.y + 17" [attr.width]="r.wb" height="11" rx="2" [attr.fill]="colorB">
            <title>{{ r.label }} — {{ labelB() }}: {{ r.b | hNumber }}</title>
          </rect>
          <text class="value b" [attr.x]="labelW + r.wb + 5" [attr.y]="r.y + 26">{{ r.b | hNumber }}</text>
        </g>
      }
    </svg>
    <table class="sr-only">
      <caption>{{ title() }}</caption>
      <thead>
        <tr>
          <td></td>
          <th scope="col">{{ labelA() }}</th>
          <th scope="col">{{ labelB() }}</th>
        </tr>
      </thead>
      <tbody>
        @for (r of rows(); track r.label) {
          <tr>
            <th scope="row">{{ r.label }}</th>
            <td>{{ r.a }}</td>
            <td>{{ r.b }}</td>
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
    .legend {
      display: flex;
      gap: 18px;
      margin: 0 0 8px;
      padding: 0;
      list-style: none;
      font-size: var(--text-xs);
    }
    .legend li {
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }
    .legend i {
      width: 10px;
      height: 10px;
      border-radius: 3px;
    }
    .label {
      font: 500 11px var(--font-body);
      fill: var(--body);
    }
    .value {
      font: 500 10px var(--font-mono);
      fill: #7a35b0;
    }
    .value.b {
      fill: #3b82f6;
    }
  `,
})
export class AnalyticsComparisonChart {
  readonly rows = input.required<CompareRow[]>();
  readonly labelA = input.required<string>();
  readonly labelB = input.required<string>();
  readonly title = input.required<string>();

  protected readonly w = W;
  protected readonly labelW = LABEL_W;
  protected readonly colorA = SERIES_A;
  protected readonly colorB = SERIES_B;
  protected readonly height = computed(() => Math.max(1, this.rows().length) * ROW + 4);
  protected readonly bars = computed(() => {
    const track = W - LABEL_W - VALUE_W;
    const max = Math.max(1, ...this.rows().flatMap((r) => [r.a, r.b]));
    return this.rows().map((r, n) => ({
      ...r,
      short: r.label.length > 20 ? `${r.label.slice(0, 19)}…` : r.label,
      y: n * ROW,
      wa: r.a ? Math.max(2, (r.a / max) * track) : 0,
      wb: r.b ? Math.max(2, (r.b / max) * track) : 0,
    }));
  });
}
