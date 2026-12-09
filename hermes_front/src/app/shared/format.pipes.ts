import { Pipe, PipeTransform, inject } from '@angular/core';
import { TranslateService } from '@ngx-translate/core';
import { fmtBytes, fmtDate, fmtDateTime, fmtDuration, fmtNumber, humanize } from '../core/format';

// Impure on purpose: they follow the UI language without a reload.
abstract class LangPipe {
  protected readonly translate = inject(TranslateService);
  protected get lang(): string {
    return this.translate.getCurrentLang() ?? 'en';
  }
  protected tryKey(key: string, fallback: string): string {
    const t = this.translate.instant(key) as string;
    return t && t !== key ? t : fallback;
  }
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$/;

/** Any grid cell value → display text (numbers localized, ISO dates formatted, empty → —). */
@Pipe({ name: 'formatCell', pure: false })
export class FormatCellPipe extends LangPipe implements PipeTransform {
  transform(value: unknown): string {
    if (value === null || value === undefined || value === '') return '—';
    if (typeof value === 'number') return fmtNumber(value, this.lang);
    if (typeof value === 'boolean') return this.translate.instant(value ? 'COMMON.YES' : 'COMMON.NO') as string;
    if (typeof value === 'string' && ISO_DATE.test(value))
      return value.length > 10 ? fmtDateTime(value, this.lang) : fmtDate(value, this.lang);
    if (typeof value === 'object') return JSON.stringify(value);
    return String(value);
  }
}

/** snake_case key → translated label (LABELS.<key>) or humanized text. */
@Pipe({ name: 'formatLabel', pure: false })
export class FormatLabelPipe extends LangPipe implements PipeTransform {
  transform(key: string | null | undefined): string {
    return key ? this.tryKey(`LABELS.${key}`, humanize(key)) : '';
  }
}

/** Source name → translated label (SOURCES.<name>) or the raw name. */
@Pipe({ name: 'formatSource', pure: false })
export class FormatSourcePipe extends LangPipe implements PipeTransform {
  transform(name: string | null | undefined): string {
    return name ? this.tryKey(`SOURCES.${name}`, name) : '';
  }
}

@Pipe({ name: 'hDate', pure: false })
export class DatePipe extends LangPipe implements PipeTransform {
  transform(value: string | number | Date | null | undefined): string {
    return fmtDate(value, this.lang);
  }
}

@Pipe({ name: 'hDateTime', pure: false })
export class DateTimePipe extends LangPipe implements PipeTransform {
  transform(value: string | number | Date | null | undefined): string {
    return fmtDateTime(value, this.lang);
  }
}

@Pipe({ name: 'hNumber', pure: false })
export class NumberPipe extends LangPipe implements PipeTransform {
  transform(value: number | null | undefined): string {
    return fmtNumber(value, this.lang);
  }
}

@Pipe({ name: 'hDuration' })
export class DurationPipe implements PipeTransform {
  transform(seconds: number | null | undefined): string {
    return fmtDuration(seconds);
  }
}

@Pipe({ name: 'hBytes' })
export class BytesPipe implements PipeTransform {
  transform(bytes: number | null | undefined): string {
    return fmtBytes(bytes);
  }
}

export const FORMAT_PIPES = [
  FormatCellPipe,
  FormatLabelPipe,
  FormatSourcePipe,
  DatePipe,
  DateTimePipe,
  NumberPipe,
  DurationPipe,
  BytesPipe,
] as const;
