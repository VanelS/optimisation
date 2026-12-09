import { Injectable, inject, signal } from '@angular/core';
import { toObservable } from '@angular/core/rxjs-interop';
import { TranslateService } from '@ngx-translate/core';

/** YYYY-MM of the previous month (the closing being worked on). */
export function previousMonth(now = new Date()): string {
  const d = new Date(now.getFullYear(), now.getMonth() - 1, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

@Injectable({ providedIn: 'root' })
export class PeriodService {
  private readonly translate = inject(TranslateService);
  readonly period = signal(previousMonth());
  readonly period$ = toObservable(this.period);

  setPeriod(period: string): void {
    if (/^\d{4}-\d{2}$/.test(period)) this.period.set(period);
  }

  /** The 12 months ending at the previous month, labelled in the UI language. */
  getLast12Months(now = new Date()): { value: string; label: string }[] {
    const locale = this.translate.getCurrentLang() === 'fr' ? 'fr-FR' : 'en-GB';
    return Array.from({ length: 12 }, (_, i) => {
      const d = new Date(now.getFullYear(), now.getMonth() - 1 - i, 1);
      const value = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
      const label = d.toLocaleDateString(locale, { month: 'long', year: 'numeric' });
      return { value, label: label.charAt(0).toUpperCase() + label.slice(1) };
    });
  }

  label(period = this.period()): string {
    return this.getLast12Months().find((m) => m.value === period)?.label ?? period;
  }
}
