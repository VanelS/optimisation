import { CdkTrapFocus } from '@angular/cdk/a11y';
import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { Subject, catchError, debounce, of, switchMap, tap, timer } from 'rxjs';
import { CategorizationRule } from '../../../../core/categorization-expression';
import { PreviewState, RuleActivityResponse } from '../../../../shared/categorization-rules-panel/categorization-rules-panel';
import { macroOptions } from '../../../../shared/categorization-rules-panel/rules-filter';
import { FORMAT_PIPES } from '../../../../shared/format.pipes';
import { IconComponent } from '../../../../shared/icon.component';
import { SpinnerComponent } from '../../../../shared/spinner.component';
import { errorDetail } from '../panes/pane-utils';
import { CompletionContext, Suggestion, applySuggestion, completionContext, errorExcerpt, suggest } from './formula-assist';
import {
  FormulaDiagnostic,
  FormulaDimension,
  FormulaLang,
  RuleEditorApi,
  RuleFormulaAssistance,
  RuleFormulaCheck,
  RuleToSave,
} from './rule-editor-api';

/** Pause after the last key before the formulas are sent to the compiler. */
export const CHECK_DELAY_MS = 300;

interface Completion {
  dimension: FormulaDimension;
  ctx: CompletionContext;
  items: Suggestion[];
  index: number;
}

let nextId = 0;

/**
 * A categorization rule written as the two formulas of a mapping row, the format the business already uses.
 * The formulas are compiled by the back end while they are typed: the error, or the sentence saying what the
 * compiled rule does, is the compiler's. Columns, functions and keywords are proposed at the caret; the AI is
 * only asked on request, for a formula that does not compile. The parent saves (`saveRequested`).
 */
@Component({
  selector: 'hermes-rule-formula-dialog',
  imports: [TranslatePipe, IconComponent, SpinnerComponent, CdkTrapFocus, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './rule-formula-dialog.html',
  styleUrl: './rule-formula-dialog.scss',
})
export class RuleFormulaDialog {
  readonly controlId = input.required<string>();
  /** The rule to edit; null for a new rule. */
  readonly rule = input<CategorizationRule | null>(null);
  /** The rules shown on the page: numbers in use and categories that already exist. */
  readonly rules = input.required<CategorizationRule[]>();
  /** Version being worked on, the base of the version the save creates; null = the champion. */
  readonly version = input<string | null>(null);
  /** Name of that version, for the note under the formulas. */
  readonly versionLabel = input<string | null>(null);
  readonly canPromote = input(false);
  /** True while the parent saves; the parent closes the dialog when the save succeeds. */
  readonly saving = input(false);
  readonly saveError = input<string | null>(null);
  readonly activity = input<RuleActivityResponse | null>(null);
  readonly previewState = input<PreviewState>('idle');
  readonly previewError = input<string | null>(null);
  readonly checkDelay = input(CHECK_DELAY_MS);

  readonly saveRequested = output<RuleToSave>();
  /** The rules with this one compiled in, for the parent to replay on the last run. */
  readonly previewRequested = output<CategorizationRule[]>();
  readonly closed = output<void>();

  private readonly api = inject(RuleEditorApi);
  private readonly translate = inject(TranslateService);

  protected readonly id = `rule-formula-${nextId++}`;
  protected readonly dimensions: readonly FormulaDimension[] = ['macro', 'submacro'];
  protected readonly ruleId = signal<number | null>(null);
  protected readonly enabled = signal(true);
  protected readonly formulas = signal<Record<FormulaDimension, string>>({ macro: '', submacro: '' });
  protected readonly makeChampion = signal(false);

  protected readonly opening = signal(false);
  protected readonly openError = signal<string | null>(null);
  /** Why the rule could not be reopened as formulas; its fields are then empty. */
  protected readonly notEditable = signal<string | null>(null);

  /** What an existing rule was when it was opened; null for a new rule. */
  private readonly openedAs = signal<{ macro: string; submacro: string; enabled: boolean } | null>(null);

  protected readonly result = signal<RuleFormulaCheck | null>(null);
  /** Typed since the last answer of the compiler: what is shown may be about the previous text. */
  protected readonly checking = signal(false);
  protected readonly checkError = signal<string | null>(null);

  protected readonly columns = signal<string[]>([]);
  private readonly dataColumns = signal<string[]>([]);
  protected readonly completion = signal<Completion | null>(null);

  protected readonly assistance = signal<Partial<Record<FormulaDimension, RuleFormulaAssistance>>>({});
  protected readonly asking = signal<FormulaDimension | null>(null);
  protected readonly askError = signal<string | null>(null);

  protected readonly isNew = computed(() => !this.rule());
  protected readonly empty = computed(() => !this.formulas().macro.trim() && !this.formulas().submacro.trim());
  protected readonly idInvalid = computed(() => {
    const id = this.ruleId();
    return id === null || !Number.isInteger(id) || id < 1;
  });
  protected readonly idTaken = computed(() => this.isNew() && this.rules().some((r) => r.rule_id === this.ruleId()));
  /** Columns the formulas read that the data of the last run does not have: usually a typo, names are case-sensitive. */
  protected readonly unknownColumns = computed(() => {
    const known = this.dataColumns();
    return known.length ? (this.result()?.columns ?? []).filter((c) => !known.includes(c)) : [];
  });
  /** The macro is not one of the rules shown: a new category, or a typo in an existing one. */
  protected readonly newMacro = computed(() => {
    const macro = this.result()?.macro_category;
    return !!macro && !macroOptions(this.rules()).includes(macro);
  });
  /** The formulas compile and the number is usable: the rule can be previewed. */
  protected readonly ready = computed(
    () => !this.checking() && !!this.result()?.valid && !this.idInvalid() && !this.idTaken() && !this.opening(),
  );
  /** An existing rule left as it was opened has nothing to save: no version is created for nothing. */
  private readonly changed = computed(() => {
    const opened = this.openedAs();
    const f = this.formulas();
    return !opened || opened.macro !== f.macro || opened.submacro !== f.submacro || opened.enabled !== this.enabled();
  });
  protected readonly canSave = computed(() => this.ready() && this.changed() && !this.saving());
  protected readonly coverage = computed(() => {
    const a = this.activity()?.rule_activity;
    return a && a.rows_evaluated ? (a.rows_with_hit / a.rows_evaluated) * 100 : null;
  });
  protected readonly draftHits = computed(() => {
    const id = this.ruleId();
    return (this.activity()?.rule_activity.rules ?? []).filter((r) => r.rule_id === id).reduce((sum, r) => sum + r.hits, 0);
  });

  private readonly typed = new Subject<void>();
  private started = false;
  /** The field last typed in: the columns may arrive after the first keys, and are then proposed there. */
  private lastTyped: { dimension: FormulaDimension; area: HTMLTextAreaElement } | null = null;

  constructor() {
    this.typed
      .pipe(
        tap(() => this.checking.set(true)),
        debounce(() => timer(this.checkDelay())),
        switchMap(() => {
          if (this.empty()) return of<RuleFormulaCheck | null>(null);
          const f = this.formulas();
          const ruleId = this.idInvalid() ? null : this.ruleId();
          return this.api.check(this.controlId(), { macroFormula: f.macro, submacroFormula: f.submacro, ruleId, lang: this.lang() }).pipe(
            catchError((e: HttpErrorResponse) => {
              this.checkError.set(errorDetail(e) ?? 'CONTROLS.RULE_EDITOR.CHECK_ERROR');
              return of<RuleFormulaCheck | null>(null);
            }),
          );
        }),
        takeUntilDestroyed(),
      )
      .subscribe((res) => {
        this.checking.set(false);
        this.result.set(res);
        if (res) this.checkError.set(null);
      });
    // Inputs are set once: the parent creates the dialog for one rule.
    effect(() => {
      const rule = this.rule();
      const controlId = this.controlId();
      if (this.started) return;
      this.started = true;
      untracked(() => this.start(controlId, rule));
    });
  }

  private lang(): FormulaLang {
    return this.translate.getCurrentLang() === 'en' ? 'en' : 'fr';
  }

  private start(controlId: string, rule: CategorizationRule | null): void {
    this.api.columns(controlId, this.version()).subscribe({
      next: (res) => {
        this.columns.set(res.columns);
        this.dataColumns.set(res.data_columns);
        const typing = this.lastTyped;
        if (typing && document.activeElement === typing.area) this.refreshCompletion(typing.dimension, typing.area);
      },
      // Without the columns the editor still works: only the proposals are missing.
      error: () => this.columns.set([]),
    });
    if (!rule) {
      this.ruleId.set(Math.max(0, ...this.rules().map((r) => r.rule_id)) + 1);
      return;
    }
    this.ruleId.set(rule.rule_id);
    this.enabled.set(rule.enabled !== false);
    this.opening.set(true);
    this.api.open(controlId, rule.rule_id, this.version(), this.lang()).subscribe({
      next: (opened) => {
        this.opening.set(false);
        this.enabled.set(opened.enabled);
        this.notEditable.set(opened.editable ? null : (opened.reason ?? ''));
        const formulas = { macro: opened.macro_formula ?? '', submacro: opened.submacro_formula ?? '' };
        this.formulas.set(formulas);
        this.openedAs.set({ ...formulas, enabled: opened.enabled });
        this.typed.next();
      },
      error: (e: HttpErrorResponse) => {
        this.opening.set(false);
        this.openError.set(errorDetail(e) ?? 'CONTROLS.RULE_EDITOR.OPEN_ERROR');
      },
    });
  }

  protected setRuleId(value: string): void {
    this.ruleId.set(value.trim() === '' ? null : Number(value));
    if (!this.empty()) this.typed.next();
  }

  protected setFormula(dimension: FormulaDimension, text: string): void {
    this.formulas.update((f) => ({ ...f, [dimension]: text }));
    // An explanation is about the text it was asked for.
    this.assistance.update((a) => ({ ...a, [dimension]: undefined }));
    this.typed.next();
  }

  /** i18n key of an example formula: the placeholder of an empty field, which a button writes into it. */
  protected exampleKey(dimension: FormulaDimension): string {
    return dimension === 'macro' ? 'CONTROLS.RULE_EDITOR.EXAMPLE_MACRO' : 'CONTROLS.RULE_EDITOR.EXAMPLE_SUBMACRO';
  }

  protected insertExample(dimension: FormulaDimension, area: HTMLTextAreaElement): void {
    this.setFormula(dimension, this.translate.instant(this.exampleKey(dimension)) as string);
    area.focus();
  }

  protected diagnostic(dimension: FormulaDimension): FormulaDiagnostic | null {
    return this.result()?.diagnostics.find((d) => d.dimension === dimension) ?? null;
  }

  protected excerpt(d: FormulaDiagnostic) {
    return errorExcerpt(this.formulas()[d.dimension], d.position);
  }

  protected goToError(d: FormulaDiagnostic, area: HTMLTextAreaElement): void {
    const at = Math.min(d.position, area.value.length);
    area.focus();
    area.setSelectionRange(at, Math.min(at + 1, area.value.length));
  }

  // ---- proposals at the caret ----

  protected onInput(dimension: FormulaDimension, area: HTMLTextAreaElement): void {
    this.lastTyped = { dimension, area };
    this.setFormula(dimension, area.value);
    this.refreshCompletion(dimension, area);
  }

  /**
   * The caret moved without typing (click, arrows): an open list follows it or closes. It never opens one:
   * only typing does, so that Enter and Tab keep their usual meaning while a formula is merely read through.
   */
  protected onCaret(dimension: FormulaDimension, area: HTMLTextAreaElement, event?: KeyboardEvent): void {
    if (event && !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    if (this.completion()) this.refreshCompletion(dimension, area);
  }

  private refreshCompletion(dimension: FormulaDimension, area: HTMLTextAreaElement): void {
    const ctx = area.selectionStart === area.selectionEnd ? completionContext(area.value, area.selectionStart) : null;
    const items = ctx ? suggest(ctx, this.columns()) : [];
    this.completion.set(ctx && items.length ? { dimension, ctx, items, index: 0 } : null);
  }

  protected onKeydown(event: KeyboardEvent, dimension: FormulaDimension, area: HTMLTextAreaElement): void {
    const c = this.completion();
    if (!c || c.dimension !== dimension) return;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      const step = event.key === 'ArrowDown' ? 1 : c.items.length - 1;
      this.completion.set({ ...c, index: (c.index + step) % c.items.length });
    } else if (event.key === 'Enter' || event.key === 'Tab') {
      this.accept(c, c.items[c.index], area);
    } else if (event.key === 'Escape') {
      // Escape closes the list first; the dialog only on the next press.
      this.completion.set(null);
      event.stopPropagation();
    } else {
      return;
    }
    event.preventDefault();
  }

  protected accept(c: Completion, suggestion: Suggestion, area: HTMLTextAreaElement): void {
    const done = applySuggestion(area.value, c.ctx, suggestion);
    area.value = done.text;
    area.focus();
    area.setSelectionRange(done.caret, done.caret);
    this.setFormula(c.dimension, done.text);
    this.refreshCompletion(c.dimension, area);
  }

  // ---- help from the AI, on request ----

  protected ask(dimension: FormulaDimension): void {
    const formula = this.formulas()[dimension];
    if (!formula.trim() || this.asking()) return;
    this.asking.set(dimension);
    this.askError.set(null);
    this.api.assist(this.controlId(), dimension, formula).subscribe({
      next: (answer) => {
        this.asking.set(null);
        // The answer is about the formula it was asked for: typing since then makes it stale.
        if (this.formulas()[dimension] === formula) this.assistance.update((a) => ({ ...a, [dimension]: answer }));
      },
      error: (e: HttpErrorResponse) => {
        this.asking.set(null);
        this.askError.set(errorDetail(e) ?? 'CONTROLS.RULE_EDITOR.ASSIST_ERROR');
      },
    });
  }

  // ---- preview and save ----

  protected previewDraft(): void {
    const compiled = this.result()?.rule;
    const id = this.ruleId();
    if (!compiled || id === null || !this.ready()) return;
    const draft: CategorizationRule = { ...compiled, rule_id: id, enabled: this.enabled() };
    this.previewRequested.emit([...this.rules().filter((r) => r.rule_id !== id), draft]);
  }

  protected submit(): void {
    const id = this.ruleId();
    if (!this.canSave() || id === null) return;
    const f = this.formulas();
    this.saveRequested.emit({
      ruleId: id,
      create: this.isNew(),
      enabled: this.enabled(),
      macroFormula: f.macro,
      submacroFormula: f.submacro,
      makeChampion: this.makeChampion() && this.canPromote(),
      lang: this.lang(),
    });
  }
}
