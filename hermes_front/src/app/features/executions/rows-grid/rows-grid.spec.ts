import { isAnalysisClosed, operatorList, pageColumns, rowValues } from './evaluation-rows';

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
