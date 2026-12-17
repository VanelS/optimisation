import {
  ExplorerColumn,
  ExplorerFilter,
  bandsOf,
  confidenceRatio,
  displayColumns,
  groupsOf,
  isFilterable,
  columnLabel,
  readOverrides,
  requestedColumns,
  sameColumns,
  scopeParams,
  setVisibility,
  summarize,
  valueLabel,
  withFilter,
  writeOverrides,
} from './explorer.model';

const col = (name: string, group: ExplorerColumn['group'], kind: ExplorerColumn['kind'] = 'text', visible = true): ExplorerColumn => ({
  name,
  group,
  kind,
  default_visible: visible,
});

const CATALOG = [
  col('control_status', 'control', 'status'),
  col('control_rule', 'control'),
  col('disposition', 'control', 'disposition'),
  col('macro_category', 'categorization'),
  col('Key', 'entry'),
  col('Amount BaseCcy M€', 'entry', 'number'),
  col('Department_Letter', 'departments', 'text', false),
  col('Department_Code', 'departments', 'text', false),
];

describe('column visibility', () => {
  it('requests the default columns with the pinned identity column first', () => {
    expect(requestedColumns(CATALOG, {}, 'Key')).toEqual([
      'Key',
      'control_status',
      'control_rule',
      'disposition',
      'macro_category',
      'Amount BaseCcy M€',
    ]);
  });

  it('keeps the pinned column even when its group is hidden', () => {
    const hidden = setVisibility({}, CATALOG.filter((c) => c.group === 'entry'), false);
    expect(requestedColumns(CATALOG, hidden, 'Key')).toEqual(['Key', 'control_status', 'control_rule', 'disposition', 'macro_category']);
  });

  it('stores only the choices that differ from the default', () => {
    const departments = CATALOG.filter((c) => c.group === 'departments');
    const shown = setVisibility({}, departments, true);
    expect(shown).toEqual({ Department_Letter: true, Department_Code: true });
    expect(setVisibility(shown, departments, false)).toEqual({});
  });

  it('counts the shown columns of each group, in business order', () => {
    const groups = groupsOf(CATALOG, { macro_category: false });
    expect(groups.map((g) => [g.group, g.shown, g.columns.length])).toEqual([
      ['control', 3, 3],
      ['categorization', 0, 1],
      ['entry', 2, 2],
      ['departments', 0, 2],
    ]);
  });

  it('displays a loaded page pinned first, then in catalogue order, with one band per run of a group', () => {
    const shown = displayColumns(CATALOG, ['macro_category', 'Key', 'control_status', 'Amount BaseCcy M€'], 'Key');
    expect(shown.map((c) => c.name)).toEqual(['Key', 'control_status', 'macro_category', 'Amount BaseCcy M€']);
    expect(bandsOf(shown, 'Key')).toEqual([
      { group: 'key', span: 1 },
      { group: 'control', span: 1 },
      { group: 'categorization', span: 1 },
      { group: 'entry', span: 1 },
    ]);
  });

  it('compares column lists whatever their order', () => {
    expect(sameColumns(['a', 'b'], ['b', 'a'])).toBe(true);
    expect(sameColumns(['a', 'b'], ['a', 'c'])).toBe(false);
    expect(sameColumns(null, [])).toBe(false);
  });
});

describe('filters', () => {
  const entity: ExplorerFilter = { column: 'Entity', op: 'in', values: ['PA01', 'NX02', 'PA03', null] };

  it('keeps one filter per column and removes it with null', () => {
    const first = withFilter([], 'Entity', entity);
    const replaced = withFilter(first, 'Entity', { column: 'Entity', op: 'contains', value: 'PA' });
    expect(replaced).toEqual([{ column: 'Entity', op: 'contains', value: 'PA' }]);
    expect(withFilter(replaced, 'Entity', null)).toEqual([]);
  });

  it('builds the query of a scope, optionally without one column (its own value list)', () => {
    const amount: ExplorerFilter = { column: 'Amount', op: 'between', min: 0, max: null };
    expect(scopeParams({ status: 'ko', filters: [entity, amount] }, 'Entity')).toEqual({
      status: 'ko',
      filters: JSON.stringify([amount]),
    });
    expect(scopeParams({ status: '', filters: [] })).toEqual({ status: null, filters: null });
  });

  it('summarizes a long value list for its chip', () => {
    expect(summarize(entity)).toEqual({ kind: 'values', values: ['PA01', 'NX02'], more: 2, negated: false });
    expect(summarize({ column: 'x', op: 'not_empty' })).toEqual({ kind: 'not_empty' });
  });

  it('leaves the status column to the status switch', () => {
    expect(isFilterable(CATALOG[0])).toBe(false);
    expect(isFilterable(CATALOG[2])).toBe(true);
  });
});

describe('labels', () => {
  const t = (key: string) => ({ 'EXECUTIONS.EXPLORER.COL.macro_category': 'Macro', 'STATUS.KO': 'KO', 'COMMON.YES': 'Oui' })[key] ?? key;

  it('names known columns and makes technical names readable', () => {
    expect(columnLabel('macro_category', t)).toBe('Macro');
    expect(columnLabel('Accounting_Event_Code', t)).toBe('Accounting Event Code');
    expect(columnLabel('_source_row', t)).toBe('Source row');
  });

  it('shows values the way the table does', () => {
    expect(valueLabel('status', 'ko', t)).toBe('KO');
    expect(valueLabel('bool', true, t)).toBe('Oui');
    expect(valueLabel('disposition', 'none', t)).toBe('EXECUTIONS.EXPLORER.NOT_JUDGED');
    expect(valueLabel('text', null, t)).toBe('EXECUTIONS.EXPLORER.EMPTY_VALUE');
  });
});

describe('cells', () => {
  it('reads a confidence written as a ratio or a percentage', () => {
    expect(confidenceRatio(0.87)).toBe(0.87);
    expect(confidenceRatio(87)).toBe(0.87);
    expect(confidenceRatio(140)).toBeNull();
    expect(confidenceRatio('0.5')).toBeNull();
  });
});

describe('preferences', () => {
  afterEach(() => localStorage.clear());

  it('remembers column choices per control and ignores anything malformed', () => {
    writeOverrides('manual_entries_categorization', { Isin: true });
    expect(readOverrides('manual_entries_categorization')).toEqual({ Isin: true });
    localStorage.setItem('hermes.rows-explorer.v1.other', '{"a": 1, "b": false}');
    expect(readOverrides('other')).toEqual({ b: false });
    localStorage.setItem('hermes.rows-explorer.v1.broken', 'not json');
    expect(readOverrides('broken')).toEqual({});
  });
});
