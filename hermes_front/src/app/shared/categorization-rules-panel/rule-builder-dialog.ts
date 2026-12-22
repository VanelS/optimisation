import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  OnInit,
  afterNextRender,
  computed,
  inject,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { map } from 'rxjs';
import {
  CategorizationCondition,
  CategorizationRule,
  formatCondition,
  validateCondition,
} from '../../core/categorization-expression';
import {
  BuilderGroup,
  builtRule,
  conditionsFromTree,
  isAdvancedRule,
  newCondition,
  shownSubmacro,
  smallestFreeId,
  treeFromConditions,
  treeProblem,
} from '../../core/rule-builder';
import { ruleExpression, ruleSentence } from '../../core/rule-sentence';
import { FORMAT_PIPES } from '../format.pipes';
import { IconComponent } from '../icon.component';
import { SpinnerComponent } from '../spinner.component';
import { RuleGroupEditor } from './rule-group-editor';
import { macroOptions, submacroOptions } from './rules-filter';

export type PreviewState = 'idle' | 'loading' | 'success' | 'error' | 'unavailable' | 'stale';

type AdvancedTab = 'expression' | 'json';
/** Where the last change came from: the rule as opened, the builder, or the JSON of the advanced zone. */
type Source = 'opened' | 'builder' | 'json';

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);
let nextId = 0;

/**
 * Window of one categorization rule: conditions built line by line (no JSON, no formula), the rule read back as a
 * sentence, and an advanced zone (logical expression, JSON kept in step with the builder).
 * Presentational: it emits the rule to keep; the parent stores it in the draft.
 */
@Component({
  selector: 'hermes-rule-builder-dialog',
  imports: [TranslatePipe, IconComponent, SpinnerComponent, RuleGroupEditor, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './rule-builder-dialog.html',
  styleUrl: './rule-builder-dialog.scss',
})
export class RuleBuilderDialog implements OnInit {
  private readonly translate = inject(TranslateService);
  private readonly lang = toSignal(this.translate.onLangChange.pipe(map((e) => e.lang)), {
    initialValue: this.translate.getCurrentLang() ?? 'fr',
  });

  /** The rule to edit; null for a new rule. */
  readonly rule = input<CategorizationRule | null>(null);
  /** Every rule of the draft: free number, known categories. */
  readonly rules = input.required<CategorizationRule[]>();
  readonly columns = input<string[]>([]);
  readonly samples = input<Record<string, string[]>>({});
  readonly previewState = input<PreviewState>('idle');
  readonly previewError = input<string | null>(null);
  /** Rows this rule matched in the last preview, and the coverage of all the rules. */
  readonly previewHits = input<number | null>(null);
  readonly coverage = input<number | null>(null);

  readonly saved = output<CategorizationRule>();
  readonly closed = output<void>();
  readonly previewRequested = output<CategorizationRule>();

  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');

  protected readonly id = `rule-builder-${nextId++}`;
  protected readonly ruleId = signal(0);
  protected readonly enabled = signal(true);
  protected readonly macro = signal('');
  protected readonly submacro = signal('');
  protected readonly tree = signal<BuilderGroup>({ kind: 'group', mode: 'all', children: [newCondition()] });
  protected readonly advancedOpen = signal(false);
  protected readonly tab = signal<AdvancedTab>('expression');
  protected readonly attempted = signal(false);
  protected readonly jsonError = signal<string | null>(null);

  /** The rule the "untouched" parts are read from: the one opened, then the last valid JSON. */
  private readonly base = signal<CategorizationRule | null>(null);
  private readonly source = signal<Source>('opened');
  private readonly conditionsTouched = signal(false);
  private readonly jsonText = signal('');
  private readonly jsonRule = signal<CategorizationRule | null>(null);

  protected readonly isNew = computed(() => this.rule() === null);
  /** A rule its conditions do not describe alone is shown, and edited as JSON only. */
  protected readonly locked = computed(() => {
    const base = this.base();
    return base !== null && isAdvancedRule(base);
  });
  protected readonly macros = computed(() => macroOptions(this.rules()));
  protected readonly submacros = computed(() => submacroOptions(this.rules(), this.macro().trim()));

  /** The rule as it would be saved now. */
  protected readonly current = computed<CategorizationRule>(() => {
    const base = this.base();
    if (this.source() === 'json' && this.jsonRule()) return this.jsonRule()!;
    if (this.source() === 'opened' && base) {
      return (base.enabled !== false) === this.enabled() ? base : { ...base, enabled: this.enabled() };
    }
    const conditions = base && !this.conditionsTouched() ? base.conditions : conditionsFromTree(this.tree());
    return builtRule({ rule_id: this.ruleId(), enabled: this.enabled(), macro: this.macro(), submacro: this.submacro(), conditions });
  });

  protected readonly problem = computed<string | null>(() => {
    if (this.jsonError()) return this.jsonError();
    if (this.source() === 'json') return null;
    if (!this.macro().trim()) return 'CONTROLS.RULE_BUILDER.ERR_MACRO';
    return this.isNew() || this.conditionsTouched() ? treeProblem(this.tree()) : null;
  });

  protected readonly sentence = computed(() => {
    this.lang();
    return ruleSentence(this.tree(), this.macro(), this.submacro(), (key, params) => this.translate.instant(key, params) as string);
  });
  protected readonly expression = computed(() => ruleExpression(this.tree()));
  /** Conditions of its own an imported rule has for the macro or the sub-macro: written under the common ones. */
  protected readonly ownConditions = computed(() => {
    const base = this.base();
    const text = (conditions?: CategorizationCondition[]) => (conditions ?? []).map(formatCondition).join(' and ');
    return base ? { macro: text(base.macro_conditions), submacro: text(base.submacro_conditions) } : { macro: '', submacro: '' };
  });
  protected readonly json = computed(() => (this.source() === 'json' ? this.jsonText() : JSON.stringify(this.current(), null, 2)));

  constructor() {
    // showModal(): focus moves in and stays in, the page behind is inert; Escape and the backdrop ask to close.
    afterNextRender(() => this.dialog().nativeElement.showModal());
  }

  ngOnInit(): void {
    const rule = this.rule();
    this.base.set(rule);
    this.ruleId.set(rule ? rule.rule_id : smallestFreeId(this.rules()));
    if (!rule) return;
    this.show(rule);
    if (isAdvancedRule(rule)) {
      this.advancedOpen.set(true);
      this.tab.set('json');
    }
  }

  // ---- builder ----

  protected setTree(tree: BuilderGroup): void {
    this.fromBuilder();
    this.conditionsTouched.set(true);
    this.tree.set(tree);
  }

  protected setMacro(value: string): void {
    this.fromBuilder();
    this.macro.set(value);
  }

  protected setSubmacro(value: string): void {
    this.fromBuilder();
    this.submacro.set(value);
  }

  protected setEnabled(value: boolean): void {
    this.enabled.set(value);
    // The status alone never rewrites a rule: it is set on the rule as stored, or on the JSON being typed.
    const typed = this.jsonRule();
    if (this.source() !== 'json' || !typed || this.jsonError()) return;
    const next = { ...typed, enabled: value };
    this.jsonRule.set(next);
    this.jsonText.set(JSON.stringify(next, null, 2));
  }

  /** The builder takes over: what it did not touch is read from the last valid JSON, or from the rule opened. */
  private fromBuilder(): void {
    if (this.source() === 'json') {
      if (this.jsonRule()) this.base.set(this.jsonRule());
      this.conditionsTouched.set(false);
      this.jsonError.set(null);
    }
    this.source.set('builder');
  }

  // ---- advanced zone ----

  protected setJson(text: string): void {
    this.source.set('json');
    this.jsonText.set(text);
    const parsed = this.parse(text);
    if (typeof parsed === 'string') {
      this.jsonError.set(parsed);
      return;
    }
    this.jsonError.set(null);
    this.jsonRule.set(parsed);
    this.show(parsed);
  }

  /** The rule a JSON text gives, or the i18n key (or message) of what is wrong with it. */
  private parse(text: string): CategorizationRule | string {
    let value: unknown;
    try {
      value = JSON.parse(text);
    } catch {
      return 'CONTROLS.CATEGORIZATION_RULES.ERR_JSON';
    }
    if (!isObject(value)) return 'CONTROLS.RULE_BUILDER.ERR_JSON_SHAPE';
    if (value['rule_id'] !== this.ruleId()) return 'CONTROLS.RULE_BUILDER.ERR_JSON_ID';
    if (typeof value['macro_category'] !== 'string' || !value['macro_category'].trim()) return 'CONTROLS.RULE_BUILDER.ERR_MACRO';
    if (typeof value['submacro_category'] !== 'string') return 'CONTROLS.RULE_BUILDER.ERR_JSON_SHAPE';
    for (const flag of ['enabled', 'macro_only', 'submacro_only']) {
      if (flag in value && typeof value[flag] !== 'boolean') return 'CONTROLS.RULE_BUILDER.ERR_JSON_SHAPE';
    }
    const lists = ['conditions', 'macro_conditions', 'submacro_conditions'].filter((name) => name === 'conditions' || name in value);
    for (const name of lists) {
      const conditions = value[name];
      if (!Array.isArray(conditions)) return 'CONTROLS.RULE_BUILDER.ERR_JSON_SHAPE';
      for (const condition of conditions) {
        const error = validateCondition(condition);
        if (error) return error;
      }
    }
    const rule = value as unknown as CategorizationRule;
    const decides = rule.conditions.length + (rule.macro_conditions?.length ?? 0) + (rule.submacro_conditions?.length ?? 0);
    return decides ? rule : 'CONTROLS.CATEGORIZATION_RULES.ERR_EMPTY';
  }

  private show(rule: CategorizationRule): void {
    this.enabled.set(rule.enabled !== false);
    this.macro.set(rule.macro_category);
    this.submacro.set(shownSubmacro(rule));
    this.tree.set(treeFromConditions(rule.conditions));
  }

  // ---- actions ----

  protected submit(): void {
    this.attempted.set(true);
    if (this.problem()) return;
    this.saved.emit(this.current());
  }

  protected preview(): void {
    this.attempted.set(true);
    if (!this.problem()) this.previewRequested.emit(this.current());
  }
}
