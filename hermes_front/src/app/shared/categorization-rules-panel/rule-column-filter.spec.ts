import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideTranslateService } from '@ngx-translate/core';
import { FilterOption, RuleColumnFilterPanel } from './rule-column-filter';
import { RuleColumn, RuleColumnFilter } from './rules-filter';

const MACROS: FilterOption[] = [
  { value: 'Fees', label: 'Fees', count: 2 },
  { value: 'Funding', label: 'Funding', count: 1 },
  { value: 'Valuation', label: 'Valuation', count: 1 },
];

describe('RuleColumnFilterPanel', () => {
  let fixture: ComponentFixture<RuleColumnFilterPanel>;
  let el: HTMLElement;
  let applied: (RuleColumnFilter | null)[];

  const boxes = () => [...el.querySelectorAll<HTMLInputElement>('.cf-opt input')];
  const labels = () =>
    [...el.querySelectorAll('.cf-opt')].map((o) =>
      `${o.querySelector('.cf-opt-label')!.textContent?.trim()} ${o.querySelector('.cf-count')?.textContent?.trim() ?? ''}`.trim(),
    );
  const tick = async (box: HTMLInputElement) => {
    box.checked = !box.checked;
    box.dispatchEvent(new Event('change'));
    await fixture.whenStable();
  };
  const type = async (selector: string, value: string) => {
    const input = el.querySelector<HTMLInputElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    await fixture.whenStable();
  };
  const press = async (name: string) => {
    el.querySelector<HTMLButtonElement>(`button.${name}`)!.click();
    await fixture.whenStable();
  };

  async function open(column: RuleColumn, current: RuleColumnFilter | null = null, options: FilterOption[] = MACROS) {
    TestBed.configureTestingModule({ providers: [provideTranslateService()] });
    fixture = TestBed.createComponent(RuleColumnFilterPanel);
    fixture.componentRef.setInput('column', column);
    fixture.componentRef.setInput('label', 'Macro-catégorie');
    fixture.componentRef.setInput('options', options);
    fixture.componentRef.setInput('current', current);
    applied = [];
    fixture.componentInstance.applied.subscribe((f) => applied.push(f));
    el = fixture.nativeElement as HTMLElement;
    await fixture.whenStable();
  }

  it('lists the values of the column with the number of rules of each, and filters on the ones ticked', async () => {
    await open('macro');
    expect(labels()).toEqual(['Fees 2', 'Funding 1', 'Valuation 1']);
    await tick(boxes()[0]);
    await tick(boxes()[2]);
    await press('apply');
    expect(applied).toEqual([{ column: 'macro', op: 'in', values: ['Fees', 'Valuation'] }]);
  });

  it('filters on every value but the ones ticked when asked to exclude them', async () => {
    await open('macro');
    await tick(boxes()[1]);
    await tick(el.querySelector<HTMLInputElement>('.cf-exclude input')!);
    await press('apply');
    expect(applied).toEqual([{ column: 'macro', op: 'not_in', values: ['Funding'] }]);
  });

  it('applies no filter when nothing is ticked', async () => {
    await open('macro');
    await press('apply');
    expect(applied).toEqual([null]);
  });

  it('searches among the values, ticks or unticks all the ones shown, and keeps a ticked value the search hides', async () => {
    await open('macro');
    await tick(boxes()[2]);
    await type('.cf-search input', 'f');
    expect(labels()).toEqual(['Fees 2', 'Funding 1']);
    await press('select-all');
    await press('apply');
    expect(applied).toEqual([{ column: 'macro', op: 'in', values: ['Fees', 'Funding', 'Valuation'] }]);
    await press('select-none');
    await press('apply');
    expect(applied.at(-1)).toEqual({ column: 'macro', op: 'in', values: ['Valuation'] });
  });

  it('opens on the filter in place, and removes it on request', async () => {
    await open('macro', { column: 'macro', op: 'not_in', values: ['Funding'] });
    expect(boxes().map((box) => box.checked)).toEqual([false, true, false]);
    expect(el.querySelector<HTMLInputElement>('.cf-exclude input')!.checked).toBe(true);
    await press('remove');
    expect(applied).toEqual([null]);
  });

  it('keeps listed a ticked value the other filters no longer leave any rule for', async () => {
    await open('macro', { column: 'macro', op: 'in', values: ['Gone'] });
    expect(labels()).toEqual(['Gone', 'Fees 2', 'Funding 1', 'Valuation 1']);
    expect(boxes()[0].checked).toBe(true);
  });

  it('filters the conditions on a text', async () => {
    await open('conditions', null, []);
    expect(el.querySelector('.cf-list')).toBeNull();
    await type('input.cf-text', '  commence par ');
    await press('apply');
    await type('input.cf-text', '   ');
    await press('apply');
    expect(applied).toEqual([{ column: 'conditions', op: 'contains', value: 'commence par' }, null]);
  });

  it('filters a number on a range; one bound is enough', async () => {
    await open('hits', { column: 'hits', op: 'between', min: 1, max: null }, []);
    expect(el.querySelector<HTMLInputElement>('input.cf-min')!.value).toBe('1');
    await type('input.cf-max', '50');
    await press('apply');
    await type('input.cf-min', '');
    await press('apply');
    await type('input.cf-max', '');
    await press('apply');
    expect(applied).toEqual([
      { column: 'hits', op: 'between', min: 1, max: 50 },
      { column: 'hits', op: 'between', min: null, max: 50 },
      null,
    ]);
  });

  it('closes without a change on Cancel', async () => {
    await open('macro');
    let cancelled = 0;
    fixture.componentInstance.cancelled.subscribe(() => cancelled++);
    await tick(boxes()[0]);
    await press('cancel');
    expect([cancelled, applied]).toEqual([1, []]);
  });
});
