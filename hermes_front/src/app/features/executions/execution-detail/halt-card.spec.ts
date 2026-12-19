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
