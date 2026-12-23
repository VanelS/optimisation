import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { CONTINUE_ERROR_KEY, FusedRunApi, continueError } from './fused-run-api';

describe('FusedRunApi', () => {
  const setup = () => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    return { api: TestBed.inject(FusedRunApi), http: TestBed.inject(HttpTestingController) };
  };

  it('resumes a halted run with an empty POST on its continue route', () => {
    const { api, http } = setup();

    api.continue('R 1').subscribe();

    const request = http.expectOne((r) => r.url.endsWith('/executions/R%201/continue'));
    expect(request.request.method).toBe('POST');
    expect(request.request.body).toEqual({});
    http.verify();
  });

  it('sends the chosen steps when the user made a choice', () => {
    const { api, http } = setup();
    const steps = { rules_pass1: true, rules_pass2: true, q1: false, ml: false, ai: false, preexisting: false };

    api.continue('R1', steps).subscribe();

    expect(http.expectOne((r) => r.url.endsWith('/executions/R1/continue')).request.body).toEqual({ steps });
    http.verify();
  });

  it('lists and addresses the files of one phase', () => {
    const { api, http } = setup();

    api.artifacts('R1', 'enrichment').subscribe();

    const request = http.expectOne((r) => r.url.endsWith('/executions/R1/artifacts'));
    expect(request.request.params.get('phase')).toBe('enrichment');
    expect(api.artifactUrl('R1', 'synthese od.csv', 'enrichment')).toMatch(/\/executions\/R1\/artifacts\/synthese%20od\.csv\?phase=enrichment$/);
    http.verify();
  });
});

describe('continueError', () => {
  it('shows the reason the server gives when it refuses', () => {
    const refused = new HttpErrorResponse({ status: 409, error: { detail: 'La synthèse de l’enrichissement a changé.' } });

    expect(continueError(refused)).toBe('La synthèse de l’enrichissement a changé.');
  });

  it('falls back on the screen message for any other failure', () => {
    expect(continueError(new HttpErrorResponse({ status: 422, error: { detail: 'La passe 1 ne peut pas être décochée.' } }))).toBe(
      'La passe 1 ne peut pas être décochée.',
    );
    expect(continueError(new HttpErrorResponse({ status: 500 }))).toBe(CONTINUE_ERROR_KEY);
    expect(continueError(new HttpErrorResponse({ status: 409, error: { detail: { code: 'X' } } }))).toBe(CONTINUE_ERROR_KEY);
    expect(continueError(new HttpErrorResponse({ status: 503, error: { detail: 'pool' } }))).toBe(CONTINUE_ERROR_KEY);
  });
});
