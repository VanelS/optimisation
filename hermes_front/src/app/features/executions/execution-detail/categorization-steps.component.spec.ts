import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideTranslateService } from '@ngx-translate/core';
import { CategorizationSteps } from './categorization-steps.component';

describe('CategorizationSteps', () => {
  let fixture: ComponentFixture<CategorizationSteps>;
  let el: HTMLElement;
  const text = (selector: string) => el.querySelector(selector)?.textContent?.replace(/\s+/g, ' ').trim();

  beforeEach(async () => {
    TestBed.configureTestingModule({ providers: [provideTranslateService()] });
    fixture = TestBed.createComponent(CategorizationSteps);
    el = fixture.nativeElement as HTMLElement;
    fixture.componentRef.setInput('steps', ['rules_pass1', 'rules_pass2', 'q1']);
    await fixture.whenStable();
  });

  it('shows the six steps in order, played or not', () => {
    const chips = [...el.querySelectorAll<HTMLElement>('li[data-step]')];

    expect(chips.map((c) => [c.dataset['step'], c.dataset['played']])).toEqual([
      ['rules_pass1', 'true'],
      ['rules_pass2', 'true'],
      ['q1', 'true'],
      ['ml', 'false'],
      ['ai', 'false'],
      ['preexisting', 'false'],
    ]);
    // Said in words too, not by the colour alone.
    expect(chips[0].textContent).toContain('EXECUTIONS.FUSED.PLAYED');
    expect(chips[3].textContent).toContain('EXECUTIONS.FUSED.NOT_PLAYED');
  });

  it('says who chose and when, or only when for a choice without a name', async () => {
    fixture.componentRef.setInput('byName', 'Ada');
    fixture.componentRef.setInput('at', '2026-12-23T10:00:00Z');
    await fixture.whenStable();
    expect(text('.who')).toBe('EXECUTIONS.FUSED.CHOSEN_BY');

    fixture.componentRef.setInput('byName', null);
    await fixture.whenStable();
    expect(text('.who')).toBe('EXECUTIONS.FUSED.CHOSEN_AT');
  });

  it('says what became of the proposals of pass 2, step by step', async () => {
    expect(el.querySelector('[data-pass2]')).toBeNull();

    fixture.componentRef.setInput('pass2', { proposed: 40, kept: 25, replaced: [{ step: 'q1', rows: 10 }, { step: 'etape_future', rows: 5 }] });
    await fixture.whenStable();

    expect(text('[data-pass2]')).toContain('EXECUTIONS.FUSED.PASS2_OUTCOME');
    expect(el.querySelectorAll('[data-pass2] .replaced').length).toBe(2);
  });
});
