import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideTranslateService } from '@ngx-translate/core';
import { Observable, Subject, of, throwError } from 'rxjs';
import { CategorizationRule } from '../../../../core/categorization-expression';
import { RuleEditorApi, RuleFormulaAssistance, RuleFormulaCheck, RuleFormulaOpened, RuleFormulas, RuleToSave } from './rule-editor-api';
import { RuleFormulaDialog } from './rule-formula-dialog';

const rule = (id: number, macro: string): CategorizationRule => ({
  rule_id: id,
  enabled: true,
  macro_category: macro,
  submacro_category: 'Missing',
  conditions: [{ column: 'PCI', op: 'eq', value: String(600000 + id) }],
});
const RULES = [rule(2, 'Fees'), rule(5, 'Valuation')];
const MACRO = "if([PCI] = '601000', 'Fees', [Macro_Category])";
const BROKEN = "if([PCI] = '601000', 'Fees'";
const COMPILED = rule(1, 'Fees');

const valid = (over: Partial<RuleFormulaCheck> = {}): RuleFormulaCheck => ({
  valid: true,
  diagnostics: [],
  rule: COMPILED,
  description: 'Si PCI vaut « 601000 » : macro « Fees ».',
  macro_category: 'Fees',
  submacro_category: null,
  submacro_computed: false,
  columns: ['PCI'],
  ...over,
});
const invalid: RuleFormulaCheck = {
  valid: false,
  diagnostics: [{ dimension: 'macro', kind: 'syntax', position: 27, message: '« ) » attendu.' }],
  rule: null,
  description: '',
  macro_category: null,
  submacro_category: null,
  submacro_computed: false,
  columns: [],
};

/** Records what the dialog asks the back end, and answers what the test decides. */
class FakeApi {
  checks: RuleFormulas[] = [];
  opened: unknown[][] = [];
  asked: unknown[][] = [];
  check$: (f: RuleFormulas) => Observable<RuleFormulaCheck> = (f) => of(f.macroFormula?.endsWith(BROKEN) ? invalid : valid());
  open$: Observable<RuleFormulaOpened> = of({
    rule_id: 5,
    enabled: false,
    macro_formula: "if([Entity] = 'NX000', 'Valuation', [Macro_Category])",
    submacro_formula: null,
    description: '',
    editable: true,
    reason: null,
  });
  assist$: Observable<RuleFormulaAssistance> = of({
    status: 'suggestion_valid',
    explanation: 'Il manque la parenthèse.',
    suggested_formula: `${BROKEN})`,
    warnings: ['Validation technique uniquement.'],
    model: 'm',
  });
  columns() {
    return of({ columns: ['Entity', 'Macro_Category', 'PCI', 'PCI_Description', 'Section'], data_columns: ['Entity', 'PCI', 'PCI_Description', 'Section'], run_id: 'r1' });
  }
  check(_: string, formulas: RuleFormulas) {
    this.checks.push(formulas);
    return this.check$(formulas);
  }
  open(...args: unknown[]) {
    this.opened.push(args);
    return this.open$;
  }
  assist(...args: unknown[]) {
    this.asked.push(args);
    return this.assist$;
  }
}

describe('RuleFormulaDialog', () => {
  let fixture: ComponentFixture<RuleFormulaDialog>;
  let el: HTMLElement;
  let api: FakeApi;
  let saved: RuleToSave[];
  let previews: CategorizationRule[][];
  let closed: number;

  const area = (dimension: 'macro' | 'submacro') => el.querySelector<HTMLTextAreaElement>(`textarea.formula-${dimension}`)!;
  const button = (name: string) => el.querySelector<HTMLButtonElement>(`button.${name}`)!;
  const text = (selector: string) => el.querySelector(selector)?.textContent?.replace(/\s+/g, ' ').trim() ?? null;
  const options = () => [...el.querySelectorAll('.suggestions li code')].map((o) => o.textContent);
  /** Lets the debounce (1 ms in tests) and the answer of the fake back end go through. */
  const settle = async () => {
    await new Promise((resolve) => setTimeout(resolve, 15));
    await fixture.whenStable();
  };
  const type = async (dimension: 'macro' | 'submacro', value: string, caret = value.length) => {
    const a = area(dimension);
    a.value = value;
    a.setSelectionRange(caret, caret);
    a.dispatchEvent(new Event('input'));
    await fixture.whenStable();
  };
  const press = async (dimension: 'macro' | 'submacro', key: string) => {
    const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true });
    area(dimension).dispatchEvent(event);
    await fixture.whenStable();
    return event;
  };
  const open = async (inputs: Record<string, unknown> = {}) => {
    fixture = TestBed.createComponent(RuleFormulaDialog);
    const all = { controlId: 'manual_entries_categorization', rules: RULES, checkDelay: 1, versionLabel: 'v004', ...inputs };
    for (const [name, value] of Object.entries(all)) fixture.componentRef.setInput(name, value);
    fixture.componentInstance.saveRequested.subscribe((r) => saved.push(r));
    fixture.componentInstance.previewRequested.subscribe((r) => previews.push(r));
    fixture.componentInstance.closed.subscribe(() => closed++);
    el = fixture.nativeElement as HTMLElement;
    await settle();
  };

  beforeEach(() => {
    api = new FakeApi();
    saved = [];
    previews = [];
    closed = 0;
    TestBed.configureTestingModule({ providers: [provideTranslateService(), { provide: RuleEditorApi, useValue: api }] });
  });

  it('opens a new rule on the next free number, empty, and asks the compiler nothing', async () => {
    await open();
    expect(el.querySelector<HTMLInputElement>('input.rule-number')!.value).toBe('6');
    expect(area('macro').value).toBe('');
    expect(api.checks).toEqual([]);
    expect(button('save-rule').disabled).toBe(true);
  });

  it('shows what the compiled rule does once the typing pauses, then saves the formulas as typed', async () => {
    await open();
    await type('macro', MACRO);
    expect(button('save-rule').disabled).toBe(true);
    await settle();

    expect(api.checks).toEqual([{ macroFormula: MACRO, submacroFormula: '', ruleId: 6, lang: 'fr' }]);
    expect(text('.sentence')).toBe('Si PCI vaut « 601000 » : macro « Fees ».');
    expect(el.querySelector('.new-macro')).toBeNull();
    expect(el.querySelector('.unknown-columns')).toBeNull();
    expect(button('save-rule').disabled).toBe(false);

    button('save-rule').click();
    expect(saved).toEqual([{ ruleId: 6, create: true, enabled: true, macroFormula: MACRO, submacroFormula: '', makeChampion: false, lang: 'fr' }]);
  });

  it('asks the compiler once for a burst of keys', async () => {
    await open();
    await type('macro', 'if(');
    await type('macro', 'if([PCI]');
    await type('macro', MACRO);
    await settle();
    expect(api.checks.map((c) => c.macroFormula)).toEqual([MACRO]);
  });

  it('shows the error under its formula, where it is, and blocks the save', async () => {
    await open();
    await type('macro', BROKEN);
    await settle();

    expect(text('.error-macro')).toContain('« ) » attendu.');
    expect(el.querySelector('.error-submacro')).toBeNull();
    expect(el.querySelector('.excerpt mark')).not.toBeNull();
    expect(area('macro').getAttribute('aria-invalid')).toBe('true');
    expect(el.querySelector('.sentence')).toBeNull();
    expect(button('save-rule').disabled).toBe(true);
  });

  it('does not point into the new text with the position of an error of the previous one', async () => {
    await open();
    await type('macro', BROKEN);
    await settle();
    expect(el.querySelector('.excerpt')).not.toBeNull();

    // More is typed: until the compiler answers, the position it gave is about another text.
    await type('macro', `x${BROKEN}`);
    expect(el.querySelector('.excerpt')).toBeNull();
    expect(el.querySelector('button.ask-macro')).toBeNull();
    expect(el.querySelector('.error-macro')!.classList.contains('stale')).toBe(true);

    await settle();
    expect(el.querySelector('.excerpt')).not.toBeNull();
    expect(el.querySelector('.error-macro')!.classList.contains('stale')).toBe(false);
  });

  it('asks the AI only on request, and takes its formula only when the user says so', async () => {
    await open();
    await type('macro', BROKEN);
    await settle();
    expect(api.asked).toEqual([]);

    button('ask-macro').click();
    await fixture.whenStable();
    expect(api.asked).toEqual([['manual_entries_categorization', 'macro', BROKEN]]);
    expect(text('.ai p')).toContain('Il manque la parenthèse.');
    expect(area('macro').value).toBe(BROKEN);

    button('use-macro').click();
    await settle();
    expect(area('macro').value).toBe(`${BROKEN})`);
    expect(api.checks.at(-1)!.macroFormula).toBe(`${BROKEN})`);
    expect(el.querySelector('.ai')).toBeNull();
    expect(button('save-rule').disabled).toBe(false);
  });

  it('reopens an existing rule as its formulas, from the version being worked on', async () => {
    await open({ rule: RULES[1], version: 'v006' });
    expect(api.opened).toEqual([['manual_entries_categorization', 5, 'v006', 'fr']]);
    expect(area('macro').value).toBe("if([Entity] = 'NX000', 'Valuation', [Macro_Category])");
    expect(el.querySelector<HTMLInputElement>('input.rule-number')!.disabled).toBe(true);
    expect(el.querySelector<HTMLInputElement>('input.rule-enabled')!.checked).toBe(false);

    await type('macro', MACRO);
    await settle();
    button('save-rule').click();
    expect(saved[0]).toMatchObject({ ruleId: 5, create: false, enabled: false, macroFormula: MACRO });
  });

  it('has nothing to save while an existing rule is unchanged', async () => {
    await open({ rule: RULES[1] });
    expect(button('save-rule').disabled).toBe(true);
    // The preview needs no change: it shows what the rule covers as it is.
    expect(button('preview-draft').disabled).toBe(false);

    el.querySelector<HTMLInputElement>('input.rule-enabled')!.click();
    await fixture.whenStable();
    expect(button('save-rule').disabled).toBe(false);

    el.querySelector<HTMLInputElement>('input.rule-enabled')!.click();
    await fixture.whenStable();
    expect(button('save-rule').disabled).toBe(true);
  });

  it('says why a rule cannot be reopened as formulas, and lets the user write them', async () => {
    api.open$ = of({ rule_id: 5, enabled: true, macro_formula: null, submacro_formula: null, description: '', editable: false, reason: "opérateur 'matches' inconnu" });
    await open({ rule: RULES[1] });
    expect(el.querySelector('.not-editable')).not.toBeNull();
    expect(area('macro').value).toBe('');
    expect(button('save-rule').disabled).toBe(true);
  });

  it('shows the reason when the rule cannot be opened at all', async () => {
    api.open$ = throwError(() => ({ error: { detail: 'Règle de catégorisation 5 introuvable dans la version v004.' } }));
    await open({ rule: RULES[1] });
    expect(text('.panel-error')).toBe('Règle de catégorisation 5 introuvable dans la version v004.');
    expect(el.querySelector('textarea')).toBeNull();
  });

  it('refuses a new rule on a number in use', async () => {
    await open();
    await type('macro', MACRO);
    await settle();
    const number = el.querySelector<HTMLInputElement>('input.rule-number')!;
    number.value = '5';
    number.dispatchEvent(new Event('input'));
    await settle();
    expect(el.querySelector('.id-error')).not.toBeNull();
    expect(button('save-rule').disabled).toBe(true);
  });

  it('proposes the columns inside a bracket and writes the one chosen with the keyboard', async () => {
    await open();
    await type('macro', 'if([pc');
    expect(options()).toEqual(['[PCI]', '[PCI_Description]']);
    expect(area('macro').getAttribute('aria-expanded')).toBe('true');

    await press('macro', 'ArrowDown');
    const enter = await press('macro', 'Enter');
    expect(enter.defaultPrevented).toBe(true);
    expect(area('macro').value).toBe('if([PCI_Description]');
    expect(options()).toEqual([]);
  });

  it('proposes the columns as soon as they arrive, when they arrive after the first keys', async () => {
    const late = new Subject<{ columns: string[]; data_columns: string[]; run_id: string | null }>();
    api.columns = () => late.asObservable() as ReturnType<FakeApi['columns']>;
    await open();
    area('macro').focus();
    await type('macro', 'if([pc');
    expect(options()).toEqual([]);

    late.next({ columns: ['PCI', 'Section'], data_columns: ['PCI', 'Section'], run_id: null });
    await fixture.whenStable();
    expect(options()).toEqual(['[PCI]']);
  });

  it('proposes functions for a word, and Escape closes the list before the dialog', async () => {
    await open();
    await type('macro', 'con');
    expect(options()).toEqual(['contains(']);

    await press('macro', 'Escape');
    expect(options()).toEqual([]);
    expect(closed).toBe(0);

    await press('macro', 'Escape');
    expect(closed).toBe(1);
  });

  it('opens the list on typing only: moving the caret through a word proposes nothing', async () => {
    await open();
    await type('macro', "if([PCI] = '1', 'Fees', [Macro_Category])");
    await settle();
    const a = area('macro');
    // The caret lands after `if`: Enter or Tab must keep their usual meaning there.
    a.setSelectionRange(2, 2);
    a.dispatchEvent(new KeyboardEvent('keyup', { key: 'ArrowRight', bubbles: true }));
    a.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await fixture.whenStable();
    expect(options()).toEqual([]);
    const tab = await press('macro', 'Tab');
    expect(tab.defaultPrevented).toBe(false);
    expect(a.value).toBe("if([PCI] = '1', 'Fees', [Macro_Category])");
  });

  it('closes an open list when the caret leaves what was being typed', async () => {
    await open();
    await type('macro', "if([PCI] = '1' an");
    expect(options()).toEqual(['and ']);
    const a = area('macro');
    a.setSelectionRange(0, 0);
    a.dispatchEvent(new KeyboardEvent('keyup', { key: 'Home', bubbles: true }));
    await fixture.whenStable();
    expect(options()).toEqual([]);
  });

  it('warns about a macro no other rule has and about a column the data does not have', async () => {
    api.check$ = () => of(valid({ macro_category: 'Feees', columns: ['PCI', 'Sectionn'] }));
    await open();
    await type('macro', MACRO);
    await settle();
    expect(el.querySelector('.new-macro')).not.toBeNull();
    expect(el.querySelector('.unknown-columns')).not.toBeNull();
    expect(button('save-rule').disabled).toBe(false);
  });

  it('offers the promotion only to who may promote, unticked', async () => {
    await open();
    expect(el.querySelector('input.make-champion')).toBeNull();

    await open({ canPromote: true });
    const promote = el.querySelector<HTMLInputElement>('input.make-champion')!;
    expect(promote.checked).toBe(false);
    await type('macro', MACRO);
    await settle();
    promote.click();
    await fixture.whenStable();
    button('save-rule').click();
    expect(saved.at(-1)!.makeChampion).toBe(true);
  });

  it('previews the compiled rule among the others, under its number', async () => {
    await open({ rule: RULES[1] });
    button('preview-draft').click();
    expect(previews).toEqual([[RULES[0], { ...COMPILED, rule_id: 5, enabled: false }]]);
  });

  it('keeps the dialog usable when the compiler cannot be reached', async () => {
    api.check$ = () => throwError(() => ({ error: null }));
    await open();
    await type('macro', MACRO);
    await settle();
    expect(el.querySelector('.meaning .text-ko')).not.toBeNull();
    expect(button('save-rule').disabled).toBe(true);
  });
});
