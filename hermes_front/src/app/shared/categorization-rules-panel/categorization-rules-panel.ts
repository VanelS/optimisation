import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { merge, scan } from 'rxjs';
import { CategorizationRule } from '../../core/categorization-expression';
import { Translate, conditionsExpression, conditionsText } from '../../core/rule-sentence';
import { RuleChange, offeredColumns, sampleValues } from '../../core/rules-draft';
import { FORMAT_PIPES } from '../format.pipes';
import { IconComponent } from '../icon.component';
import { SpinnerComponent } from '../spinner.component';
import { PreviewState, RuleBuilderDialog } from './rule-builder-dialog';
import { FilterOption, RuleColumnFilterPanel } from './rule-column-filter';
import {
  ACTIVE,
  FILTER_FAMILY,
  RuleColumn,
  RuleColumnFilter,
  RuleFilters,
  RuleReadings,
  ValueColumn,
  filterRules,
  hasFilters,
  prunedFilters,
  valueCounts,
  withColumnFilter,
} from './rules-filter';

export type { PreviewState } from './rule-builder-dialog';

/** hermes_back `CategorizationRuleActivityResponse` (fields read here). */
export interface RuleActivityResponse {
  rule_activity: {
    rows_evaluated: number;
    rows_with_hit: number;
    rules: { rule_id: number; pass: number; hits: number; exclusive_hits: number; conflict_partners: number; overlap_partners: number }[];
    summary: {
      active_rules: number;
      rules_without_hit: number;
      rules_with_overlap: number;
      rules_in_conflict: number;
    };
  };
  run_id: string | null;
  file: string | null;
  total_rows: number;
}

/** hermes_back `ColumnsValidationResponse` (fields read here). */
export interface ColumnsValidation {
  rule_columns: string[];
  od_columns: string[];
  columns_ok: string[];
  columns_missing: string[];
  columns_unused: string[];
  dry_run?: { sample_size: number; matched: number; coverage_pct: number; conflicts: number } | null;
  /** First rows of the last file loaded (columns of the rules): values the builder offers. */
  sample_rows?: Record<string, string>[];
}

/** A run the hits can be counted on. */
export interface RunOption {
  run_id: string;
  label: string;
}

/** `rules` null: the rules shown; a list: these rules (one being edited). `runId` null: the latest data. */
export interface PreviewRequest {
  rules: CategorizationRule[] | null;
  runId: string | null;
}

/** Columns the user may hide; the number and the actions always stay. */
export const OPTIONAL_COLUMNS = ['macro', 'submacro', 'conditions', 'hits', 'status'] as const;
export type OptionalColumn = (typeof OPTIONAL_COLUMNS)[number];

const COLUMNS_KEY = 'hermes.rules-columns.';
/** Space kept between the filter popover and the edges of the window. */
const POP_MARGIN = 12;
/** Values a filter chip spells out before "+n". */
const CHIP_VALUES = 2;

/** A column of the table: its filter, its header, and the optional column it is (the number always stays). */
interface HeaderColumn {
  key: RuleColumn;
  label: string;
  numeric: boolean;
  optional: OptionalColumn | null;
}
const HEADER: readonly HeaderColumn[] = [
  { key: 'id', label: 'CONTROLS.CATEGORIZATION_RULES.ID', numeric: true, optional: null },
  { key: 'macro', label: 'CONTROLS.CATEGORIZATION_RULES.MACRO', numeric: false, optional: 'macro' },
  { key: 'submacro', label: 'CONTROLS.CATEGORIZATION_RULES.SUBMACRO', numeric: false, optional: 'submacro' },
  { key: 'conditions', label: 'CONTROLS.CATEGORIZATION_RULES.CONDITIONS', numeric: false, optional: 'conditions' },
  { key: 'hits', label: 'CONTROLS.CATEGORIZATION_RULES.HITS', numeric: true, optional: 'hits' },
  { key: 'status', label: 'CONTROLS.CATEGORIZATION_RULES.ENABLED', numeric: false, optional: 'status' },
];
const labelOf = (column: RuleColumn): string => HEADER.find((c) => c.key === column)!.label;

interface RuleHits {
  hits: number;
  conflicts: number;
}

let nextId = 0;

/**
 * Review / filter / export / enable / add / edit / delete categorization rules, one by one or several at once,
 * with the hits of a run. Each column is filtered from its header, in the format of the results table. Presentational: nothing is saved here, the parent keeps the draft and calls the API.
 */
@Component({
  selector: 'hermes-categorization-rules-panel',
  imports: [TranslatePipe, IconComponent, SpinnerComponent, RuleBuilderDialog, RuleColumnFilterPanel, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './categorization-rules-panel.html',
  styleUrl: './categorization-rules-panel.scss',
})
export class CategorizationRulesPanel {
  /** The rules shown: the draft when there is one, else the champion's. */
  readonly rules = input.required<CategorizationRule[]>();
  /** Rows the draft added or changed. */
  readonly changes = input<ReadonlyMap<number, RuleChange>>(new Map());
  readonly activity = input<RuleActivityResponse | null>(null);
  readonly previewState = input<PreviewState>('idle');
  readonly previewError = input<string | null>(null);
  readonly columnsCheck = input<ColumnsValidation | null>(null);
  readonly checkingColumns = input(false);
  /** Columns and sample values of the data, for the builder (asked with `suggestionsRequested`). */
  readonly suggestions = input<ColumnsValidation | null>(null);
  readonly runs = input<RunOption[]>([]);
  /** True while the parent downloads the export. */
  readonly exporting = input(false);
  /** The export writes the champion's rules: it waits until the draft is saved. */
  readonly draftActive = input(false);
  /** Remembers the columns chosen, per control. */
  readonly storageKey = input('');

  readonly toggled = output<{ ruleIds: number[]; enabled: boolean }>();
  readonly saved = output<{ rule: CategorizationRule; isNew: boolean }>();
  readonly removed = output<number[]>();
  readonly previewRequested = output<PreviewRequest>();
  readonly columnsCheckRequested = output<void>();
  readonly suggestionsRequested = output<void>();
  /** Numbers of the rules shown (the filtered result), for the parent to export. */
  readonly exportRequested = output<number[]>();

  private readonly translate = inject(TranslateService);
  /** Changes each time the texts of the interface do: another language, or the texts of this one arriving late. */
  private readonly texts = toSignal(merge(this.translate.onLangChange, this.translate.onTranslationChange).pipe(scan((n) => n + 1, 0)), {
    initialValue: 0,
  });

  protected readonly id = `cat-rules-${nextId++}`;
  protected readonly optionalColumns = OPTIONAL_COLUMNS;
  /** The column chooser names a column as its header does. */
  protected readonly columnLabels: Record<OptionalColumn, string> = {
    macro: 'CONTROLS.CATEGORIZATION_RULES.MACRO',
    submacro: 'CONTROLS.CATEGORIZATION_RULES.SUBMACRO',
    conditions: 'CONTROLS.CATEGORIZATION_RULES.CONDITIONS',
    hits: 'CONTROLS.CATEGORIZATION_RULES.HITS',
    status: 'CONTROLS.CATEGORIZATION_RULES.ENABLED',
  };
  protected readonly query = signal('');
  /** At most one filter per column, set from the column's header. */
  protected readonly columnFilters = signal<RuleColumnFilter[]>([]);
  /** The column whose filter is open in the popover. */
  protected readonly pop = signal<{ column: RuleColumn } | null>(null);
  private readonly popEl = viewChild<ElementRef<HTMLElement>>('popover');
  private anchor: HTMLElement | null = null;
  private closedAnchor: HTMLElement | null = null;
  private closedAt = 0;
  protected readonly run = signal('');
  protected readonly editing = signal<{ rule: CategorizationRule | null } | null>(null);
  protected readonly selected = signal<ReadonlySet<number>>(new Set());
  protected readonly hidden = signal<ReadonlySet<OptionalColumn>>(new Set());

  protected readonly filters = computed<RuleFilters>(() => ({ query: this.query(), columns: this.columnFilters() }));
  /** What the filters read beyond the rule itself: the text shown for its conditions, its hits on the run counted. */
  private readonly readings: RuleReadings = {
    shown: (rule) => this.summaries().get(rule.rule_id)?.text ?? '',
    hits: (rule) => this.hits().get(rule.rule_id)?.hits ?? null,
  };
  /** What each rule tests, as the builder says it, and its logical expression (the tooltip). */
  protected readonly summaries = computed(() => {
    this.texts();
    const t: Translate = (key, params) => this.t(key, params);
    return new Map(
      this.rules().map((r) => [r.rule_id, { text: conditionsText(r.conditions, t), expression: conditionsExpression(r.conditions) }]),
    );
  });
  protected readonly filtered = computed(() => filterRules(this.rules(), this.filters(), this.readings));
  protected readonly filtering = computed(() => hasFilters(this.filters()));
  protected readonly enabledCount = computed(() => this.rules().filter((r) => r.enabled !== false).length);
  protected readonly hits = computed(() => {
    const map = new Map<number, RuleHits>();
    for (const r of this.activity()?.rule_activity.rules ?? []) {
      const prev = map.get(r.rule_id) ?? { hits: 0, conflicts: 0 };
      map.set(r.rule_id, { hits: prev.hits + r.hits, conflicts: Math.max(prev.conflicts, r.conflict_partners) });
    }
    return map;
  });
  protected readonly coverage = computed(() => {
    const a = this.activity()?.rule_activity;
    return a && a.rows_evaluated ? (a.rows_with_hit / a.rows_evaluated) * 100 : null;
  });
  /** Selected rules among those shown: a rule a filter hides is never changed by a batch action. */
  protected readonly selectedShown = computed(() => this.filtered().filter((r) => this.selected().has(r.rule_id)));
  protected readonly allShownSelected = computed(() => this.filtered().length > 0 && this.selectedShown().length === this.filtered().length);
  protected readonly columnCount = computed(() => 3 + OPTIONAL_COLUMNS.length - this.hidden().size);
  protected readonly headerColumns = computed(() => HEADER.filter((c) => c.optional === null || !this.hidden().has(c.optional)));
  /** Values the open filter offers: the ones of its column among the rules the other filters keep. */
  protected readonly popOptions = computed<FilterOption[]>(() => {
    const column = this.pop()?.column;
    this.texts();
    if (!column || FILTER_FAMILY[column] !== 'values') return [];
    return valueCounts(this.rules(), this.filters(), column as ValueColumn, this.readings).map((v) => ({
      value: v.value,
      label: this.valueLabel(column, v.value),
      count: v.count,
    }));
  });
  protected readonly builderColumns = computed(() =>
    offeredColumns(this.rules(), (this.suggestions() ?? this.columnsCheck())?.od_columns ?? []),
  );
  protected readonly builderSamples = computed(() => sampleValues((this.suggestions() ?? this.columnsCheck())?.sample_rows ?? []));
  protected readonly editingHits = computed(() => {
    const editing = this.editing();
    // A rule the count did not include (added or disabled since) has no figure: 0 would read as "matches nothing".
    return editing?.rule ? (this.hits().get(editing.rule.rule_id)?.hits ?? null) : null;
  });

  constructor() {
    // A new version of the rules may no longer have a macro or a sub-macro a filter names: an orphan filter would hide everything.
    effect(() => {
      const rules = this.rules();
      untracked(() => {
        const kept = prunedFilters(this.columnFilters(), rules);
        if (kept !== this.columnFilters()) this.columnFilters.set(kept);
      });
    });
    // A rule that left the list leaves the selection.
    effect(() => {
      const known = new Set(this.rules().map((r) => r.rule_id));
      untracked(() => {
        const kept = [...this.selected()].filter((id) => known.has(id));
        if (kept.length !== this.selected().size) this.selected.set(new Set(kept));
      });
    });
    // Once the draft is saved or given up nothing stays checked: the next batch action starts from an empty selection.
    let hadDraft = false;
    effect(() => {
      const draft = this.draftActive();
      untracked(() => {
        if (hadDraft && !draft) this.clearSelection();
        hadDraft = draft;
      });
    });
    effect(() => {
      const key = this.storageKey();
      untracked(() => this.hidden.set(readHidden(key)));
    });
  }

  protected shows(column: OptionalColumn): boolean {
    return !this.hidden().has(column);
  }

  protected toggleColumn(column: OptionalColumn): void {
    const next = new Set(this.hidden());
    if (next.has(column)) next.delete(column);
    else next.add(column);
    this.hidden.set(next);
    storeHidden(this.storageKey(), next);
  }

  protected resetFilters(): void {
    this.query.set('');
    this.columnFilters.set([]);
  }

  // ---- filter of a column ----

  protected readonly labelOf = labelOf;

  protected filterOf(column: RuleColumn): RuleColumnFilter | null {
    return this.columnFilters().find((f) => f.column === column) ?? null;
  }

  protected applyFilter(column: RuleColumn, filter: RuleColumnFilter | null): void {
    this.columnFilters.update((filters) => withColumnFilter(filters, column, filter));
    this.closePop();
  }

  /** A value as the column shows it: the status in words, an absent sub-macro as "(empty)". */
  private valueLabel(column: RuleColumn, value: string): string {
    if (column === 'status') return this.t(value === ACTIVE ? 'CONTROLS.RULES.ACTIVE' : 'CONTROLS.RULES.INACTIVE');
    return value === '' ? this.t('EXECUTIONS.EXPLORER.EMPTY_VALUE') : value;
  }

  /** What a chip says of its filter, in the words of the results table. */
  protected chipText(f: RuleColumnFilter): string {
    switch (f.op) {
      case 'in':
      case 'not_in': {
        const named = f.values.slice(0, CHIP_VALUES).map((v) => this.valueLabel(f.column, v));
        const more = f.values.length - named.length;
        const values = named.join(', ') + (more > 0 ? ` ${this.t('EXECUTIONS.EXPLORER.CHIP_MORE', { count: more })}` : '');
        return f.op === 'not_in' ? this.t('EXECUTIONS.EXPLORER.CHIP_NOT', { values }) : values;
      }
      case 'contains':
        return this.t('EXECUTIONS.EXPLORER.CHIP_CONTAINS', { value: f.value });
      case 'between':
        if (f.min !== null && f.max !== null) return this.t('EXECUTIONS.EXPLORER.CHIP_BETWEEN', { min: f.min, max: f.max });
        return f.min !== null ? this.t('EXECUTIONS.EXPLORER.CHIP_MIN', { min: f.min }) : this.t('EXECUTIONS.EXPLORER.CHIP_MAX', { max: f.max });
    }
  }

  private t(key: string, params?: Record<string, unknown>): string {
    return this.translate.instant(key, params) as string;
  }

  /** From a header's funnel or from a chip: the chip also reaches the filter of a column hidden from the table. */
  protected openFilter(column: RuleColumn, event: Event): void {
    const el = this.popEl()?.nativeElement;
    const anchor = event.currentTarget as HTMLElement;
    // The same button pressed while its popover was open: light dismiss already closed it.
    if (!el || (anchor === this.closedAnchor && performance.now() - this.closedAt < 300)) return;
    this.anchor = anchor;
    this.pop.set({ column });
    // Asked of the browser, not remembered: `toggle` comes later, and a click outside closes it without a call here.
    if (!el.matches(':popover-open')) el.showPopover();
    requestAnimationFrame(() => this.place());
  }

  /**
   * Under its button, left edges aligned, kept inside the window; above it when only that side has room, and
   * shortened (it scrolls inside) when neither has: as the popover of the results table.
   */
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
    if (h > (under ? below : above)) el.style.maxHeight = `${Math.max(160, under ? below : above)}px`;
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

  protected exportShown(): void {
    this.exportRequested.emit(this.filtered().map((r) => r.rule_id));
  }

  // ---- hits ----

  protected updateHits(): void {
    this.previewRequested.emit({ rules: null, runId: this.run() || null });
  }

  protected previewRule(rule: CategorizationRule): void {
    const others = this.rules().filter((r) => r.rule_id !== rule.rule_id);
    this.previewRequested.emit({ rules: [...others, rule], runId: this.run() || null });
  }

  // ---- one rule ----

  protected open(rule: CategorizationRule | null): void {
    this.editing.set({ rule });
    if (!this.suggestions() && !this.columnsCheck()) this.suggestionsRequested.emit();
  }

  protected keep(rule: CategorizationRule): void {
    const before = this.editing()?.rule ?? null;
    this.editing.set(null);
    // Validated without a change: nothing to put in the draft.
    if (before !== rule) this.saved.emit({ rule, isNew: before === null });
  }

  // ---- several rules ----

  protected toggleSelected(ruleId: number): void {
    const next = new Set(this.selected());
    if (next.has(ruleId)) next.delete(ruleId);
    else next.add(ruleId);
    this.selected.set(next);
  }

  protected toggleAllShown(): void {
    const next = new Set(this.selected());
    const all = this.allShownSelected();
    for (const rule of this.filtered()) {
      if (all) next.delete(rule.rule_id);
      else next.add(rule.rule_id);
    }
    this.selected.set(next);
  }

  protected clearSelection(): void {
    this.selected.set(new Set());
  }

  protected setSelectedStatus(enabled: boolean): void {
    this.toggled.emit({ ruleIds: this.selectedShown().map((r) => r.rule_id), enabled });
  }

  protected removeSelected(): void {
    this.removed.emit(this.selectedShown().map((r) => r.rule_id));
  }
}

function readHidden(key: string): ReadonlySet<OptionalColumn> {
  try {
    const stored = JSON.parse(localStorage.getItem(COLUMNS_KEY + key) ?? '[]') as unknown;
    const names = Array.isArray(stored) ? stored : [];
    return new Set(OPTIONAL_COLUMNS.filter((column) => names.includes(column)));
  } catch {
    return new Set();
  }
}

function storeHidden(key: string, hidden: ReadonlySet<OptionalColumn>): void {
  try {
    localStorage.setItem(COLUMNS_KEY + key, JSON.stringify([...hidden]));
  } catch {
    /* the choice lasts as long as the page */
  }
}
