import { CategorizationRule } from '../../core/categorization-expression';
import {
  NO_FILTERS,
  RuleFilters,
  filterRules,
  hasFilters,
  macroOptions,
  ruleDescription,
  submacroOptions,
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

const ids = (filters: Partial<RuleFilters>) => filterRules(RULES, { ...NO_FILTERS, ...filters }).map((r) => r.rule_id);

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

  it('filters by macro, by sub-macro and by status', () => {
    expect(ids({ macro: 'Fees' })).toEqual([2, 4]);
    expect(ids({ submacro: 'Brokerage' })).toEqual([4, 7]);
    expect(ids({ status: 'active' })).toEqual([3, 4, 7]);
    expect(ids({ status: 'inactive' })).toEqual([2]);
  });

  it('combines the filters with the free search: one rule, a subset or nothing', () => {
    expect(ids({ macro: 'Fees', status: 'active' })).toEqual([4]);
    expect(ids({ submacro: 'Brokerage', query: 'nx000' })).toEqual([7]);
    expect(ids({ macro: 'Fees', submacro: 'Brokerage', status: 'inactive' })).toEqual([]);
    expect(hasFilters({ ...NO_FILTERS, status: 'inactive' })).toBe(true);
    expect(hasFilters({ ...NO_FILTERS, query: '  ' })).toBe(false);
  });

  it('searches the number, the macro, the sub-macro and the description, whatever the case', () => {
    expect(ids({ query: '7' })).toEqual([7]);
    expect(ids({ query: 'VALUATION' })).toEqual([3]);
    expect(ids({ query: 'custody' })).toEqual([2]);
    expect(ids({ query: 'swap' })).toEqual([3]);
    expect(ids({ query: "[desk] eq 'fx'" })).toEqual([7]);
    expect(ids({ query: 'a13' })).toEqual([4]);
    expect(ids({ query: 'nothing like this' })).toEqual([]);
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
