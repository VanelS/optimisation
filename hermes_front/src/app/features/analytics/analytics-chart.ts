import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { axisTicks } from './analytics-logic';

export interface ChartPoint {
  label: string;
  detail?: string;
  ok: number;
  ko: number;
  pending: number;
}

const W = 800;
const H = 300;
const PAD = { l: 64, r: 20, t: 16, b: 34 };
const MAX_X_LABELS = 8;
const SERIES = [
  { key: 'ok', label: 'STATUS.OK' },
  { key: 'ko', label: 'STATUS.KO' },
  { key: 'pending', label: 'STATUS.PENDING' },
] as const;

/** OK / KO / Pending line + area chart (SVG 800×300) with hover tooltip and an accessible data table. */
@Component({
  selector: 'hermes-analytics-chart',
  imports: [TranslatePipe, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="plot">
      <svg
        [attr.viewBox]="'0 0 ' + w + ' ' + h"
        role="img"
        [attr.aria-label]="title() + ' — ' + ('ANALYTICS.CHART.POINTS' | translate: { count: points().length })"
        (mouseleave)="hover.set(null)"
      >
        @for (t of geo().ticks; track t.v) {
          <line class="grid" [attr.x1]="pad.l" [attr.x2]="w - pad.r" [attr.y1]="t.y" [attr.y2]="t.y" />
          <text class="axis" [attr.x]="pad.l - 8" [attr.y]="t.y + 4" text-anchor="end">{{ t.v | hNumber }}</text>
        }
        @for (s of geo().series; track s.key) {
          <path class="area s-{{ s.key }}" [attr.d]="s.area" />
          <path class="line s-{{ s.key }}" [attr.d]="s.line" />
          @for (p of s.dots; track $index) {
            <circle class="dot s-{{ s.key }}" [attr.cx]="p.x" [attr.cy]="p.y" [attr.r]="hover() === $index ? 5 : 3.5" />
          }
        }
        @for (l of geo().labels; track l.i) {
          <text class="axis" [attr.x]="l.x" [attr.y]="h - 10" text-anchor="middle">{{ l.text }}</text>
        }
        @if (hover() !== null) {
          <line class="cursor" [attr.x1]="geo().xs[hover()!]" [attr.x2]="geo().xs[hover()!]" [attr.y1]="pad.t" [attr.y2]="h - pad.b" />
        }
        @for (x of geo().xs; track $index) {
          <rect
            class="band"
            [attr.x]="x - geo().band / 2"
            [attr.y]="pad.t"
            [attr.width]="geo().band"
            [attr.height]="h - pad.t - pad.b"
            (mouseenter)="hover.set($index)"
          />
        }
      </svg>
      @if (hover() !== null) {
        @let p = points()[hover()!];
        <div class="tip" [style.left.%]="(geo().xs[hover()!] / w) * 100" [class.flip]="geo().xs[hover()!] > w * 0.7">
          <strong>{{ p.label }}</strong>
          @if (p.detail) {
            <span class="muted">{{ p.detail }}</span>
          }
          @for (s of series; track s.key) {
            <span class="tip-row"><i class="sw s-{{ s.key }}"></i>{{ s.label | translate }} <b>{{ p[s.key] | hNumber }}</b></span>
          }
        </div>
      }
    </div>
    <ul class="legend">
      @for (s of series; track s.key) {
        <li><i class="sw s-{{ s.key }}"></i>{{ s.label | translate }}</li>
      }
    </ul>
    <table class="sr-only">
      <caption>{{ title() }}</caption>
      <thead>
        <tr>
          <th scope="col">{{ 'ANALYTICS.CHART.POINT' | translate }}</th>
          @for (s of series; track s.key) {
            <th scope="col">{{ s.label | translate }}</th>
          }
        </tr>
      </thead>
      <tbody>
        @for (p of points(); track $index) {
          <tr>
            <th scope="row">{{ p.label }} {{ p.detail }}</th>
            <td>{{ p.ok }}</td>
            <td>{{ p.ko }}</td>
            <td>{{ p.pending }}</td>
          </tr>
        }
      </tbody>
    </table>
  `,
  styles: `
    :host {
      display: block;
      --c-ok: #16a34a;
      --c-ko: #dc2626;
      --c-pending: #f59e0b;
    }
    .plot {
      position: relative;
    }
    svg {
      display: block;
      width: 100%;
      height: auto;
      overflow: visible;
    }
    .grid {
      stroke: var(--border);
      stroke-dasharray: 4 4;
    }
    .axis {
      font: 500 11px var(--font-mono);
      fill: var(--muted);
    }
    .line {
      fill: none;
      stroke-width: 2.2;
      stroke-linejoin: round;
    }
    path.area {
      stroke: none;
      opacity: 0.12;
    }
    .s-ok {
      stroke: var(--c-ok);
      fill: var(--c-ok);
      background: var(--c-ok);
    }
    .s-ko {
      stroke: var(--c-ko);
      fill: var(--c-ko);
      background: var(--c-ko);
    }
    .s-pending {
      stroke: var(--c-pending);
      fill: var(--c-pending);
      background: var(--c-pending);
    }
    .line.s-ok,
    .line.s-ko,
    .line.s-pending {
      fill: none;
    }
    .dot {
      stroke: #fff;
      stroke-width: 1.5;
    }
    .cursor {
      stroke: var(--violet-300);
      stroke-width: 1;
    }
    .band {
      fill: transparent;
      cursor: crosshair;
    }
    .tip {
      position: absolute;
      top: 8px;
      transform: translateX(12px);
      display: flex;
      flex-direction: column;
      gap: 3px;
      min-width: 170px;
      padding: 10px 12px;
      border-radius: var(--radius);
      background: var(--surface);
      border: 1px solid var(--border);
      box-shadow: var(--shadow);
      font-size: var(--text-xs);
      pointer-events: none;
      z-index: 2;
    }
    .tip.flip {
      transform: translateX(calc(-100% - 12px));
    }
    .tip-row {
      display: flex;
      align-items: center;
      gap: 6px;
    }
    .tip-row b {
      margin-left: auto;
      font-family: var(--font-mono);
    }
    .sw {
      display: inline-block;
      width: 10px;
      height: 10px;
      border-radius: 3px;
    }
    .legend {
      display: flex;
      justify-content: center;
      gap: 18px;
      margin: 8px 0 0;
      padding: 0;
      list-style: none;
      font-size: var(--text-xs);
      color: var(--body);
    }
    .legend li {
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }
  `,
})
export class AnalyticsChart {
  readonly points = input.required<ChartPoint[]>();
  readonly title = input.required<string>();

  protected readonly w = W;
  protected readonly h = H;
  protected readonly pad = PAD;
  protected readonly series = SERIES;
  protected readonly hover = signal<number | null>(null);

  protected readonly geo = computed(() => {
    const pts = this.points();
    const n = pts.length;
    const iw = W - PAD.l - PAD.r;
    const ih = H - PAD.t - PAD.b;
    const ticks = axisTicks(Math.max(0, ...pts.flatMap((p) => [p.ok, p.ko, p.pending])));
    const top = ticks[ticks.length - 1];
    const xs = pts.map((_, i) => (n === 1 ? PAD.l + iw / 2 : PAD.l + (i * iw) / (n - 1)));
    const y = (v: number) => PAD.t + ih - (v / top) * ih;
    const stride = Math.ceil(n / MAX_X_LABELS);
    return {
      xs,
      band: n > 1 ? iw / (n - 1) : iw,
      ticks: ticks.map((v) => ({ v, y: y(v) })),
      labels: pts.flatMap((p, i) => (i % stride === 0 ? [{ i, x: xs[i], text: p.label }] : [])),
      series: SERIES.map(({ key }) => {
        const dots = pts.map((p, i) => ({ x: xs[i], y: y(p[key]) }));
        const line = dots.map((d, i) => `${i ? 'L' : 'M'}${d.x.toFixed(1)},${d.y.toFixed(1)}`).join('');
        const base = y(0).toFixed(1);
        return { key, dots, line, area: n ? `${line}L${xs[n - 1].toFixed(1)},${base}L${xs[0].toFixed(1)},${base}Z` : '' };
      }),
    };
  });
}
