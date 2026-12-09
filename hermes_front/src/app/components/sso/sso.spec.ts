import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { provideTranslateService } from '@ngx-translate/core';
import { DraftRegistry } from '../../services/draft-registry';
import { Sso } from './sso';

const draft = {
  draft_id: 'd1',
  draft_type: 'control-creation',
  schema_version: 1,
  label: 'New control',
  created_at: '2026-12-09T10:00:00',
  updated_at: '2026-12-09T10:00:00',
  expires_at: '2999-01-01T00:00:00',
};

describe('Sso', () => {
  let http: HttpTestingController;
  let router: Router;

  beforeEach(() => {
    sessionStorage.clear();
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideTranslateService(),
      ],
    });
    http = TestBed.inject(HttpTestingController);
    router = TestBed.inject(Router);
    vi.spyOn(router, 'navigateByUrl').mockResolvedValue(true);
    vi.spyOn(router, 'navigate').mockResolvedValue(true);
  });

  function create(role = 'controller') {
    const fixture = TestBed.createComponent(Sso);
    http.expectOne('/api/me').flush({ email: 'a@b.c', role });
    return fixture;
  }
  const flushSession = () => http.match('/api/session').forEach((r) => r.flush({ status: 'active' }));

  it('sends users without an accepted role back to the login page', () => {
    create('visitor');
    expect(router.navigate).toHaveBeenCalledWith(['/login'], { queryParams: { error: 'unauthorized' } });
    http.expectNone('/api/session/drafts');
  });

  it('goes straight to the saved return URL when there is no draft', () => {
    sessionStorage.setItem('hermes-return-url', '/executions');
    create();
    flushSession();
    http.expectOne('/api/session/drafts').flush({ drafts: [] });
    expect(router.navigateByUrl).toHaveBeenCalledWith('/executions');
    expect(sessionStorage.getItem('hermes-return-url')).toBeNull();
  });

  it('lists drafts and resumes one through decrypt', async () => {
    const restore = vi.spyOn(TestBed.inject(DraftRegistry), 'queueRestore');
    const fixture = create();
    flushSession();
    http.expectOne('/api/session/drafts').flush({ drafts: [draft] });
    await fixture.whenStable();
    expect(fixture.nativeElement.textContent).toContain('New control');

    (fixture.nativeElement.querySelector('.draft .btn-primary') as HTMLButtonElement).click();
    http.expectOne('/api/session/drafts/d1').flush({ ...draft, ciphertext: 'x' });
    const decrypt = http.expectOne('/api/session/drafts/decrypt');
    expect(decrypt.request.body.envelope.draft_id).toBe('d1');
    decrypt.flush({ payload: { step: 2 } });
    expect(restore).toHaveBeenCalledWith('control-creation', 1, { step: 2 });
    expect(router.navigateByUrl).toHaveBeenCalledWith('/parametres');
  });

  it('shows a retryable error when drafts cannot be loaded', async () => {
    const fixture = create();
    flushSession();
    http.expectOne('/api/session/drafts').flush(null, { status: 500, statusText: 'Error' });
    await fixture.whenStable();
    expect(fixture.nativeElement.querySelector('[role="alert"]')).not.toBeNull();
    expect(router.navigateByUrl).not.toHaveBeenCalled();
  });
});
