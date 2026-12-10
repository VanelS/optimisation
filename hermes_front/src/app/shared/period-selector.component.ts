import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { PeriodService } from '../services/period.service';
import { IconComponent } from './icon.component';

/** "Closing · November 2026" month picker (12 previous months). */
@Component({
  selector: 'app-period-selector',
  imports: [IconComponent, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<label class="wrap">
    <hermes-icon name="calendar" [size]="14" />
    <span class="prefix">{{ 'TOPBAR.CLOSING' | translate }} ·</span>
    <select [value]="period.period()" (change)="period.setPeriod($any($event.target).value)">
      @for (m of months(); track m.value) {
        <option [value]="m.value" [selected]="m.value === period.period()">{{ m.label }}</option>
      }
    </select>
    <hermes-icon name="chevron-down" [size]="12" class="chev" />
  </label>`,
  styles: `
    .wrap {
      position: relative;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      height: 32px;
      padding: 0 10px;
      border-radius: var(--radius);
      background: rgba(255, 255, 255, 0.7);
      border: 1px solid var(--border);
      color: var(--body);
      font-size: var(--text-xs);
      cursor: pointer;
    }
    .prefix {
      white-space: nowrap;
    }
    select {
      appearance: none;
      border: none;
      background: transparent;
      font: 500 var(--text-xs) var(--font-body);
      color: var(--ink);
      padding-right: 14px;
      cursor: pointer;
    }
    select:focus {
      outline: none;
    }
    .wrap:focus-within {
      border-color: var(--violet-600);
      box-shadow: 0 0 0 3px var(--violet-50);
    }
    .chev {
      position: absolute;
      right: 8px;
      pointer-events: none;
      color: var(--muted);
    }
  `,
})
export class PeriodSelectorComponent {
  protected readonly period = inject(PeriodService);
  private readonly lang = toSignal(inject(TranslateService).onLangChange);
  protected readonly months = computed(() => {
    this.lang();
    return this.period.getLast12Months();
  });
}
