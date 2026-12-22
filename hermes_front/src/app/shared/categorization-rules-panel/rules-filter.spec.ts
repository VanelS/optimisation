import { CategorizationRule } from '../../core/categorization-expression';
import {
  NO_FILTERS,
  RuleColumn,
  RuleColumnFilter,
  RuleFilters,
  RuleReadings,
  filterRules,
  hasFilters,
  macroOptions,
  prunedFilters,
  ruleDescription,
  submacroOptions,
  valueCounts,
  withColumnFilter,
} from './rules-filter';

const RULES: CategorizationRule[] = [
  {
    rule_id: 4,
    macro_category: 'Fees',
    submacro_category: 'Brokerage',
    conditions: [
      { column: 'PCI', op: 'eq', value: '601000' },
      { column: 'Section', op: 'in', value: ['A12', 'A13'] },
    ],
  },
  {
    rule_id: 2,
    enabled: false,
    macro_category: 'Fees',
    submacro_category: 'Custody',
    conditions: [{ column: 'PCI', op: 'eq', value: '602000' }],
  },
  {
    rule_id: 3,
    macro_category: 'Valuation',
    submacro_category: 'Missing',
    macro_only: true,
    conditions: [
      {
        expression_version: 1,
        expression: {
          type: 'call',
          position: 3,
          name: 'contains',
          args: [
            { type: 'column', position: 12, value: 'PCI_Description' },
            { type: 'literal', position: 30, value: 'Swap' },
          ],
        },
      },
    ],
  },
  {
    rule_id: 7,
    enabled: true,
    macro_category: 'Funding',
    submacro_category: 'Brokerage',
    conditions: [{ column: 'Entity', op: 'eq', value: 'NX000' }],
    macro_conditions: [{ column: 'Section', op: 'eq', value: 'B20' }],
    submacro_conditions: [{ column: 'Desk', op: 'eq', value: 'FX' }],
  },
];

const among = (column: RuleColumn, ...values: string[]): RuleColumnFilter => ({ column, op: 'in', values });
const except = (column: RuleColumn, ...values: string[]): RuleColumnFilter => ({ column, op: 'not_in', values });
const between = (column: RuleColumn, min: number | null, max: number | null): RuleColumnFilter => ({ column, op: 'between', min, max });
const ids = (filters: Partial<RuleFilters>, readings?: RuleReadings) =>
  filterRules(RULES, { ...NO_FILTERS, ...filters }, readings).map((r) => r.rule_id);
const by = (...columns: RuleColumnFilter[]) => ids({ columns });

describe('ruleDescription', () => {
  it('is computed from every condition of the rule, the ones of a single dimension included', () => {
    expect(ruleDescription(RULES[0])).toBe("[PCI] eq '601000' and [Section] in ('A12', 'A13')");
    expect(ruleDescription(RULES[2])).toBe("contains([PCI_Description], 'Swap')");
    expect(ruleDescription(RULES[3])).toBe("[Entity] eq 'NX000' and [Section] eq 'B20' and [Desk] eq 'FX'");
  });
});

describe('filterRules', () => {
  it('lists every rule by number without any filter', () => {
    expect(ids({})).toEqual([2, 3, 4, 7]);
    expect(hasFilters(NO_FILTERS)).toBe(false);
  });

  it('filters a column on several values at once, or on every value but some', () => {
    expect(by(among('macro', 'Fees'))).toEqual([2, 4]);
    expect(by(among('macro', 'Fees', 'Funding'))).toEqual([2, 4, 7]);
    expect(by(except('macro', 'Fees'))).toEqual([3, 7]);
    expect(by(among('submacro', 'Brokerage'))).toEqual([4, 7]);
    expect(by(among('status', 'active'))).toEqual([3, 4, 7]);
    expect(by(among('status', 'inactive'))).toEqual([2]);
  });

  it('reads a rule of the second pass as a rule without a sub-macro, as the list shows it', () => {
    expect(by(among('submacro', ''))).toEqual([3]);
    expect(by(among('submacro', 'Missing'))).toEqual([]);
  });

  it('filters the conditions on a text, in what the list shows and in the description, whatever the case', () => {
    const shown: RuleReadings = { shown: (rule) => (rule.rule_id === 2 ? 'PCI est égal à « 602000 »' : '') };
    expect(by({ column: 'conditions', op: 'contains', value: 'SWAP' })).toEqual([3]);
    expect(ids({ columns: [{ column: 'conditions', op: 'contains', value: 'est égal à' }] }, shown)).toEqual([2]);
  });

  it('filters the number and the hits on a range, bounds included; a rule that was not counted has no hits', () => {
    expect(by(between('id', 3, 4))).toEqual([3, 4]);
    expect(by(between('id', 4, null))).toEqual([4, 7]);
    expect(by(between('id', null, 2))).toEqual([2]);
    const counted: RuleReadings = { hits: (rule) => ({ 2: 0, 3: 5, 4: 12 })[rule.rule_id] ?? null };
    expect(ids({ columns: [between('hits', null, 0)] }, counted)).toEqual([2]);
    expect(ids({ columns: [between('hits', 1, null)] }, counted)).toEqual([3, 4]);
    expect(ids({ columns: [between('hits', 0, null)] })).toEqual([]);
  });

  it('combines the columns with the free search: one rule, a subset or nothing', () => {
    expect(by(among('macro', 'Fees'), among('status', 'active'))).toEqual([4]);
    expect(ids({ columns: [among('submacro', 'Brokerage')], query: 'nx000' })).toEqual([7]);
    expect(by(among('macro', 'Fees'), among('submacro', 'Brokerage'), among('status', 'inactive'))).toEqual([]);
    expect(hasFilters({ ...NO_FILTERS, columns: [among('status', 'inactive')] })).toBe(true);
    expect(hasFilters({ ...NO_FILTERS, query: '  ' })).toBe(false);
  });

  it('searches the number, the macro, the sub-macro, the description and what the list shows, whatever the case', () => {
    expect(ids({ query: '7' })).toEqual([7]);
    expect(ids({ query: 'VALUATION' })).toEqual([3]);
    expect(ids({ query: 'custody' })).toEqual([2]);
    expect(ids({ query: 'swap' })).toEqual([3]);
    expect(ids({ query: "[desk] eq 'fx'" })).toEqual([7]);
    expect(ids({ query: 'a13' })).toEqual([4]);
    expect(ids({ query: 'nothing like this' })).toEqual([]);
    expect(ids({ query: 'commence par' }, { shown: (rule) => (rule.rule_id === 7 ? 'Entity commence par « NX »' : '') })).toEqual([7]);
  });
});

describe('the values a column filter offers', () => {
  const counts = (column: 'macro' | 'submacro' | 'status', ...columns: RuleColumnFilter[]) =>
    valueCounts(RULES, { query: '', columns }, column).map((v) => `${v.value}:${v.count}`);

  it('counts the rules of each value, the most frequent first', () => {
    expect(counts('macro')).toEqual(['Fees:2', 'Funding:1', 'Valuation:1']);
    expect(counts('status')).toEqual(['active:3', 'inactive:1']);
    expect(counts('submacro')).toEqual(['Brokerage:2', ':1', 'Custody:1']);
  });

  it('counts among the rules the other filters keep, and leaves out the filter of its own column', () => {
    expect(counts('submacro', among('macro', 'Fees'))).toEqual(['Brokerage:1', 'Custody:1']);
    expect(counts('macro', among('macro', 'Fees'))).toEqual(['Fees:2', 'Funding:1', 'Valuation:1']);
    expect(counts('macro', among('status', 'inactive'))).toEqual(['Fees:1']);
    expect(valueCounts(RULES, { query: 'nx000', columns: [] }, 'macro')).toEqual([{ value: 'Funding', count: 1 }]);
  });
});

describe('the filters of the columns', () => {
  it('keeps one filter per column: a new one replaces it, null removes it', () => {
    const one = withColumnFilter([], 'macro', among('macro', 'Fees'));
    const two = withColumnFilter(one, 'status', among('status', 'active'));
    expect(withColumnFilter(two, 'macro', among('macro', 'Funding'))).toEqual([among('status', 'active'), among('macro', 'Funding')]);
    expect(withColumnFilter(two, 'macro', null)).toEqual([among('status', 'active')]);
  });

  it('forgets a value no rule has any more: an orphan filter would hide everything', () => {
    const filters = [among('macro', 'Fees', 'Gone'), among('submacro', 'Gone'), between('id', 1, 3), except('status', 'archived')];
    expect(prunedFilters(filters, RULES)).toEqual([among('macro', 'Fees'), between('id', 1, 3)]);
    const kept = [among('macro', 'Fees')];
    expect(prunedFilters(kept, RULES)).toBe(kept);
  });
});

describe('filter options', () => {
  it('lists each macro once, in order', () => {
    expect(macroOptions(RULES)).toEqual(['Fees', 'Funding', 'Valuation']);
  });

  it('lists the sub-macros of the selected macro, or all of them', () => {
    expect(submacroOptions(RULES, '')).toEqual(['Brokerage', 'Custody', 'Missing']);
    expect(submacroOptions(RULES, 'Fees')).toEqual(['Brokerage', 'Custody']);
    expect(submacroOptions(RULES, 'Unknown')).toEqual([]);
  });
});
