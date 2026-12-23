import { ComponentFixture, TestBed } from '@angular/core/testing';
import { TranslateService, provideTranslateService } from '@ngx-translate/core';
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

  it('says what became of the proposals of pass 2, naming each step as the back names its origin', async () => {
    expect(el.querySelector('[data-pass2]')).toBeNull();
    const translate = TestBed.inject(TranslateService);
    translate.setTranslation('fr', {
      EXECUTIONS: {
        FUSED: {
          PASS2_OUTCOME: 'Passe 2 : {{proposed}} propositions, {{kept}} gardées',
          PASS2_REPLACED: '{{count}} remplacées par « {{step}} »',
          STEP_CHOICE: { Q1: 'Historique Q-1', ML: 'Modèle ML', AI: 'Arbitrage IA' },
        },
      },
    });
    translate.use('fr');

    // The back counts the replacements by origin, in upper case: Q1, ML, AI.
    fixture.componentRef.setInput('pass2', {
      proposed: 40,
      kept: 20,
      replaced: [
        { step: 'Q1', rows: 10 },
        { step: 'AI', rows: 5 },
        { step: 'ML', rows: 3 },
        { step: 'ETAPE_FUTURE', rows: 2 },
      ],
    });
    await fixture.whenStable();

    expect(text('[data-pass2]')).toContain('Passe 2 : 40 propositions, 20 gardées');
    expect([...el.querySelectorAll('[data-pass2] .replaced')].map((node) => node.textContent?.trim())).toEqual([
      '10 remplacées par « Historique Q-1 »',
      '5 remplacées par « Arbitrage IA »',
      '3 remplacées par « Modèle ML »',
      '2 remplacées par « ETAPE_FUTURE »',
    ]);
  });
});
