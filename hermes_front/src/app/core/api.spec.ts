import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Api } from './api';

describe('Api.deleteCategorizationRule', () => {
  it('passes the caller choice for make_champion (the back end defaults to false)', () => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    const api = TestBed.inject(Api);
    const http = TestBed.inject(HttpTestingController);
    api.deleteCategorizationRule('manual_entries_categorization', 7, false).subscribe();
    const req = http.expectOne((r) => r.url.endsWith('/controls/manual_entries_categorization/categorization-rules/7'));
    expect(req.request.method).toBe('DELETE');
    expect(req.request.params.get('make_champion')).toBe('false');
    http.verify();
  });
});
