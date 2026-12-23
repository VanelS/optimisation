import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideTranslateService } from '@ngx-translate/core';
import { HaltCard } from './halt-card';

describe('HaltCard', () => {
  let fixture: ComponentFixture<HaltCard>;
  let http: HttpTestingController;
  let el: HTMLElement;
  const button = (name: string) => el.querySelector<HTMLButtonElement>(`[data-action="${name}"]`);
  const box = (step: string) => el.querySelector<HTMLInputElement>(`input[data-step="${step}"]`)!;
  /** Chooses to continue despite the KO: the steps and the confirmation only show from there. */
  const chooseToContinue = async () => {
    button('continue')!.click();
    await fixture.whenStable();
  };

  beforeEach(async () => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting(), provideTranslateService()] });
    fixture = TestBed.createComponent(HaltCard);
    fixture.componentRef.setInput('runId', 'R1');
    fixture.componentRef.setInput('ko', 150);
    http = TestBed.inject(HttpTestingController);
    el = fixture.nativeElement as HTMLElement;
    await fixture.whenStable();
  });

  it('offers to fix and rerun first, and asks before continuing', async () => {
    const reruns: void[] = [];
    fixture.componentInstance.rerun.subscribe(() => reruns.push(undefined));

    button('rerun')!.click();
    expect(reruns.length).toBe(1);
    expect(button('fix')!.getAttribute('aria-pressed')).toBe('true');
    expect(button('confirm')).toBeNull();
    // The steps only matter to the one who continues: they are not asked of the one who fixes.
    expect(el.querySelector('input[data-step]')).toBeNull();

    await chooseToContinue();

    // Nothing is sent before the confirmation.
    http.expectNone((r) => r.url.endsWith('/continue'));
    expect(button('continue')!.getAttribute('aria-pressed')).toBe('true');
    expect(button('confirm')).not.toBeNull();
    // One way out at a time.
    expect(button('rerun')).toBeNull();

    button('fix')!.click();
    await fixture.whenStable();
    expect(button('confirm')).toBeNull();
    expect(button('rerun')).not.toBeNull();
  });

  it('disables its actions while the run is being resumed, then tells the page', async () => {
    const continued: void[] = [];
    fixture.componentInstance.continued.subscribe(() => continued.push(undefined));
    await chooseToContinue();

    button('confirm')!.click();
    await fixture.whenStable();

    const request = http.expectOne((r) => r.url.endsWith('/executions/R1/continue'));
    expect([button('confirm')!.disabled, button('fix')!.disabled, button('continue')!.disabled]).toEqual([true, true, true]);
    expect(box('rules_pass2').matches(':disabled')).toBe(true);
    expect(continued.length).toBe(0);

    request.flush({ run_id: 'R1', control_id: 'manual_entries_categorization', control_version: 'v001', status: 'queued', warnings: [] });
    await fixture.whenStable();
    expect(continued.length).toBe(1);
  });

  it('proposes the six steps with pass 1 alone on and locked', async () => {
    await chooseToContinue();
    const boxes = [...el.querySelectorAll<HTMLInputElement>('input[data-step]')];

    expect(boxes.map((b) => b.dataset['step'])).toEqual(['rules_pass1', 'rules_pass2', 'q1', 'ml', 'ai', 'preexisting']);
    expect(boxes.map((b) => b.checked)).toEqual([true, false, false, false, false, false]);
    expect(box('rules_pass1').disabled).toBe(true);
    expect(box('rules_pass2').disabled).toBe(false);
  });

  it('locks a step the run cannot play and says why', async () => {
    fixture.componentRef.setInput('available', { rules_pass1: true, rules_pass2: true, q1: false, ml: false, ai: true, preexisting: true });
    await chooseToContinue();

    expect([box('q1').disabled, box('ml').disabled, box('ai').disabled]).toEqual([true, true, false]);
    expect(box('q1').closest('label')?.textContent).toContain('EXECUTIONS.FUSED.STEP_UNAVAILABLE.Q1');
    // Beside the KO the list is narrow: each step is said in a few words, the reason it cannot be played in full.
    expect(box('ai').closest('label')?.textContent).toContain('EXECUTIONS.FUSED.STEP_BRIEF.AI');
  });

  it('says in which order the chosen steps will be played, whatever the order they were chosen in', async () => {
    await chooseToContinue();
    box('ai').click();
    box('rules_pass2').click();
    await fixture.whenStable();

    expect([...el.querySelectorAll('.order .played')].map((step) => step.textContent?.trim())).toEqual([
      'EXECUTIONS.FUSED.STEP_CHOICE.RULES_PASS1',
      'EXECUTIONS.FUSED.STEP_CHOICE.RULES_PASS2',
      'EXECUTIONS.FUSED.STEP_CHOICE.AI',
    ]);
  });

  it('sends the chosen steps when continuing despite the KO', async () => {
    await chooseToContinue();
    box('rules_pass2').click();
    await fixture.whenStable();
    button('confirm')!.click();
    await fixture.whenStable();

    const request = http.expectOne((r) => r.url.endsWith('/executions/R1/continue'));
    expect(request.request.body).toEqual({
      steps: { rules_pass1: true, rules_pass2: true, q1: false, ml: false, ai: false, preexisting: false },
    });
  });

  it('keeps the chosen steps when the user hesitates between the two ways out', async () => {
    await chooseToContinue();
    box('q1').click();
    await fixture.whenStable();
    button('fix')!.click();
    await fixture.whenStable();
    await chooseToContinue();

    expect(box('q1').checked).toBe(true);
  });

  it('starts the categorization in one click when the run only waits for the choice', async () => {
    fixture.componentRef.setInput('reason', 'choice');
    fixture.componentRef.setInput('ko', 0);
    await fixture.whenStable();

    // Nothing to accept: no "continue anyway", no confirmation, and rerunning stays possible.
    expect(button('continue')).toBeNull();
    expect(button('fix')).toBeNull();
    expect(button('rerun')).not.toBeNull();
    expect(el.querySelector('#halt-title')?.textContent).toContain('EXECUTIONS.FUSED.STEPS_TITLE');
    // The steps are the whole decision here: each one is explained in full.
    expect(box('ai').closest('label')?.textContent).toContain('EXECUTIONS.FUSED.STEP_HINT.AI');

    box('preexisting').click();
    await fixture.whenStable();
    button('start')!.click();
    await fixture.whenStable();

    const request = http.expectOne((r) => r.url.endsWith('/executions/R1/continue'));
    expect(request.request.body.steps).toEqual({ rules_pass1: true, rules_pass2: false, q1: false, ml: false, ai: false, preexisting: true });
    expect(button('start')!.disabled).toBe(true);
  });

  it('does not speak of zero KO when only a check to review blocks the run', async () => {
    fixture.componentRef.setInput('ko', 0);
    await fixture.whenStable();

    expect(button('continue')!.textContent).toContain('EXECUTIONS.FUSED.CONTINUE');
    expect(button('continue')!.textContent).not.toContain('EXECUTIONS.FUSED.CONTINUE_WITH');
    expect(button('continue')!.textContent).toContain('EXECUTIONS.FUSED.CONFIRM_TEXT_ESCALATED');
  });

  it('shows why the server refused and lets the user act again, their steps still chosen', async () => {
    await chooseToContinue();
    box('ai').click();
    await fixture.whenStable();
    button('confirm')!.click();
    await fixture.whenStable();

    http
      .expectOne((r) => r.url.endsWith('/executions/R1/continue'))
      .flush({ detail: 'La synthèse de l’enrichissement a changé.' }, { status: 409, statusText: 'Conflict' });
    await fixture.whenStable();

    expect(el.querySelector('[role="alert"]')?.textContent).toContain('La synthèse de l’enrichissement a changé.');
    expect([button('confirm')!.disabled, button('fix')!.disabled]).toEqual([false, false]);
    expect(box('ai').checked).toBe(true);
  });
});
