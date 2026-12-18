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

describe('Api.uploadInput', () => {
  it('sends the bare file name, never the folder path a folder picker gives the browser', () => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    const api = TestBed.inject(Api);
    const http = TestBed.inject(HttpTestingController);
    const append = vi.spyOn(FormData.prototype, 'append');
    const file = new File(['a;b\n1;2\n'], 'accounts.csv', { type: 'text/csv' });
    // Chrome names a file picked with <input webkitdirectory> "folder/accounts.csv" in the
    // multipart body unless the name is given explicitly; the back end rejects names with a "/".
    Object.defineProperty(file, 'webkitRelativePath', { value: 'OD_2026_11/accounts.csv' });
    api.uploadInput(file, null, 'od_data_generation').subscribe();
    expect(append).toHaveBeenCalledWith('file', file, 'accounts.csv');
    http.expectOne((r) => r.url.endsWith('/inputs')).flush({});
    http.verify();
    append.mockRestore();
  });
});
