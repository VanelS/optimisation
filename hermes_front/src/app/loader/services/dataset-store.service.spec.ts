import { TestBed } from '@angular/core/testing';
import { DraftRegistry } from '../../services/draft-registry';
import { DatasetStoreService, isDatasetStoreDraft } from './dataset-store.service';

describe('DatasetStoreService', () => {
  let store: DatasetStoreService;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [{ provide: DraftRegistry, useValue: { register: () => () => undefined } }],
    });
    store = TestBed.inject(DatasetStoreService);
    store.workbook.set({
      id: 'wb-1',
      fichier: 'Sections_2026-11.xlsx',
      taille: '12 Ko',
      feuilles: [{ nom: 'Book managers', rows: [['Title'], ['Section', 'Manager'], ['SEC-A', 'L. Bernard'], ['SEC-B', '']] }],
    });
    store.detection.set({ 'Book managers': 'A2:B4' });
  });

  it('builds a pending dataset from the selection and validates it', () => {
    store.selection.set(store.detectedRange());
    store.buildExcelPending();
    const p = store.pending()!;
    expect(p).toMatchObject({ name: 'book_managers', sheet: 'Book managers', range: 'A2:B4', filenamePattern: 'Sections_*-*.xlsx' });
    expect(p.cols.map((c) => c.name)).toEqual(['Section', 'Manager']);
    expect(p.mapping).toEqual({ Section: 'section', Manager: 'manager' });
    const { dataset } = store.commit();
    expect(dataset?.rowCount).toBe(2);
    expect(store.pending()).toBeNull();
    expect(store.highlights().map((h) => h.label)).toEqual(['LOADER.GRID.DETECTED', 'book_managers']);
  });

  it('refuses duplicate and empty names, and keeps the id when editing', () => {
    store.selection.set(store.detectedRange());
    store.buildExcelPending();
    const first = store.commit().dataset!;
    store.selection.set(store.detectedRange());
    store.buildExcelPending();
    expect(store.pending()!.name).toBe('book_managers_2');
    store.patchPending({ name: 'BOOK_MANAGERS' });
    expect(store.commit().error).toBe('LOADER.CONFIG.ERR_NAME_TAKEN');
    store.patchPending({ name: '  ' });
    expect(store.commit().error).toBe('LOADER.CONFIG.ERR_NAME_REQUIRED');
    store.cancelPending();

    store.edit(first.id);
    store.patchPending({ name: 'managers' });
    expect(store.commit().dataset?.id).toBe(first.id);
    expect(store.datasets().map((d) => d.name)).toEqual(['managers']);
  });

  it('accepts only well-formed drafts (metadata, no rows)', () => {
    const meta = {
      id: 'x',
      name: 'n',
      kind: 'excel',
      fileName: 'f.xlsx',
      workbookId: null,
      databaseId: null,
      sheet: 'S',
      range: 'A1:B2',
      sql: null,
      cols: [{ name: 'a', type: 'texte' }],
      mapping: {},
      rowCount: 3,
      descriptorId: null,
    };
    expect(isDatasetStoreDraft({ source: 'excel', datasets: [meta] })).toBe(true);
    expect(isDatasetStoreDraft({ source: 'ftp', datasets: [] })).toBe(false);
    expect(isDatasetStoreDraft({ source: 'demo', datasets: [{ ...meta, kind: 'csv' }] })).toBe(false);
    expect(isDatasetStoreDraft({ source: 'demo', datasets: [{ ...meta, rowCount: '3' }] })).toBe(false);
    expect(isDatasetStoreDraft({ source: 'demo' })).toBe(false);
  });
});
