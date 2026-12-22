import { ChangeDetectionStrategy, Component, computed, input, linkedSignal, output } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../format.pipes';
import { IconComponent } from '../icon.component';
import { FILTER_FAMILY, RuleColumn, RuleColumnFilter } from './rules-filter';

/** One value a column offers: what is shown for it, and the number of rules that carry it (null: none any more). */
export interface FilterOption {
  value: string;
  label: string;
  count: number | null;
}

/**
 * Filter of one column of the rules list, shown in the table's popover: the format of the results table's column
 * filter (same markup, same words), fed with the rules already on the page instead of a request per column.
 */
@Component({
  selector: 'hermes-rule-column-filter',
  imports: [TranslatePipe, IconComponent, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './rule-column-filter.html',
  styleUrl: './rule-column-filter.scss',
})
export class RuleColumnFilterPanel {
  readonly column = input.required<RuleColumn>();
  readonly label = input.required<string>();
  /** Values of the column among the rules the other filters keep (columns filtered by values). */
  readonly options = input<FilterOption[]>([]);
  readonly current = input<RuleColumnFilter | null>(null);
  readonly applied = output<RuleColumnFilter | null>();
  readonly cancelled = output<void>();

  protected readonly family = computed(() => FILTER_FAMILY[this.column()]);
  protected readonly checked = linkedSignal<ReadonlySet<string>>(() => {
    const f = this.current();
    return new Set(f && (f.op === 'in' || f.op === 'not_in') ? f.values : []);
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
  /** Starts empty for each column the popover is opened on. */
  protected readonly search = linkedSignal(() => {
    this.column();
    return '';
  });

  /** A ticked value stays listed, first, even when the other filters leave no rule for it. */
  private readonly all = computed<FilterOption[]>(() => {
    const offered = this.options();
    const known = new Set(offered.map((o) => o.value));
    const ticked = [...this.checked()].filter((value) => !known.has(value)).map((value) => ({ value, label: value, count: null }));
    return [...ticked, ...offered];
  });
  protected readonly shown = computed(() => {
    const query = this.search().trim().toLowerCase();
    return query ? this.all().filter((o) => o.label.toLowerCase().includes(query)) : this.all();
  });
  protected readonly maxCount = computed(() => Math.max(1, ...this.all().map((o) => o.count ?? 0)));

  protected toggle(value: string): void {
    const next = new Set(this.checked());
    if (!next.delete(value)) next.add(value);
    this.checked.set(next);
  }

  /** Ticks or unticks the values shown: the ones a search hides keep their state. */
  protected checkAll(on: boolean): void {
    const next = new Set(this.checked());
    for (const o of this.shown()) {
      if (on) next.add(o.value);
      else next.delete(o.value);
    }
    this.checked.set(next);
  }

  protected barWidth(o: FilterOption): string {
    return o.count === null ? '0%' : `${Math.max(4, (o.count / this.maxCount()) * 100)}%`;
  }

  protected apply(): void {
    this.applied.emit(this.build());
  }

  private build(): RuleColumnFilter | null {
    const column = this.column();
    if (this.family() === 'values') {
      // In the order the list offers them, whatever the order of the clicks.
      const values = this.all()
        .map((o) => o.value)
        .filter((value) => this.checked().has(value));
      return values.length ? { column, op: this.exclude() ? 'not_in' : 'in', values } : null;
    }
    if (this.family() === 'contains') {
      const value = this.text().trim();
      return value ? { column, op: 'contains', value } : null;
    }
    const read = (raw: string): number | null => (raw.trim() && Number.isFinite(Number(raw)) ? Number(raw) : null);
    const min = read(this.min());
    const max = read(this.max());
    return min === null && max === null ? null : { column, op: 'between', min, max };
  }
}
