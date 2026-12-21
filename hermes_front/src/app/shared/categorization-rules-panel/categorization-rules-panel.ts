import { ChangeDetectionStrategy, Component, computed, effect, input, output, signal, untracked } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { CategorizationRule, formatCondition } from '../../core/categorization-expression';
import { FORMAT_PIPES } from '../format.pipes';
import { IconComponent } from '../icon.component';
import { SpinnerComponent } from '../spinner.component';
import { RuleFilters, StatusFilter, filterRules, hasFilters, macroOptions, submacroOptions } from './rules-filter';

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
}

export type PreviewState = 'idle' | 'loading' | 'success' | 'error' | 'unavailable' | 'stale';

interface RuleHits {
  hits: number;
  conflicts: number;
}

/**
 * Review / filter / export / enable / delete categorization rules, with the back-end coverage preview.
 * Presentational: the parent performs every API call and feeds results back through inputs. Adding or
 * editing a rule is asked to the parent (`addRequested`, `editRequested`), which opens the formula editor.
 */
@Component({
  selector: 'hermes-categorization-rules-panel',
  imports: [TranslatePipe, IconComponent, SpinnerComponent, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './categorization-rules-panel.html',
  styleUrl: './categorization-rules-panel.scss',
})
export class CategorizationRulesPanel {
  readonly rules = input.required<CategorizationRule[]>();
  readonly activity = input<RuleActivityResponse | null>(null);
  readonly previewState = input<PreviewState>('idle');
  readonly previewError = input<string | null>(null);
  readonly columnsCheck = input<ColumnsValidation | null>(null);
  readonly checkingColumns = input(false);
  /** True while the parent downloads the export. */
  readonly exporting = input(false);

  readonly toggled = output<{ ruleId: number; enabled: boolean }>();
  readonly addRequested = output<void>();
  readonly editRequested = output<CategorizationRule>();
  readonly removed = output<CategorizationRule>();
  /** null = preview the rules shown. */
  readonly previewRequested = output<null>();
  readonly columnsCheckRequested = output<void>();
  /** Numbers of the rules shown (the filtered result), for the parent to export. */
  readonly exportRequested = output<number[]>();

  protected readonly format = formatCondition;
  protected readonly query = signal('');
  protected readonly macro = signal('');
  protected readonly submacro = signal('');
  protected readonly status = signal<StatusFilter>('all');

  protected readonly filters = computed<RuleFilters>(() => ({
    query: this.query(),
    macro: this.macro(),
    submacro: this.submacro(),
    status: this.status(),
  }));
  protected readonly filtered = computed(() => filterRules(this.rules(), this.filters()));
  protected readonly filtering = computed(() => hasFilters(this.filters()));
  protected readonly macros = computed(() => macroOptions(this.rules()));
  protected readonly submacros = computed(() => submacroOptions(this.rules(), this.macro()));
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

  constructor() {
    // A new version of the rules may no longer have the selected macro or sub-macro: an orphan filter would hide everything.
    effect(() => {
      const macros = this.macros();
      untracked(() => {
        if (this.macro() && !macros.includes(this.macro())) this.macro.set('');
        this.dropOrphanSubmacro();
      });
    });
  }

  protected setMacro(value: string): void {
    this.macro.set(value);
    this.dropOrphanSubmacro();
  }

  protected resetFilters(): void {
    this.query.set('');
    this.macro.set('');
    this.submacro.set('');
    this.status.set('all');
  }

  protected exportShown(): void {
    this.exportRequested.emit(this.filtered().map((r) => r.rule_id));
  }

  private dropOrphanSubmacro(): void {
    if (this.submacro() && !this.submacros().includes(this.submacro())) this.submacro.set('');
  }
}
