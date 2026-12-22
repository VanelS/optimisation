import { ComponentFixture, TestBed } from '@angular/core/testing';
import { TranslateService, provideTranslateService } from '@ngx-translate/core';
import { CategorizationRule } from '../../core/categorization-expression';
import { CategorizationRulesPanel, RuleActivityResponse } from './categorization-rules-panel';
import { stubNativeDialog, stubPopover } from './native-dialog.testing';

stubNativeDialog();
stubPopover();

const rule = (id: number, macro: string, submacro: string, enabled = true): CategorizationRule => ({
  rule_id: id,
  enabled,
  macro_category: macro,
  submacro_category: submacro,
  conditions: [{ column: 'PCI', op: 'eq', value: String(600000 + id) }],
});
const RULES = [rule(4, 'Fees', 'Brokerage'), rule(2, 'Fees', 'Custody', false), rule(3, 'Valuation', 'Missing'), rule(7, 'Funding', 'Brokerage')];

/** The filter of a column, opened from its header as a user does. */
function headerFilters(host: () => HTMLElement, stable: () => Promise<unknown>) {
  const panel = () => host().querySelector<HTMLElement>('hermes-rule-column-filter');
  const open = async (column: string) => {
    host().querySelector<HTMLButtonElement>(`th button.funnel-${column}`)!.click();
    await stable();
  };
  const words = (node: Element, ...parts: string[]) => parts.map((part) => node.querySelector(part)?.textContent?.trim() ?? '').join(' ').trim();
  const offered = () => [...panel()!.querySelectorAll('.cf-opt')].map((o) => words(o, '.cf-opt-label', '.cf-count'));
  const apply = async () => {
    panel()!.querySelector<HTMLButtonElement>('button.apply')!.click();
    await stable();
  };
  const fill = async (selector: string, value: string) => {
    const input = panel()!.querySelector<HTMLInputElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    await stable();
  };
  /** Opens the filter of `column`, ticks the values named and applies. */
  const pick = async (column: string, ...values: string[]) => {
    await open(column);
    for (const value of values) {
      const option = [...panel()!.querySelectorAll('.cf-opt')].find((o) => o.querySelector('.cf-opt-label')!.textContent?.trim() === value)!;
      const box = option.querySelector<HTMLInputElement>('input')!;
      box.checked = !box.checked;
      box.dispatchEvent(new Event('change'));
    }
    await stable();
    await apply();
  };
  const chips = () => [...host().querySelectorAll('.fchip')].map((c) => words(c, 'strong', '.truncate'));
  const active = () => [...host().querySelectorAll('th button.funnel.on')].map((b) => [...b.classList].find((c) => c.startsWith('funnel-'))!.slice(7));
  return { panel, open, offered, apply, fill, pick, chips, active };
}

describe('CategorizationRulesPanel filters', () => {
  let fixture: ComponentFixture<CategorizationRulesPanel>;
  let el: HTMLElement;
  const filter = headerFilters(
    () => el,
    () => fixture.whenStable(),
  );

  const rows = () => [...el.querySelectorAll('tbody tr td.num.mono')].map((td) => Number(td.textContent?.trim()));
  const button = (name: string) => el.querySelector<HTMLButtonElement>(`button.${name}`)!;
  const search = async (text: string) => {
    const input = el.querySelector<HTMLInputElement>('input[type="search"]')!;
    input.value = text;
    input.dispatchEvent(new Event('input'));
    await fixture.whenStable();
  };

  beforeEach(async () => {
    TestBed.configureTestingModule({ providers: [provideTranslateService()] });
    fixture = TestBed.createComponent(CategorizationRulesPanel);
    fixture.componentRef.setInput('rules', RULES);
    el = fixture.nativeElement as HTMLElement;
    await fixture.whenStable();
  });

  it('filters a column from its header, on several values at once, with the rules counted per value', async () => {
    expect(rows()).toEqual([2, 3, 4, 7]);
    await filter.open('macro');
    expect(filter.offered()).toEqual(['Fees 2', 'Funding 1', 'Valuation 1']);
    await filter.pick('macro', 'Fees', 'Funding');
    expect(rows()).toEqual([2, 4, 7]);
    // Applied: the window is gone, the header and a chip say the column is filtered.
    expect(filter.panel()).toBeNull();
    expect(filter.active()).toEqual(['macro']);
    expect(filter.chips()).toEqual(['CONTROLS.CATEGORIZATION_RULES.MACRO Fees, Funding']);
  });

  it('offers in a column the values the other filters leave, and combines the columns with the free search', async () => {
    await filter.pick('macro', 'Fees');
    await filter.open('submacro');
    expect(filter.offered()).toEqual(['Brokerage 1', 'Custody 1']);
    await filter.pick('status', 'CONTROLS.RULES.INACTIVE');
    expect(rows()).toEqual([2]);
    await search('600004');
    expect(rows()).toEqual([]);
    expect(el.querySelector('tbody td.empty')).not.toBeNull();
  });

  it('filters the conditions on a text and the number on a range', async () => {
    await filter.open('conditions');
    await filter.fill('input.cf-text', '600003');
    await filter.apply();
    expect(rows()).toEqual([3]);
    expect(filter.chips()).toEqual(['CONTROLS.CATEGORIZATION_RULES.CONDITIONS EXECUTIONS.EXPLORER.CHIP_CONTAINS']);

    button('reset-filters').click();
    await fixture.whenStable();
    await filter.open('id');
    await filter.fill('input.cf-min', '3');
    await filter.fill('input.cf-max', '4');
    await filter.apply();
    expect(rows()).toEqual([3, 4]);
  });

  it('filters the hits of the run counted: a rule that was not counted is left out', async () => {
    const counted = (ruleId: number, hits: number) => ({ rule_id: ruleId, pass: 1, hits, exclusive_hits: hits, conflict_partners: 0, overlap_partners: 0 });
    const activity: RuleActivityResponse = {
      rule_activity: {
        rows_evaluated: 200,
        rows_with_hit: 50,
        rules: [counted(3, 0), counted(4, 12), counted(7, 40)],
        summary: { active_rules: 3, rules_without_hit: 1, rules_with_overlap: 0, rules_in_conflict: 0 },
      },
      run_id: 'run-7',
      file: null,
      total_rows: 200,
    };
    fixture.componentRef.setInput('activity', activity);
    await fixture.whenStable();
    await filter.open('hits');
    await filter.fill('input.cf-max', '0');
    await filter.apply();
    expect(rows()).toEqual([3]);
  });

  it('reopens a filter from its chip, removes it from the chip, and clears everything with one button', async () => {
    expect(button('reset-filters').disabled).toBe(true);
    await filter.pick('macro', 'Fees');
    await filter.pick('status', 'CONTROLS.RULES.ACTIVE');
    await search('brok');
    expect(rows()).toEqual([4]);
    expect(button('reset-filters').disabled).toBe(false);

    el.querySelector<HTMLButtonElement>('.fchip .fchip-body')!.click();
    await fixture.whenStable();
    expect(filter.panel()!.querySelector('.cf-head')!.textContent).toContain('CONTROLS.CATEGORIZATION_RULES.MACRO');
    filter.panel()!.querySelector<HTMLButtonElement>('button.cancel')!.click();
    await fixture.whenStable();
    expect(filter.panel()).toBeNull();

    el.querySelector<HTMLButtonElement>('.fchip .fchip-x')!.click();
    await fixture.whenStable();
    expect(filter.active()).toEqual(['status']);

    button('reset-filters').click();
    await fixture.whenStable();
    expect(rows()).toEqual([2, 3, 4, 7]);
    expect([filter.chips(), filter.active()]).toEqual([[], []]);
    expect(el.querySelector<HTMLInputElement>('input[type="search"]')!.value).toBe('');
    expect(button('reset-filters').disabled).toBe(true);
  });

  it('forgets in a filter a value the rules no longer have: an orphan filter would hide everything', async () => {
    await filter.pick('macro', 'Funding');
    expect(rows()).toEqual([7]);
    fixture.componentRef.setInput('rules', RULES.filter((r) => r.macro_category !== 'Funding'));
    await fixture.whenStable();
    expect(rows()).toEqual([2, 3, 4]);
    expect(filter.chips()).toEqual([]);
  });

  it('asks the parent to export exactly the rules shown', async () => {
    const asked: number[][] = [];
    fixture.componentInstance.exportRequested.subscribe((ids) => asked.push(ids));

    button('export-rules').click();
    await filter.pick('macro', 'Fees');
    button('export-rules').click();
    expect(asked).toEqual([
      [2, 3, 4, 7],
      [2, 4],
    ]);

    await search('nothing like this');
    expect(button('export-rules').disabled).toBe(true);
  });

  it('cannot export while an export is running', async () => {
    fixture.componentRef.setInput('exporting', true);
    await fixture.whenStable();
    expect(button('export-rules').disabled).toBe(true);
  });
});

describe('CategorizationRulesPanel list', () => {
  let fixture: ComponentFixture<CategorizationRulesPanel>;
  let el: HTMLElement;

  const rows = () => [...el.querySelectorAll('tbody tr td.num.mono')].map((td) => Number(td.textContent?.trim().split(/\s+/).at(-1)));
  const headers = () => [...el.querySelectorAll('thead th')].map((th) => th.textContent?.trim() ?? '');
  const button = (name: string) => el.querySelector<HTMLButtonElement>(`button.${name}`)!;
  const check = async (box: HTMLInputElement) => {
    box.checked = !box.checked;
    box.dispatchEvent(new Event('change'));
    await fixture.whenStable();
  };
  const rowBoxes = () => [...el.querySelectorAll<HTMLInputElement>('tbody td.select input')];
  const choose = async (selector: string, value: string) => {
    const select = el.querySelector<HTMLSelectElement>(selector)!;
    select.value = value;
    select.dispatchEvent(new Event('change'));
    await fixture.whenStable();
  };

  beforeEach(async () => {
    localStorage.clear();
    TestBed.configureTestingModule({ providers: [provideTranslateService()] });
    fixture = TestBed.createComponent(CategorizationRulesPanel);
    fixture.componentRef.setInput('rules', RULES);
    fixture.componentRef.setInput('storageKey', 'control-a');
    el = fixture.nativeElement as HTMLElement;
    await fixture.whenStable();
  });

  it('disables every rule shown in one action: one event, not one per rule', async () => {
    const toggled: { ruleIds: number[]; enabled: boolean }[] = [];
    fixture.componentInstance.toggled.subscribe((e) => toggled.push(e));
    expect(el.querySelector('.batch')).toBeNull();
    await check(el.querySelector<HTMLInputElement>('input.select-all')!);
    button('batch-disable').click();
    // The list is shown in the order of the rule numbers.
    expect(toggled).toEqual([{ ruleIds: [2, 3, 4, 7], enabled: false }]);
  });

  it('never changes by a batch action a rule a filter hides', async () => {
    const removed: number[][] = [];
    fixture.componentInstance.removed.subscribe((ids) => removed.push(ids));
    await check(el.querySelector<HTMLInputElement>('input.select-all')!);
    await headerFilters(
      () => el,
      () => fixture.whenStable(),
    ).pick('macro', 'Fees');
    expect(rows()).toEqual([2, 4]);
    button('batch-delete').click();
    expect(removed).toEqual([[2, 4]]);
  });

  it('selects rules one by one, and forgets a rule that left the list', async () => {
    const toggled: { ruleIds: number[]; enabled: boolean }[] = [];
    fixture.componentInstance.toggled.subscribe((e) => toggled.push(e));
    await check(rowBoxes()[0]);
    await check(rowBoxes()[3]);
    fixture.componentRef.setInput('rules', RULES.filter((r) => r.rule_id !== 7));
    await fixture.whenStable();
    button('batch-enable').click();
    expect(toggled).toEqual([{ ruleIds: [2], enabled: true }]);
  });

  it('lets the user choose the columns, and remembers the choice for this control', async () => {
    expect(headers()).toHaveLength(8);
    const boxes = [...el.querySelectorAll<HTMLInputElement>('.column-list input')];
    await check(boxes[2]);
    expect(headers()).toHaveLength(7);
    expect(el.querySelector('td.conds')).toBeNull();
    expect(JSON.parse(localStorage.getItem('hermes.rules-columns.control-a')!)).toEqual(['conditions']);

    fixture.componentRef.setInput('storageKey', 'control-b');
    await fixture.whenStable();
    expect(headers()).toHaveLength(8);
    fixture.componentRef.setInput('storageKey', 'control-a');
    await fixture.whenStable();
    expect(headers()).toHaveLength(7);
  });

  it('counts the hits on the run chosen, the last successful run by default', async () => {
    const requests: unknown[] = [];
    fixture.componentInstance.previewRequested.subscribe((r) => requests.push(r));
    fixture.componentRef.setInput('runs', [{ run_id: 'run-7', label: '2026-11-30 · v004 · run-7' }]);
    await fixture.whenStable();
    button('update-hits').click();
    await choose('select.run-select', 'run-7');
    button('update-hits').click();
    expect(requests).toEqual([
      { rules: null, runId: null },
      { rules: null, runId: 'run-7' },
    ]);
  });

  it('marks the rules of the second pass and the rows the draft changed', async () => {
    fixture.componentRef.setInput('rules', [...RULES, { ...rule(9, 'Valuation', 'Missing'), macro_only: true }]);
    fixture.componentRef.setInput('changes', new Map([[9, 'added'], [4, 'changed']]));
    await fixture.whenStable();
    // The number is the last word of its cell: a mark of the draft comes before it, so numbers stay aligned.
    const row = (id: number) => [...el.querySelectorAll('tbody tr')].find((tr) => tr.querySelector('td.num')!.textContent?.trim().split(/\s+/).at(-1) === String(id))!;
    expect(row(9).textContent).toContain('CONTROLS.RULE_BUILDER.SECOND_PASS');
    expect(row(9).textContent).toContain('CONTROLS.CATEGORIZATION_RULES.CHANGE.added');
    expect(row(4).textContent).toContain('CONTROLS.CATEGORIZATION_RULES.CHANGE.changed');
    expect(row(2).querySelector('td.num .chip')).toBeNull();
  });

  it('waits for the draft to be saved before exporting: the export writes the rules of the champion', async () => {
    expect(button('export-rules').disabled).toBe(false);
    fixture.componentRef.setInput('draftActive', true);
    await fixture.whenStable();
    expect(button('export-rules').disabled).toBe(true);
  });

  it('keeps the conditions in a cell of the table: a cell laid out as a column stops short of its row and draws its line too high', () => {
    expect(el.querySelector('td.conds')).toBeNull();
    expect(el.querySelectorAll('tbody td > .conds').length).toBe(RULES.length);
  });

  it('reads the conditions of a rule as the builder says them, with the logical expression as a tooltip', async () => {
    const translate = TestBed.inject(TranslateService);
    translate.setTranslation('fr', {
      CONTROLS: {
        RULE_BUILDER: {
          SENTENCE: {
            AND: ' et ',
            VALUE: '« {{value}} »',
            OP: { eq: '{{left}} est égal à {{value}}', starts_with: '{{left}} commence par {{value}}' },
          },
        },
      },
    });
    translate.use('fr');
    const conditions = [
      { column: 'Journal', op: 'eq', value: 'POOL' },
      { column: 'Account', op: 'starts_with', value: '512' },
    ];
    fixture.componentRef.setInput('rules', [{ ...rule(1, 'CRS', 'Cash pooling'), conditions }]);
    await fixture.whenStable();
    const summary = el.querySelector<HTMLElement>('tbody td > .conds')!;
    expect(summary.textContent?.trim()).toBe('Journal est égal à « POOL » et Account commence par « 512 »');
    expect(summary.title).toBe("[Journal] = 'POOL' and left([Account], 3) = '512'");

    // The search reads what the list shows, and still the columns and values of the rule.
    fixture.componentRef.setInput('rules', [{ ...rule(1, 'CRS', 'Cash pooling'), conditions }, ...RULES]);
    await fixture.whenStable();
    const search = async (text: string) => {
      const input = el.querySelector<HTMLInputElement>('input[type="search"]')!;
      input.value = text;
      input.dispatchEvent(new Event('input'));
      await fixture.whenStable();
    };
    await search('commence par');
    expect(rows()).toEqual([1]);
    await search('600004');
    expect(rows()).toEqual([4]);
  });

  it('says the conditions in the language once its texts arrive, when the list was shown first', async () => {
    const translate = TestBed.inject(TranslateService);
    translate.use('fr');
    await fixture.whenStable();
    const summary = () => el.querySelector<HTMLElement>('tbody td > .conds')!.textContent?.trim();
    expect(summary()).toContain('CONTROLS.RULE_BUILDER.SENTENCE.OP.eq');
    translate.setTranslation('fr', { CONTROLS: { RULE_BUILDER: { SENTENCE: { VALUE: '« {{value}} »', OP: { eq: '{{left}} est égal à {{value}}' } } } } });
    await fixture.whenStable();
    expect(summary()).toBe('PCI est égal à « 600002 »');
  });

  it('unchecks every rule once the draft is saved or given up', async () => {
    fixture.componentRef.setInput('draftActive', true);
    await fixture.whenStable();
    await check(rowBoxes()[0]);
    await check(rowBoxes()[1]);
    expect(el.querySelector('.batch')).not.toBeNull();
    fixture.componentRef.setInput('draftActive', false);
    await fixture.whenStable();
    expect(el.querySelector('.batch')).toBeNull();
    expect(rowBoxes().some((box) => box.checked)).toBe(false);
  });

  it('says nothing in the window about the hits of a rule the count did not include', async () => {
    const counted = (ruleId: number, hits: number) => ({ rule_id: ruleId, pass: 1, hits, exclusive_hits: hits, conflict_partners: 0, overlap_partners: 0 });
    const activity: RuleActivityResponse = {
      rule_activity: {
        rows_evaluated: 200,
        rows_with_hit: 50,
        rules: [counted(2, 0), counted(4, 12)],
        summary: { active_rules: 2, rules_without_hit: 1, rules_with_overlap: 0, rules_in_conflict: 0 },
      },
      run_id: 'run-7',
      file: null,
      total_rows: 200,
    };
    fixture.componentRef.setInput('activity', activity);
    await fixture.whenStable();
    const open = async (id: number) => {
      el.querySelector<HTMLButtonElement>('hermes-rule-builder-dialog button.cancel')?.click();
      await fixture.whenStable();
      const row = [...el.querySelectorAll('tbody tr')].find((tr) => tr.querySelector('td.num')!.textContent?.trim().split(/\s+/).at(-1) === String(id))!;
      row.querySelector<HTMLButtonElement>('button.edit-rule')!.click();
      await fixture.whenStable();
      return el.querySelector('hermes-rule-builder-dialog .dialog-preview')!.textContent?.trim() ?? '';
    };
    // Rule 2 was counted and matched nothing; rule 3 was not counted (added or disabled since): no figure for it.
    expect(await open(2)).toContain('CONTROLS.CATEGORIZATION_RULES.PREVIEW_RULE');
    expect(await open(3)).toBe('');
  });

  it('opens the builder, asks once for the columns of the data, and puts a validated rule in the draft', async () => {
    let asked = 0;
    const saved: { rule: CategorizationRule; isNew: boolean }[] = [];
    fixture.componentInstance.suggestionsRequested.subscribe(() => asked++);
    fixture.componentInstance.saved.subscribe((e) => saved.push(e));
    button('add-rule').click();
    await fixture.whenStable();
    expect(asked).toBe(1);
    expect(el.querySelector('hermes-rule-builder-dialog h2')?.textContent).toContain('CONTROLS.RULE_BUILDER.TITLE_NEW');

    // An existing rule validated without a change puts nothing in the draft.
    el.querySelector<HTMLButtonElement>('hermes-rule-builder-dialog button.cancel')!.click();
    await fixture.whenStable();
    el.querySelector<HTMLButtonElement>('button.edit-rule')!.click();
    await fixture.whenStable();
    el.querySelector<HTMLButtonElement>('hermes-rule-builder-dialog button.validate')!.click();
    await fixture.whenStable();
    expect(saved).toEqual([]);
    expect(el.querySelector('hermes-rule-builder-dialog')).toBeNull();
  });
});
