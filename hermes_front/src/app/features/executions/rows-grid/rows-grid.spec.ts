import { ProcessedRow } from '../categorization-evaluations/evaluation.model';
import { bulkTarget, isAnalysisClosed, pageColumns, rowValues } from './evaluation-rows';

const row = (overrides: Partial<ProcessedRow> = {}): ProcessedRow => ({
  values: { Entity: 'NX000' },
  row_uid: 'u1',
  version: 2,
  status: 'to_follow',
  categories_modified: true,
  linked: true,
  ...overrides,
});

describe('evaluation-rows readers', () => {
  it('reads the processed values and derives the columns', () => {
    expect(rowValues(row())).toEqual({ Entity: 'NX000' });
    expect(pageColumns({ run_id: 'r', total: 1, limit: 100, offset: 0, columns: [], rows: [row()] })).toEqual(['Entity']);
    expect(pageColumns({ run_id: 'r', total: 0, limit: 100, offset: 0, columns: ['x'], rows: [] })).toEqual(['x']);
  });

  it('selects only rows linked to an evaluation', () => {
    expect(bulkTarget(row())).toEqual({ row_uid: 'u1', version: 2, status: 'to_follow' });
    expect(bulkTarget(row({ linked: false }))).toBeNull();
    expect(bulkTarget(row({ row_uid: null }))).toBeNull();
  });

  it('reads the closed analysis', () => {
    expect(isAnalysisClosed({ status: 'cloturee' })).toBe(true);
    expect(isAnalysisClosed({ status: 'ouverte' })).toBe(false);
    expect(isAnalysisClosed(null)).toBe(false);
  });
});
