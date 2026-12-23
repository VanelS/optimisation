import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideTranslateService } from '@ngx-translate/core';
import { StepGroup } from './fused-run';
import { HaltVerdict } from './halt-verdict.component';

const phase = (key: string, status: string, durationS: number | null = null): StepGroup => ({
  key,
  label: key,
  labelKey: `EXECUTIONS.FUSED.STEP.${key.toUpperCase()}`,
  status,
  children: [],
  durationS,
});

describe('HaltVerdict', () => {
  let fixture: ComponentFixture<HaltVerdict>;
  let el: HTMLElement;
  const digits = (selector: string) => el.querySelector(selector)?.textContent?.replace(/\D/g, '');
  const grow = (name: string) => el.querySelector<HTMLElement>(`[data-segment="${name}"]`)?.style.flexGrow;

  async function render(inputs: Record<string, unknown>): Promise<void> {
    TestBed.configureTestingModule({ providers: [provideTranslateService()] });
    fixture = TestBed.createComponent(HaltVerdict);
    for (const [name, value] of Object.entries(inputs)) fixture.componentRef.setInput(name, value);
    el = fixture.nativeElement as HTMLElement;
    await fixture.whenStable();
  }

  it('says how many entries block the categorization and how many are ready, in proportion', async () => {
    await render({ reason: 'ko', ko: 162, rows: 4982 });

    expect(el.querySelector('#verdict-title')?.textContent).toContain('EXECUTIONS.VERDICT.BLOCKED_MANY');
    expect(digits('[data-count="rows"]')).toBe('4982');
    expect(digits('[data-count="ready"]')).toBe('4820');
    expect(digits('[data-count="ko"]')).toBe('162');
    expect([grow('ready'), grow('ko')]).toEqual(['4820', '162']);
  });

  it('speaks of one entry in the singular', async () => {
    await render({ reason: 'ko', ko: 1, rows: 10 });

    expect(el.querySelector('#verdict-title')?.textContent).toContain('EXECUTIONS.VERDICT.BLOCKED_ONE');
  });

  it('says the entries are ready when the run only waits for the choice of the steps', async () => {
    await render({ reason: 'choice', ko: 0, rows: 4982 });

    expect(el.querySelector('#verdict-title')?.textContent).toContain('EXECUTIONS.VERDICT.READY_MANY');
    expect(el.querySelector('[data-segment="ko"]')).toBeNull();
    expect(digits('[data-count="ready"]')).toBe('4982');
  });

  it('does not speak of zero blocked entries when only a check to review blocks the run', async () => {
    await render({ reason: 'ko', ko: 0, rows: 4982 });

    expect(el.querySelector('#verdict-title')?.textContent).toContain('EXECUTIONS.VERDICT.ESCALATED');
    expect(el.textContent).not.toContain('EXECUTIONS.VERDICT.BLOCKED_');
  });

  it('adds the checks to review only when there are some', async () => {
    await render({ reason: 'ko', ko: 162, rows: 4982, review: 5 });
    expect(digits('[data-count="review"]')).toBe('5');

    fixture.componentRef.setInput('review', 0);
    await fixture.whenStable();
    expect(el.querySelector('[data-count="review"]')).toBeNull();
  });

  it('draws no bar when the run does not say how many entries it enriched', async () => {
    await render({ reason: 'ko', ko: 5, rows: null });

    expect(el.querySelector('[data-segment]')).toBeNull();
    expect(el.textContent).not.toContain('NaN');
  });

  it('shows the phases of the run, the finished ones with their time and the next one waiting', async () => {
    await render({
      reason: 'ko',
      ko: 5,
      rows: 50,
      phases: [phase('loading', 'done', 12), phase('enrichment', 'done', 161), phase('categorization', 'pending')],
    });

    const steps = [...el.querySelectorAll<HTMLElement>('.track li')];
    expect(steps.map((li) => li.dataset['state'])).toEqual(['done', 'done', 'waiting']);
    expect(steps[1].textContent).toContain('EXECUTIONS.FUSED.STEP.ENRICHMENT');
    expect(steps[1].querySelector('.time')?.textContent?.trim()).toBeTruthy();
    expect(steps[2].textContent).toContain('EXECUTIONS.VERDICT.WAITING_DECISION');
  });
});
