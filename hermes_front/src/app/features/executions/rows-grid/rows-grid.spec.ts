import { ProcessedRow } from '../categorization-evaluations/evaluation.model';
import { ExplorerColumn } from '../rows-explorer/explorer.model';
import { bulkTarget, evaluationCatalog, isAnalysisClosed, pageColumns, rowValues, shownColumns } from './evaluation-rows';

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

const col = (name: string, group: ExplorerColumn['group'], visible: boolean, kind: ExplorerColumn['kind'] = 'text'): ExplorerColumn => ({
  name,
  group,
  kind,
  default_visible: visible,
});

describe('columns of the categorization table', () => {
  const catalog = [
    col('control_status', 'control', true, 'status'),
    col('macro_category', 'categorization', true),
    col('Entity', 'entry', true),
    col('Ledger_Group', 'other', false),
  ];
  const file = ['Ledger_Group', 'Entity', 'Unknown', 'macro_category', 'control_status'];

  it('follows the explorer order and default columns; columns it does not know stay, after', () => {
    expect(shownColumns(file, catalog, {})).toEqual(['control_status', 'macro_category', 'Entity', 'Unknown']);
  });

  it('applies the column choices', () => {
    expect(shownColumns(file, catalog, { Ledger_Group: true, Entity: false })).toEqual([
      'control_status',
      'macro_category',
      'Ledger_Group',
      'Unknown',
    ]);
  });

  it('keeps every column, in file order, without a catalogue', () => {
    expect(shownColumns(file, [], {})).toEqual(file);
  });

  it('leaves the judgement column to the judged mode', () => {
    expect(evaluationCatalog([...catalog, col('disposition', 'control', true, 'disposition')]).map((c) => c.name)).toEqual(
      catalog.map((c) => c.name),
    );
    expect(evaluationCatalog(null)).toEqual([]);
  });
});
