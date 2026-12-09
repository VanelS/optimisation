import { JudgedRow } from '../../../core/models';
import { isAnalysisClosed, operatorList, pageColumns, rowValues } from './evaluation-rows';
import { sortRows } from './rows-grid';

const row = (key: string, rule: string | null, section: unknown): JudgedRow => ({
  identity_key: key,
  identity: { section },
  source: {},
  control_status: 'ko',
  control_rule: rule,
});

describe('sortRows', () => {
  const rows = [row('a', 'unit_mgr_missing', 'S10'), row('b', null, 'S2'), row('c', 'books_incoherent', 'S1')];

  it('keeps the server order without a sort', () => {
    expect(sortRows(rows, null)).toBe(rows);
  });

  it('sorts identity columns naturally in both directions', () => {
    expect(sortRows(rows, { key: 'id:section', dir: 1 }).map((r) => r.identity_key)).toEqual(['c', 'b', 'a']);
    expect(sortRows(rows, { key: 'id:section', dir: -1 }).map((r) => r.identity_key)).toEqual(['a', 'b', 'c']);
  });

  it('puts empty values last whatever the direction', () => {
    expect(sortRows(rows, { key: 'rule', dir: 1 }).map((r) => r.identity_key)).toEqual(['c', 'a', 'b']);
    expect(sortRows(rows, { key: 'rule', dir: -1 }).map((r) => r.identity_key)).toEqual(['a', 'c', 'b']);
  });
});

describe('evaluation-rows readers', () => {
  it('reads nested or flat row values and derives columns', () => {
    expect(rowValues({ row_uid: 'u', values: { a: 1 } })).toEqual({ a: 1 });
    expect(rowValues({ row_uid: 'u', a: 1, b: 2 })).toEqual({ a: 1, b: 2 });
    expect(pageColumns({ total: 1, items: [{ row_uid: 'u', a: 1 }] })).toEqual(['a']);
    expect(pageColumns({ total: 1, columns: ['x'], rows: [] })).toEqual(['x']);
  });

  it('accepts operators as a list or wrapped, and the closed analysis variants', () => {
    expect(operatorList([{ id: 'o1' }]).map((o) => o.id)).toEqual(['o1']);
    expect(operatorList({ operators: [{ id: 'o2' }, { nope: 1 }] }).map((o) => o.id)).toEqual(['o2']);
    expect(operatorList(null)).toEqual([]);
    expect(isAnalysisClosed({ status: 'cloturee' })).toBe(true);
    expect(isAnalysisClosed({ status: 'ouverte' })).toBe(false);
    expect(isAnalysisClosed(null)).toBe(false);
  });
});
