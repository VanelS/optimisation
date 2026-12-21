import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideTranslateService } from '@ngx-translate/core';
import { CategorizationRule } from '../../core/categorization-expression';
import { CategorizationRulesPanel } from './categorization-rules-panel';

const rule = (id: number, macro: string, submacro: string, enabled = true): CategorizationRule => ({
  rule_id: id,
  enabled,
  macro_category: macro,
  submacro_category: submacro,
  conditions: [{ column: 'PCI', op: 'eq', value: String(600000 + id) }],
});
const RULES = [rule(4, 'Fees', 'Brokerage'), rule(2, 'Fees', 'Custody', false), rule(3, 'Valuation', 'Missing'), rule(7, 'Funding', 'Brokerage')];

describe('CategorizationRulesPanel filters', () => {
  let fixture: ComponentFixture<CategorizationRulesPanel>;
  let el: HTMLElement;

  const rows = () => [...el.querySelectorAll('tbody tr td.num.mono')].map((td) => Number(td.textContent?.trim()));
  const select = (name: string) => el.querySelector<HTMLSelectElement>(`select.filter-${name}`)!;
  const options = (name: string) => [...select(name).options].map((o) => o.value);
  const button = (name: string) => el.querySelector<HTMLButtonElement>(`button.${name}`)!;
  const choose = async (name: string, value: string) => {
    select(name).value = value;
    select(name).dispatchEvent(new Event('change'));
    await fixture.whenStable();
  };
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

  it('filters the list by macro, sub-macro and status, on top of the free search', async () => {
    expect(rows()).toEqual([2, 3, 4, 7]);
    expect(options('macro')).toEqual(['', 'Fees', 'Funding', 'Valuation']);

    await choose('macro', 'Fees');
    expect(rows()).toEqual([2, 4]);
    expect(options('submacro')).toEqual(['', 'Brokerage', 'Custody']);

    await choose('status', 'inactive');
    expect(rows()).toEqual([2]);

    await search('600004');
    expect(rows()).toEqual([]);
    expect(el.querySelector('tbody td.empty')).not.toBeNull();
  });

  it('drops a sub-macro the newly selected macro does not have', async () => {
    await choose('submacro', 'Custody');
    expect(rows()).toEqual([2]);

    await choose('macro', 'Funding');
    expect(select('submacro').value).toBe('');
    expect(rows()).toEqual([7]);
  });

  it('clears every filter and the search with one button, offered only when something is filtered', async () => {
    expect(button('reset-filters').disabled).toBe(true);

    await choose('macro', 'Fees');
    await choose('status', 'active');
    await search('brok');
    expect(rows()).toEqual([4]);
    expect(button('reset-filters').disabled).toBe(false);

    button('reset-filters').click();
    await fixture.whenStable();
    expect(rows()).toEqual([2, 3, 4, 7]);
    expect([select('macro').value, select('submacro').value, select('status').value]).toEqual(['', '', 'all']);
    expect(el.querySelector<HTMLInputElement>('input[type="search"]')!.value).toBe('');
    expect(button('reset-filters').disabled).toBe(true);
  });

  it('asks the parent to export exactly the rules shown', async () => {
    const asked: number[][] = [];
    fixture.componentInstance.exportRequested.subscribe((ids) => asked.push(ids));

    button('export-rules').click();
    await choose('macro', 'Fees');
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
