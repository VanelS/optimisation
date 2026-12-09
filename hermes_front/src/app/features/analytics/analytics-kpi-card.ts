import { ChangeDetectionStrategy, Component, DestroyRef, effect, inject, input, signal, untracked } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { IconComponent, IconName } from '../../shared/icon.component';

const DURATION_MS = 800;

/** KPI tile with a coloured top border and an 800 ms count-up (instant with prefers-reduced-motion). */
@Component({
  selector: 'hermes-analytics-kpi-card',
  imports: [TranslatePipe, IconComponent, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[class]': "'card kpi tone-' + tone()" },
  template: `
    <span class="kpi-icon"><hermes-icon [name]="icon()" [size]="18" /></span>
    <span class="text">
      <span class="kpi-value" aria-hidden="true">{{ shown() | hNumber }}</span>
      <span class="sr-only">{{ value() | hNumber }}</span>
      <span class="kpi-label">{{ label() | translate }}</span>
    </span>
  `,
  styles: `
    :host {
      border-top: 3px solid var(--tone);
      min-width: 0;
    }
    :host(.tone-ok) {
      --tone: #16a34a;
      --tint: var(--ok-bg);
    }
    :host(.tone-ko) {
      --tone: #dc2626;
      --tint: var(--ko-bg);
    }
    :host(.tone-pending) {
      --tone: var(--violet-600);
      --tint: var(--violet-50);
    }
    :host(.tone-total) {
      --tone: var(--violet-900);
      --tint: var(--neutral-bg);
    }
    .kpi-icon {
      background: var(--tint);
      color: var(--tone);
    }
    .text {
      display: flex;
      flex-direction: column;
      min-width: 0;
    }
    .kpi-label {
      text-transform: uppercase;
      letter-spacing: 0.06em;
    }
  `,
})
export class AnalyticsKpiCard {
  readonly value = input.required<number>();
  readonly label = input.required<string>();
  readonly icon = input.required<IconName>();
  readonly tone = input<'ok' | 'ko' | 'pending' | 'total'>('total');

  protected readonly shown = signal(0);
  private frame = 0;

  constructor() {
    effect(() => {
      const target = this.value();
      untracked(() => this.animate(target));
    });
    inject(DestroyRef).onDestroy(() => cancelAnimationFrame(this.frame));
  }

  private animate(target: number): void {
    cancelAnimationFrame(this.frame);
    const from = this.shown();
    const reduce = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (reduce || from === target || typeof requestAnimationFrame !== 'function') {
      this.shown.set(target);
      return;
    }
    const start = performance.now();
    const step = (now: number) => {
      const t = Math.min(1, (now - start) / DURATION_MS);
      this.shown.set(Math.round(from + (target - from) * (1 - (1 - t) ** 3)));
      if (t < 1) this.frame = requestAnimationFrame(step);
    };
    this.frame = requestAnimationFrame(step);
  }
}
