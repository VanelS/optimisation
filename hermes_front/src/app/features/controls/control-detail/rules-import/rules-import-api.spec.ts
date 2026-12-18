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
    expect(preview.request.body).toEqual({ filename: 'mapping.xlsx' });

    api.save('manual_entries_categorization', 'mapping.xlsx', 'abc123', false).subscribe();
    const save = http.expectOne((r) => r.url.endsWith('/controls/manual_entries_categorization/categorization-rules/import'));
    expect(save.request.body).toEqual({ filename: 'mapping.xlsx', rules_digest: 'abc123', make_champion: false });
    http.verify();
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
