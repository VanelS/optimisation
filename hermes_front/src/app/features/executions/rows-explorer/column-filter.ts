import { HttpErrorResponse } from '@angular/common/http';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  linkedSignal,
  output,
  signal,
  untracked,
} from '@angular/core';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { Subscription } from 'rxjs';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import {
  ExplorerColumn,
  ExplorerFilter,
  ExplorerScope,
  ExplorerValues,
  FilterValue,
  filterableKind,
  scopeParams,
  valueLabel,
} from './explorer.model';
import { RowsExplorerApi } from './rows-explorer.service';

type Mode = 'values' | 'contains' | 'range' | 'empty' | 'not_empty';
interface Option {
  key: string;
  value: FilterValue;
  label: string;
  count: number | null;
}

const EMPTY_KEY = '\u0000empty';
const VALUES_LIMIT = 50;
const SEARCH_DELAY_MS = 250;

const keyOf = (v: FilterValue): string => (v === null ? EMPTY_KEY : String(v));

function initialMode(filter: ExplorerFilter | null, family: 'values' | 'range'): Mode {
  if (!filter) return family;
  if (filter.op === 'in' || filter.op === 'not_in') return 'values';
  if (filter.op === 'between') return 'range';
  return filter.op;
}

/** Filter of one column, shown in the table's popover: value list with counts, text, range or empties. */
@Component({
  selector: 'hermes-column-filter',
  imports: [TranslatePipe, ...FORMAT_PIPES, IconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './column-filter.html',
  styleUrl: './column-filter.scss',
})
export class ColumnFilter {
  private readonly api = inject(RowsExplorerApi);
  private readonly translate = inject(TranslateService);

  readonly runId = input.required<string>();
  readonly column = input.required<ExplorerColumn>();
  readonly label = input.required<string>();
  readonly current = input<ExplorerFilter | null>(null);
  /** Rows the value counts are taken from: this column's own filter is left out by the back. */
  readonly scope = input.required<ExplorerScope>();
  readonly applied = output<ExplorerFilter | null>();
  readonly cancelled = output<void>();

  protected readonly family = computed(() => filterableKind(this.column().kind));
  protected readonly isText = computed(() => this.column().kind === 'text');
  protected readonly isDate = computed(() => this.column().kind === 'date');
  protected readonly mode = linkedSignal<Mode>(() => initialMode(this.current(), this.family()));
  protected readonly modes = computed<Mode[]>(() =>
    this.family() === 'range'
      ? ['range', 'empty', 'not_empty']
      : this.isText()
        ? ['values', 'contains', 'empty', 'not_empty']
        : ['values', 'empty', 'not_empty'],
  );

  protected readonly checked = linkedSignal<Map<string, FilterValue>>(() => {
    const f = this.current();
    return new Map(f && (f.op === 'in' || f.op === 'not_in') ? f.values.map((v) => [keyOf(v), v]) : []);
  });
  protected readonly exclude = linkedSignal(() => this.current()?.op === 'not_in');
  protected readonly text = linkedSignal(() => {
    const f = this.current();
    return f?.op === 'contains' ? f.value : '';
  });
  protected readonly min = linkedSignal(() => {
    const f = this.current();
    return f?.op === 'between' && f.min !== null ? String(f.min) : '';
  });
  protected readonly max = linkedSignal(() => {
    const f = this.current();
    return f?.op === 'between' && f.max !== null ? String(f.max) : '';
  });

  protected readonly search = signal('');
  private readonly query = signal('');
  protected readonly values = signal<ExplorerValues | null>(null);
  protected readonly loading = signal(false);
  protected readonly failed = signal(false);
  private sub?: Subscription;
  private timer?: ReturnType<typeof setTimeout>;

  /** Ticked values stay listed even when they fall outside the most frequent ones. */
  protected readonly options = computed<Option[]>(() => {
    const kind = this.column().kind;
    const t = (key: string) => this.translate.instant(key) as string;
    const data = this.values();
    const listed: Option[] = (data?.values ?? []).map((v) => ({
      key: keyOf(v.value as FilterValue),
      value: v.value as FilterValue,
      label: valueLabel(kind, v.value, t),
      count: v.count,
    }));
    const seen = new Set(listed.map((o) => o.key));
    const ticked = [...this.checked()]
      .filter(([key]) => key !== EMPTY_KEY && !seen.has(key))
      .map(([key, value]) => ({ key, value, label: valueLabel(kind, value, t), count: null }));
    const empty: Option[] =
      data && data.empty > 0 && !this.query()
        ? [{ key: EMPTY_KEY, value: null, label: t('EXECUTIONS.EXPLORER.EMPTY_VALUE'), count: data.empty }]
        : [];
    return [...ticked, ...listed, ...empty];
  });
  protected readonly maxCount = computed(() => Math.max(1, ...this.options().map((o) => o.count ?? 0)));

  constructor() {
    effect(() => {
      if (this.mode() !== 'values') return;
      const runId = this.runId();
      const column = this.column().name;
      const params = { ...scopeParams(this.scope(), column), column, search: this.query() || null, limit: VALUES_LIMIT };
      untracked(() => this.load(runId, params));
    });
    inject(DestroyRef).onDestroy(() => {
      this.sub?.unsubscribe();
      clearTimeout(this.timer);
    });
  }

  private load(runId: string, params: Record<string, string | number | null>): void {
    this.sub?.unsubscribe();
    this.loading.set(true);
    this.failed.set(false);
    this.sub = this.api.values(runId, params).subscribe({
      next: (v) => {
        this.values.set(v);
        this.loading.set(false);
      },
      error: (_: HttpErrorResponse) => {
        this.loading.set(false);
        this.failed.set(true);
      },
    });
  }

  protected onSearch(value: string): void {
    this.search.set(value);
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.query.set(value.trim()), SEARCH_DELAY_MS);
  }

  protected isChecked(o: Option): boolean {
    return this.checked().has(o.key);
  }

  protected toggle(o: Option): void {
    this.checked.update((m) => {
      const next = new Map(m);
      if (!next.delete(o.key)) next.set(o.key, o.value);
      return next;
    });
  }

  protected checkAll(on: boolean): void {
    this.checked.update((m) => {
      const next = new Map(m);
      for (const o of this.options()) {
        if (on) next.set(o.key, o.value);
        else next.delete(o.key);
      }
      return next;
    });
  }

  protected barWidth(o: Option): string {
    return o.count === null ? '0%' : `${Math.max(4, (o.count / this.maxCount()) * 100)}%`;
  }

  protected apply(): void {
    this.applied.emit(this.build());
  }

  protected clear(): void {
    this.applied.emit(null);
  }

  private build(): ExplorerFilter | null {
    const column = this.column().name;
    switch (this.mode()) {
      case 'values': {
        const values = [...this.checked().values()];
        return values.length ? { column, op: this.exclude() ? 'not_in' : 'in', values } : null;
      }
      case 'contains': {
        const value = this.text().trim();
        return value ? { column, op: 'contains', value } : null;
      }
      case 'range': {
        const read = (raw: string): number | string | null => {
          const v = raw.trim();
          if (!v) return null;
          return this.isDate() ? v : Number.isFinite(Number(v)) ? Number(v) : null;
        };
        const min = read(this.min());
        const max = read(this.max());
        return min === null && max === null ? null : { column, op: 'between', min, max };
      }
      default:
        return { column, op: this.mode() as 'empty' | 'not_empty' };
    }
  }
}
