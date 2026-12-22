import { CdkTrapFocus } from '@angular/cdk/a11y';
import { ChangeDetectionStrategy, Component, computed, effect, input, output, signal, untracked } from '@angular/core';
import { AbstractControl, FormControl, FormGroup, ReactiveFormsModule, ValidationErrors, Validators } from '@angular/forms';
import { TranslatePipe } from '@ngx-translate/core';
import {
  CategorizationCondition,
  CategorizationRule,
  formatCondition,
  validateCondition,
} from '../../core/categorization-expression';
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

function conditionsValidator(control: AbstractControl<string>): ValidationErrors | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(control.value);
  } catch {
    return { conditions: 'CONTROLS.CATEGORIZATION_RULES.ERR_JSON' };
  }
  if (!Array.isArray(parsed) || parsed.length === 0) return { conditions: 'CONTROLS.CATEGORIZATION_RULES.ERR_EMPTY' };
  for (const c of parsed) {
    const error = validateCondition(c);
    if (error) return { conditions: error };
  }
  return null;
}

let nextId = 0;

/**
 * Review / filter / export / enable / add / edit / delete categorization rules, with the back-end coverage preview.
 * Presentational: the parent performs every API call and feeds results back through inputs.
 */
@Component({
  selector: 'hermes-categorization-rules-panel',
  imports: [ReactiveFormsModule, TranslatePipe, IconComponent, SpinnerComponent, CdkTrapFocus, ...FORMAT_PIPES],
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
  /** True while the parent saves a rule; the dialog closes when it ends without `saveError`. */
  readonly saving = input(false);
  readonly saveError = input<string | null>(null);
  /** True while the parent downloads the export. */
  readonly exporting = input(false);

  readonly toggled = output<{ ruleId: number; enabled: boolean }>();
  readonly saved = output<{ rule: CategorizationRule; isNew: boolean }>();
  readonly removed = output<CategorizationRule>();
  /** null = preview the champion rules; a list = preview this draft. */
  readonly previewRequested = output<CategorizationRule[] | null>();
  readonly columnsCheckRequested = output<void>();
  /** Numbers of the rules shown (the filtered result), for the parent to export. */
  readonly exportRequested = output<number[]>();

  protected readonly id = `cat-rules-${nextId++}`;
  protected readonly format = formatCondition;
  protected readonly query = signal('');
  protected readonly macro = signal('');
  protected readonly submacro = signal('');
  protected readonly status = signal<StatusFilter>('all');
  protected readonly editing = signal<{ rule: CategorizationRule | null } | null>(null);

  protected readonly form = new FormGroup({
    rule_id: new FormControl<number | null>(null, [Validators.required, Validators.min(1), Validators.pattern(/^\d+$/)]),
    macro_category: new FormControl('', { nonNullable: true, validators: [Validators.required] }),
    submacro_category: new FormControl('', { nonNullable: true, validators: [Validators.required] }),
    enabled: new FormControl(true, { nonNullable: true }),
    conditions: new FormControl('[]', { nonNullable: true, validators: [conditionsValidator] }),
  });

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

  protected readonly conditionsPreview = signal<string[]>([]);

  constructor() {
    let wasSaving = false;
    effect(() => {
      const saving = this.saving();
      const error = this.saveError();
      if (wasSaving && !saving && !error) untracked(() => this.editing.set(null));
      wasSaving = saving;
    });
    this.form.controls.conditions.valueChanges.subscribe(() => this.refreshPreview());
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

  protected add(): void {
    const next = Math.max(0, ...this.rules().map((r) => r.rule_id)) + 1;
    this.form.reset({ rule_id: next, macro_category: '', submacro_category: '', enabled: true, conditions: '[\n  { "column": "", "op": "eq", "value": "" }\n]' });
    this.form.controls.rule_id.enable();
    this.editing.set({ rule: null });
    this.refreshPreview();
  }

  protected edit(rule: CategorizationRule): void {
    this.form.reset({
      rule_id: rule.rule_id,
      macro_category: rule.macro_category,
      submacro_category: rule.submacro_category,
      enabled: rule.enabled !== false,
      conditions: JSON.stringify(rule.conditions, null, 2),
    });
    this.form.controls.rule_id.disable();
    this.editing.set({ rule });
    this.refreshPreview();
  }

  protected submit(): void {
    const draft = this.draft();
    if (!draft) return;
    this.saved.emit({ rule: draft, isNew: !this.editing()?.rule });
  }

  protected previewDraft(): void {
    const draft = this.draft();
    if (!draft) return;
    const others = this.rules().filter((r) => r.rule_id !== draft.rule_id);
    this.previewRequested.emit([...others, draft]);
  }

  protected duplicateId(): boolean {
    const id = Number(this.form.controls.rule_id.value);
    return !this.editing()?.rule && this.rules().some((r) => r.rule_id === id);
  }

  protected draftHits(): number {
    return this.hits().get(Number(this.form.controls.rule_id.value))?.hits ?? 0;
  }

  protected conditionsError(): string | null {
    const c = this.form.controls.conditions;
    return c.invalid ? (c.errors?.['conditions'] as string) : null;
  }

  /** The rule being edited, or null when the form is invalid (also marks fields as touched). */
  private draft(): CategorizationRule | null {
    this.form.markAllAsTouched();
    if (this.form.invalid || this.duplicateId()) return null;
    const v = this.form.getRawValue();
    return {
      ...(this.editing()?.rule ?? {}),
      rule_id: Number(v.rule_id),
      macro_category: v.macro_category.trim(),
      submacro_category: v.submacro_category.trim(),
      enabled: v.enabled,
      conditions: JSON.parse(v.conditions) as CategorizationCondition[],
    };
  }

  private refreshPreview(): void {
    const c = this.form.controls.conditions;
    this.conditionsPreview.set(c.valid ? (JSON.parse(c.value) as CategorizationCondition[]).map(formatCondition) : []);
  }
}
