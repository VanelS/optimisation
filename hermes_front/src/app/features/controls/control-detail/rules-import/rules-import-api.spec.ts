import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { RulesImportApi, importError } from './rules-import-api';

describe('RulesImportApi', () => {
  it('previews then saves the rules of an uploaded mapping file, with the digest the preview returned', () => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    const api = TestBed.inject(RulesImportApi);
    const http = TestBed.inject(HttpTestingController);

    api.preview('manual_entries_categorization', 'mapping.xlsx').subscribe();
    const preview = http.expectOne((r) => r.url.endsWith('/controls/manual_entries_categorization/categorization-rules/import/preview'));
    expect(preview.request.method).toBe('POST');
    expect(preview.request.body).toEqual({ filename: 'mapping.xlsx', mode: 'replace' });

    api.save('manual_entries_categorization', 'mapping.xlsx', 'abc123', false).subscribe();
    const save = http.expectOne((r) => r.url.endsWith('/controls/manual_entries_categorization/categorization-rules/import'));
    expect(save.request.body).toEqual({ filename: 'mapping.xlsx', rules_digest: 'abc123', make_champion: false, mode: 'replace' });
    http.verify();
  });

  it('previews and saves a merge when asked to, so that the saved rules are the previewed ones', () => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    const api = TestBed.inject(RulesImportApi);
    const http = TestBed.inject(HttpTestingController);

    api.preview('manual_entries_categorization', 'export.xlsx', 'merge').subscribe();
    const preview = http.expectOne((r) => r.url.endsWith('/categorization-rules/import/preview'));
    expect(preview.request.body).toEqual({ filename: 'export.xlsx', mode: 'merge' });

    api.save('manual_entries_categorization', 'export.xlsx', 'abc123', true, 'merge').subscribe();
    const save = http.expectOne((r) => r.url.endsWith('/categorization-rules/import'));
    expect(save.request.body).toEqual({ filename: 'export.xlsx', rules_digest: 'abc123', make_champion: true, mode: 'merge' });
    http.verify();
  });

  it('downloads the workbook of the rules it is given, or of every rule', () => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    const api = TestBed.inject(RulesImportApi);
    const http = TestBed.inject(HttpTestingController);
    const received: Blob[] = [];

    api.export('manual_entries_categorization', [4, 2]).subscribe((blob) => received.push(blob));
    const filtered = http.expectOne((r) => r.url.endsWith('/controls/manual_entries_categorization/categorization-rules/export'));
    expect(filtered.request.method).toBe('POST');
    expect(filtered.request.body).toEqual({ rule_ids: [4, 2] });
    expect(filtered.request.responseType).toBe('blob');
    filtered.flush(new Blob(['xlsx']));
    expect(received.length).toBe(1);

    api.export('manual_entries_categorization', null).subscribe();
    const all = http.expectOne((r) => r.url.endsWith('/categorization-rules/export'));
    expect(all.request.body).toEqual({ rule_ids: null });
    http.verify();
  });

  it('gives the reason of a refused export, although the answer is a file', async () => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    const api = TestBed.inject(RulesImportApi);
    const http = TestBed.inject(HttpTestingController);
    const failed = new Promise<HttpErrorResponse>((resolve) => api.export('manual_entries_categorization', [31]).subscribe({ error: resolve }));

    const refusal = new Blob([JSON.stringify({ detail: 'Règle 31 : aucune formule ne peut l’écrire.' })], { type: 'application/json' });
    http.expectOne((r) => r.url.endsWith('/categorization-rules/export')).flush(refusal, { status: 422, statusText: 'Unprocessable Entity' });

    const error = await failed;
    expect(error.status).toBe(422);
    expect(importError(error).message).toBe('Règle 31 : aucune formule ne peut l’écrire.');
  });
});

describe('importError', () => {
  const error = (detail: unknown) => new HttpErrorResponse({ status: 422, error: { detail } });

  it('keeps the cells of the formulas that do not compile', () => {
    const parsed = importError(error({ message: '1 formule(s) du mapping ne se compilent pas.', diagnostics: [{ cell: 'B3', message: 'x' }] }));
    expect(parsed.message).toBe('1 formule(s) du mapping ne se compilent pas.');
    expect(parsed.diagnostics.map((d) => d.cell)).toEqual(['B3']);
  });

  it('reads a plain message, and nothing from an unexpected body', () => {
    expect(importError(error('Le fichier ne donne plus les règles de l’aperçu.'))).toEqual({
      message: 'Le fichier ne donne plus les règles de l’aperçu.',
      diagnostics: [],
    });
    expect(importError(new HttpErrorResponse({ status: 500 }))).toEqual({ message: null, diagnostics: [] });
  });
});
