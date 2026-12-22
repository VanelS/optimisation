import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideTranslateService } from '@ngx-translate/core';
import { CategorizationRule, ExpressionNode } from '../../core/categorization-expression';
import { RuleBuilderDialog } from './rule-builder-dialog';
import { stubNativeDialog } from './native-dialog.testing';

stubNativeDialog();

const col = (value: string): ExpressionNode => ({ type: 'column', position: 3, value });
const lit = (value: string): ExpressionNode => ({ type: 'literal', position: 9, value });
const MACRO_TREE: ExpressionNode = {
  type: 'call',
  position: 0,
  name: 'if',
  args: [{ type: 'binary', position: 3, op: '=', left: col('PCI'), right: lit('601000') }, lit('Fees'), col('Macro_Category')],
};
/** A rule as the import stores it: the trees of its formulas come with it. */
const IMPORTED: CategorizationRule = {
  rule_id: 4,
  enabled: true,
  macro_category: 'Fees',
  submacro_category: 'Brokerage',
  conditions: [{ column: 'PCI', op: 'eq', value: '601000' }],
  assignment_expression_version: 1,
  macro_assignment_expression: MACRO_TREE,
  submacro_assignment_expression: MACRO_TREE,
};
const ADVANCED: CategorizationRule = { ...IMPORTED, rule_id: 5, macro_conditions: [{ column: 'Entity', op: 'eq', value: 'NX000' }] };
const RULES: CategorizationRule[] = [{ rule_id: 1, macro_category: 'Fees', submacro_category: 'Custody', conditions: [{ column: 'PCI', op: 'eq', value: '1' }] }, IMPORTED, ADVANCED];

describe('RuleBuilderDialog', () => {
  let fixture: ComponentFixture<RuleBuilderDialog>;
  let el: HTMLElement;
  let saved: CategorizationRule[];

  const q = <T extends HTMLElement>(selector: string) => el.querySelector<T>(selector)!;
  const all = <T extends HTMLElement>(selector: string) => [...el.querySelectorAll<T>(selector)];
  const type = async (selector: string, value: string, index = 0, event = 'input') => {
    const input = all<HTMLInputElement>(selector)[index];
    input.value = value;
    input.dispatchEvent(new Event(event));
    await fixture.whenStable();
  };
  const click = async (selector: string, index = 0) => {
    all<HTMLButtonElement>(selector)[index].click();
    await fixture.whenStable();
  };
  const validate = () => click('button.validate');

  async function open(rule: CategorizationRule | null) {
    TestBed.configureTestingModule({ providers: [provideTranslateService()] });
    fixture = TestBed.createComponent(RuleBuilderDialog);
    fixture.componentRef.setInput('rule', rule);
    fixture.componentRef.setInput('rules', RULES);
    fixture.componentRef.setInput('columns', ['PCI', 'Label']);
    fixture.componentRef.setInput('samples', { PCI: ['601000', '512000'] });
    saved = [];
    fixture.componentInstance.saved.subscribe((r) => saved.push(r));
    el = fixture.nativeElement as HTMLElement;
    await fixture.whenStable();
  }

  it('opens as a native modal window, so the card of the page neither clips nor offsets it; Escape and the backdrop close it', async () => {
    await open(null);
    let closed = 0;
    fixture.componentInstance.closed.subscribe(() => closed++);
    const dialog = el.querySelector<HTMLDialogElement>('dialog.modal.builder')!;
    expect(dialog).not.toBeNull();
    expect(dialog.open).toBe(true);
    // Escape: the browser sends `cancel`; the parent closes the window, the browser does not on its own.
    const cancel = new Event('cancel', { cancelable: true });
    dialog.dispatchEvent(cancel);
    expect(cancel.defaultPrevented).toBe(true);
    expect(closed).toBe(1);
    // A click in the window is not a click on the backdrop.
    el.querySelector<HTMLElement>('.modal-body')!.click();
    expect(closed).toBe(1);
    dialog.click();
    expect(closed).toBe(2);
  });

  it('builds a rule with one condition in three fields, no JSON and no formula, under the smallest free number', async () => {
    await open(null);
    await type('input.column', 'Label');
    await type('select.operator', 'contains', 0, 'change');
    await type('input.value', 'CASH');
    await type('input.macro', 'CRS');
    await type('input.submacro', 'Cash pooling');
    await validate();
    expect(saved).toEqual([
      { rule_id: 2, enabled: true, macro_category: 'CRS', submacro_category: 'Cash pooling', conditions: [{ column: 'Label', op: 'contains', value: 'CASH' }] },
    ]);
  });

  it('offers the columns and the values seen in the data, and leaves the value free', async () => {
    await open(null);
    expect(all<HTMLOptionElement>('datalist[id$="-columns"] option').map((o) => o.value)).toEqual(['PCI', 'Label']);
    await type('input.column', 'PCI');
    expect(all<HTMLOptionElement>('datalist[id*="-values-"] option').map((o) => o.value)).toEqual(['601000', '512000']);
    await type('input.value', 'never seen');
    await type('input.macro', 'M');
    await validate();
    expect(saved[0].conditions).toEqual([{ column: 'PCI', op: 'eq', value: 'never seen' }]);
  });

  it('saves a rule without a sub-macro as a rule of the second pass, and says so', async () => {
    await open(null);
    await type('input.column', 'PCI');
    await type('input.value', '601');
    await type('input.macro', 'Valuation');
    expect(el.querySelector('.chip-info')).not.toBeNull();
    await validate();
    expect(saved[0]).toMatchObject({ macro_category: 'Valuation', submacro_category: 'Missing', macro_only: true });
  });

  it('nests a group: A and (B or C)', async () => {
    await open(null);
    await type('input.column', 'Journal');
    await type('input.value', 'POOL');
    await click('button.add-group');
    await type('input.column', 'PCI', 1);
    await type('input.value', '512', 1);
    await click('button.add-condition', 0);
    await type('input.column', 'Entity', 2);
    await type('input.value', 'NX000', 2);
    await type('input.macro', 'CRS');
    await validate();
    expect(saved[0].conditions).toEqual([
      { column: 'Journal', op: 'eq', value: 'POOL' },
      {
        expression_version: 1,
        expression: {
          type: 'binary',
          position: 0,
          op: 'or',
          left: { type: 'binary', position: 0, op: '=', left: { type: 'column', position: 0, value: 'PCI' }, right: { type: 'literal', position: 0, value: '512' } },
          right: { type: 'binary', position: 0, op: '=', left: { type: 'column', position: 0, value: 'Entity' }, right: { type: 'literal', position: 0, value: 'NX000' } },
        },
      },
    ]);
  });

  it('keeps the window open and says what is missing', async () => {
    await open(null);
    await validate();
    expect(saved).toEqual([]);
    expect(q('.panel-error').textContent).toContain('CONTROLS.RULE_BUILDER.ERR_MACRO');
    await type('input.macro', 'M');
    await validate();
    expect(q('.panel-error').textContent).toContain('CONTROLS.RULE_BUILDER.ERR_COLUMN');
    expect(saved).toEqual([]);
  });

  it('reads the rule back as a sentence and as a logical expression', async () => {
    await open(RULES[0]);
    expect(q('.sentence p').textContent).toContain('CONTROLS.RULE_BUILDER.SENTENCE.IF');
    await click('button.advanced-head');
    expect(q('pre.expression').textContent).toBe("[PCI] = '1'");
    expect(el.querySelector('pre.expression')?.tagName).toBe('PRE');
  });

  it('gives back an imported rule untouched when nothing was changed', async () => {
    await open(IMPORTED);
    await validate();
    expect(saved[0]).toBe(IMPORTED);
  });

  it('changes only the status of a rule when only its status changes', async () => {
    await open(IMPORTED);
    const box = q<HTMLInputElement>('input.enabled');
    box.checked = false;
    box.dispatchEvent(new Event('change'));
    await fixture.whenStable();
    await validate();
    expect(saved[0]).toEqual({ ...IMPORTED, enabled: false });
  });

  it('drops the trees of the formulas when an imported rule is edited: its conditions now decide', async () => {
    await open(IMPORTED);
    await type('input.value', '602000');
    await validate();
    expect(saved[0]).toEqual({
      rule_id: 4,
      enabled: true,
      macro_category: 'Fees',
      submacro_category: 'Brokerage',
      conditions: [{ column: 'PCI', op: 'eq', value: '602000' }],
    });
  });

  it('keeps the JSON and the builder in step, both ways', async () => {
    await open(RULES[0]);
    await click('button.advanced-head');
    await click('button.tab', 1);
    const json = () => q<HTMLTextAreaElement>('textarea.json');
    expect(JSON.parse(json().value)).toEqual(RULES[0]);

    // Builder to JSON.
    await type('input.value', '2');
    expect(JSON.parse(json().value).conditions).toEqual([{ column: 'PCI', op: 'eq', value: '2' }]);

    // JSON to builder.
    const typed = { rule_id: 1, macro_category: 'Other', submacro_category: 'Custody', conditions: [{ column: 'Label', op: 'contains', value: 'swap' }] };
    await type('textarea.json', JSON.stringify(typed));
    expect(q<HTMLInputElement>('input.macro').value).toBe('Other');
    expect(q<HTMLInputElement>('input.column').value).toBe('Label');
    expect(q<HTMLSelectElement>('select.operator').value).toBe('contains');
    await validate();
    expect(saved[0]).toEqual(typed);
  });

  it('refuses a JSON that is not a rule, with its error, and never changes the number of the rule', async () => {
    await open(RULES[0]);
    await click('button.advanced-head');
    await click('button.tab', 1);
    await type('textarea.json', '{ not json');
    expect(q('.panel-error').textContent).toContain('CONTROLS.CATEGORIZATION_RULES.ERR_JSON');
    await validate();
    expect(saved).toEqual([]);

    await type('textarea.json', JSON.stringify({ ...RULES[0], rule_id: 99 }));
    expect(q('.panel-error').textContent).toContain('CONTROLS.RULE_BUILDER.ERR_JSON_ID');
    await type('textarea.json', JSON.stringify({ ...RULES[0], conditions: [{ column: 'PCI', op: 'between', value: '1' }] }));
    expect(q('.panel-error').textContent).toContain('Unsupported operator');
    await validate();
    expect(saved).toEqual([]);

    // Back in the builder, the last valid rule is the one edited.
    await type('input.value', '3');
    expect(el.querySelector('.panel-error')).toBeNull();
    await validate();
    expect(saved[0].conditions).toEqual([{ column: 'PCI', op: 'eq', value: '3' }]);
  });

  it('shows a rule with conditions of its own for the macro, and leaves its edition to the JSON', async () => {
    await open(ADVANCED);
    expect(el.querySelector('.panel-warn')).not.toBeNull();
    expect(q<HTMLInputElement>('input.column').disabled).toBe(true);
    expect(q<HTMLInputElement>('input.macro').disabled).toBe(true);
    expect(el.querySelector('button.add-condition')).toBeNull();
    expect(q('.own').textContent).toContain("[Entity] eq 'NX000'");
    // The advanced zone is open on the JSON, which keeps every field of the rule.
    const typed = { ...ADVANCED, macro_conditions: [{ column: 'Entity', op: 'eq', value: 'NX001' }] };
    await type('textarea.json', JSON.stringify(typed));
    await validate();
    expect(saved[0]).toEqual(typed);
  });

  it('offers number comparisons only on a length or a position', async () => {
    await open(null);
    const operators = () => [...q<HTMLSelectElement>('select.operator').options].map((o) => o.value);
    expect(operators()).not.toContain('gt');
    await click('button.fx');
    await type('select.transform', 'len', 0, 'change');
    expect(operators()).toEqual(['eq', 'neq', 'gt', 'gte', 'lt', 'lte']);
    expect(q<HTMLInputElement>('input.value').type).toBe('number');
  });
});
