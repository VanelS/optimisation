import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  inject,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { fmtDate, fmtNumber } from '../../../core/format';
import { IconComponent } from '../../../shared/icon.component';
import { ColumnFilter } from '../rows-explorer/column-filter';
import { ColumnPicker } from '../rows-explorer/column-picker';
import {
  ExplorerColumn,
  ExplorerFilter,
  ExplorerScope,
  Overrides,
  columnLabel,
  filterOf,
  groupsOf,
  isVisible,
  setVisibility,
  summarize,
  valueLabel,
  withFilter,
} from '../rows-explorer/explorer.model';

type Popover = { kind: 'filter'; column: ExplorerColumn } | { kind: 'columns' };
const POP_MARGIN = 12;

/**
 * Column tools of the categorization lines table, the same as the rows explorer's: column picker and group
 * switches, active filter chips, and one popover for a column filter (values with counts, text, range, empties).
 * The table's header buttons open a column's filter through `openFilter`.
 */
@Component({
  selector: 'hermes-column-tools',
  imports: [TranslatePipe, IconComponent, ColumnFilter, ColumnPicker],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './column-tools.html',
  styleUrl: './column-tools.scss',
})
export class ColumnTools {
  private readonly translate = inject(TranslateService);

  readonly runId = input.required<string>();
  readonly catalog = input.required<readonly ExplorerColumn[]>();
  readonly filters = input.required<readonly ExplorerFilter[]>();
  readonly overrides = input.required<Overrides>();
  readonly filtersChange = output<ExplorerFilter[]>();
  readonly overridesChange = output<Overrides>();

  /** The picker takes a mutable list. */
  protected readonly columns = computed(() => [...this.catalog()]);
  protected readonly groups = computed(() => groupsOf(this.catalog(), this.overrides()));
  protected readonly shownCount = computed(
    () => this.catalog().filter((c) => isVisible(c, this.overrides())).length,
  );
  /** Value counts of a column are taken from the rows the other column filters keep. */
  protected readonly scope = computed<ExplorerScope>(() => ({
    status: '',
    filters: this.filters(),
  }));

  protected readonly pop = signal<Popover | null>(null);
  private readonly popEl = viewChild<ElementRef<HTMLElement>>('popover');
  private anchor: HTMLElement | null = null;
  private closedAnchor: HTMLElement | null = null;
  private closedAt = 0;

  private t = (key: string, params?: Record<string, unknown>): string =>
    this.translate.instant(key, params) as string;

  protected label(name: string): string {
    return columnLabel(name, this.t);
  }

  private columnOf(name: string): ExplorerColumn | undefined {
    return this.catalog().find((c) => c.name === name);
  }

  protected chipText(f: ExplorerFilter): string {
    const kind = this.columnOf(f.column)?.kind ?? 'text';
    const s = summarize(f);
    const lang = this.translate.getCurrentLang() ?? 'fr';
    const bound = (v: number | string | null) =>
      v === null
        ? ''
        : kind === 'date'
          ? fmtDate(String(v), lang)
          : typeof v === 'number'
            ? fmtNumber(v, lang)
            : String(v);
    switch (s.kind) {
      case 'values': {
        const list = s.values.map((v) => valueLabel(kind, v, this.t)).join(', ');
        const more = s.more ? ` ${this.t('EXECUTIONS.EXPLORER.CHIP_MORE', { count: s.more })}` : '';
        return s.negated
          ? this.t('EXECUTIONS.EXPLORER.CHIP_NOT', { values: list + more })
          : list + more;
      }
      case 'contains':
        return this.t('EXECUTIONS.EXPLORER.CHIP_CONTAINS', { value: s.value });
      case 'range':
        if (s.min !== null && s.max !== null)
          return this.t('EXECUTIONS.EXPLORER.CHIP_BETWEEN', {
            min: bound(s.min),
            max: bound(s.max),
          });
        return s.min !== null
          ? this.t('EXECUTIONS.EXPLORER.CHIP_MIN', { min: bound(s.min) })
          : this.t('EXECUTIONS.EXPLORER.CHIP_MAX', { max: bound(s.max) });
      case 'empty':
        return this.t('EXECUTIONS.EXPLORER.CHIP_EMPTY');
      default:
        return this.t('EXECUTIONS.EXPLORER.CHIP_NOT_EMPTY');
    }
  }

  protected filterOf(column: string): ExplorerFilter | null {
    return filterOf(this.filters(), column);
  }

  protected applyFilter(column: string, filter: ExplorerFilter | null): void {
    this.filtersChange.emit(withFilter(this.filters(), column, filter));
    this.closePop();
  }

  protected clearFilters(): void {
    this.filtersChange.emit([]);
  }

  protected toggleGroup(columns: ExplorerColumn[], shown: number): void {
    this.overridesChange.emit(setVisibility(this.overrides(), columns, shown === 0));
  }

  // ---- popover ----
  openFilter(column: ExplorerColumn, event: Event): void {
    this.openPop({ kind: 'filter', column }, event.currentTarget as HTMLElement);
  }

  /** A chip reopens its column's filter, even for a column hidden from the table. */
  protected openChip(f: ExplorerFilter, event: Event): void {
    const column = this.columnOf(f.column) ?? {
      name: f.column,
      group: 'other',
      kind: 'text',
      default_visible: false,
    };
    this.openPop({ kind: 'filter', column }, event.currentTarget as HTMLElement);
  }

  protected openColumns(event: Event): void {
    this.openPop({ kind: 'columns' }, event.currentTarget as HTMLElement);
  }

  private openPop(state: Popover, anchor: HTMLElement): void {
    const el = this.popEl()?.nativeElement;
    if (!el) return;
    // The same button pressed while its popover was open: light dismiss already closed it.
    if (anchor === this.closedAnchor && performance.now() - this.closedAt < 300) return;
    this.anchor = anchor;
    this.pop.set(state);
    if (!el.matches(':popover-open')) el.showPopover();
    requestAnimationFrame(() => this.place());
  }

  /** Under its button, inside the window; above it when only that side has room (as in the rows explorer). */
  private place(): void {
    const el = this.popEl()?.nativeElement;
    const anchor = this.anchor;
    if (!el || !anchor || !el.matches(':popover-open')) return;
    el.style.maxHeight = '';
    const r = anchor.getBoundingClientRect();
    const w = el.offsetWidth;
    const h = el.offsetHeight;
    const below = window.innerHeight - r.bottom - 6 - POP_MARGIN;
    const above = r.top - 6 - POP_MARGIN;
    const under = h <= below || (h > above && below >= above);
    if (h > (under ? below : above))
      el.style.maxHeight = `${Math.max(160, under ? below : above)}px`;
    const height = Math.min(h, under ? below : above);
    const left = Math.min(Math.max(POP_MARGIN, r.left - 8), window.innerWidth - w - POP_MARGIN);
    el.style.left = `${Math.max(POP_MARGIN, left)}px`;
    el.style.top = `${under ? r.bottom + 6 : Math.max(POP_MARGIN, r.top - 6 - height)}px`;
  }

  protected onPopToggle(event: Event): void {
    if ((event as ToggleEvent).newState !== 'closed') return;
    this.closedAnchor = this.anchor;
    this.closedAt = performance.now();
    this.pop.set(null);
    this.anchor?.focus({ preventScroll: true });
    this.anchor = null;
  }

  protected closePop(): void {
    const el = this.popEl()?.nativeElement;
    if (el?.matches(':popover-open')) el.hidePopover();
  }
}
