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

  beforeEach(async () => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting(), provideTranslateService()] });
    fixture = TestBed.createComponent(HaltCard);
    fixture.componentRef.setInput('runId', 'R1');
    fixture.componentRef.setInput('ko', 150);
    fixture.componentRef.setInput('rows', 156);
    http = TestBed.inject(HttpTestingController);
    el = fixture.nativeElement as HTMLElement;
    await fixture.whenStable();
  });

  it('offers to rerun or to continue, and asks before continuing', async () => {
    const reruns: void[] = [];
    fixture.componentInstance.rerun.subscribe(() => reruns.push(undefined));

    button('rerun')!.click();
    expect(reruns.length).toBe(1);
    expect(button('confirm')).toBeNull();

    button('continue')!.click();
    await fixture.whenStable();

    // Nothing is sent before the confirmation.
    http.expectNone((r) => r.url.endsWith('/continue'));
    expect(button('confirm')).not.toBeNull();
    expect(button('continue')).toBeNull();

    button('cancel')!.click();
    await fixture.whenStable();
    expect(button('confirm')).toBeNull();
    expect(button('continue')).not.toBeNull();
  });

  it('disables its actions while the run is being resumed, then tells the page', async () => {
    const continued: void[] = [];
    fixture.componentInstance.continued.subscribe(() => continued.push(undefined));
    button('continue')!.click();
    await fixture.whenStable();

    button('confirm')!.click();
    await fixture.whenStable();

    const request = http.expectOne((r) => r.url.endsWith('/executions/R1/continue'));
    expect([button('confirm')!.disabled, button('cancel')!.disabled, button('rerun')!.disabled]).toEqual([true, true, true]);
    expect(continued.length).toBe(0);

    request.flush({ run_id: 'R1', control_id: 'manual_entries_categorization', control_version: 'v001', status: 'queued', warnings: [] });
    await fixture.whenStable();
    expect(continued.length).toBe(1);
  });

  const box = (step: string) => el.querySelector<HTMLInputElement>(`input[data-step="${step}"]`)!;

  it('proposes the six steps with pass 1 alone checked and locked', () => {
    const boxes = [...el.querySelectorAll<HTMLInputElement>('input[data-step]')];

    expect(boxes.map((b) => b.dataset['step'])).toEqual(['rules_pass1', 'rules_pass2', 'q1', 'ml', 'ai', 'preexisting']);
    expect(boxes.map((b) => b.checked)).toEqual([true, false, false, false, false, false]);
    expect(box('rules_pass1').disabled).toBe(true);
    expect(box('rules_pass2').disabled).toBe(false);
  });

  it('locks a step the run cannot play and says why', async () => {
    fixture.componentRef.setInput('available', { rules_pass1: true, rules_pass2: true, q1: false, ml: false, ai: true, preexisting: true });
    await fixture.whenStable();

    expect([box('q1').disabled, box('ml').disabled, box('ai').disabled]).toEqual([true, true, false]);
    expect(box('q1').closest('label')?.textContent).toContain('EXECUTIONS.FUSED.STEP_UNAVAILABLE.Q1');
    expect(box('ai').closest('label')?.textContent).toContain('EXECUTIONS.FUSED.STEP_HINT.AI');
  });

  it('sends the chosen steps when continuing despite the KO', async () => {
    box('rules_pass2').click();
    await fixture.whenStable();
    button('continue')!.click();
    await fixture.whenStable();
    button('confirm')!.click();
    await fixture.whenStable();

    const request = http.expectOne((r) => r.url.endsWith('/executions/R1/continue'));
    expect(request.request.body).toEqual({
      steps: { rules_pass1: true, rules_pass2: true, q1: false, ml: false, ai: false, preexisting: false },
    });
  });

  it('starts the categorization in one click when the run only waits for the choice', async () => {
    fixture.componentRef.setInput('reason', 'choice');
    fixture.componentRef.setInput('ko', 0);
    await fixture.whenStable();

    // Nothing to accept: no "continue anyway", no confirmation, and rerunning stays possible.
    expect(button('continue')).toBeNull();
    expect(button('rerun')).not.toBeNull();
    expect(el.querySelector('#halt-title')?.textContent).toContain('EXECUTIONS.FUSED.GATE_TITLE');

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

    expect(el.querySelector('.halt > p')?.textContent).toContain('EXECUTIONS.FUSED.HALT_TEXT_ESCALATED');
    expect(el.querySelector('.halt > p')?.textContent).not.toContain('EXECUTIONS.FUSED.HALT_TEXT ');

    button('continue')!.click();
    await fixture.whenStable();
    expect(el.textContent).toContain('EXECUTIONS.FUSED.CONFIRM_TEXT_ESCALATED');
  });

  it('shows why the server refused and lets the user act again', async () => {
    button('continue')!.click();
    await fixture.whenStable();
    button('confirm')!.click();
    await fixture.whenStable();

    http
      .expectOne((r) => r.url.endsWith('/executions/R1/continue'))
      .flush({ detail: 'La synthèse de l’enrichissement a changé.' }, { status: 409, statusText: 'Conflict' });
    await fixture.whenStable();

    expect(el.querySelector('[role="alert"]')?.textContent).toContain('La synthèse de l’enrichissement a changé.');
    expect(button('rerun')!.disabled).toBe(false);
    expect(button('continue')).not.toBeNull();
  });
});
