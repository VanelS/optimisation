import { CategorizationRule, formatCondition } from '../../core/categorization-expression';

/** Columns of the rules list a filter can bear on. */
export type RuleColumn = 'id' | 'macro' | 'submacro' | 'conditions' | 'hits' | 'status';
/** Columns filtered by ticking values. */
export type ValueColumn = 'macro' | 'submacro' | 'status';
export type FilterFamily = 'values' | 'contains' | 'range';

/** How each column is filtered: a list of its values, a text it contains, or a range of numbers. */
export const FILTER_FAMILY: Record<RuleColumn, FilterFamily> = {
  id: 'range',
  macro: 'values',
  submacro: 'values',
  conditions: 'contains',
  hits: 'range',
  status: 'values',
};

/** Filter of one column, in the shape of the results table's filters. */
export type RuleColumnFilter =
  | { column: RuleColumn; op: 'in' | 'not_in'; values: string[] }
  | { column: RuleColumn; op: 'contains'; value: string }
  | { column: RuleColumn; op: 'between'; min: number | null; max: number | null };

/** Filters of the categorization rules list: a free search plus at most one filter per column. */
export interface RuleFilters {
  query: string;
  columns: RuleColumnFilter[];
}

/** What a filter reads of a rule beyond its own fields: the text the list shows, the hits of the run counted. */
export interface RuleReadings {
  shown?: (rule: CategorizationRule) => string;
  /** null: the rule was not counted. */
  hits?: (rule: CategorizationRule) => number | null;
}

export const NO_FILTERS: RuleFilters = { query: '', columns: [] };
export const ACTIVE = 'active';
export const INACTIVE = 'inactive';

export const hasFilters = (f: RuleFilters): boolean => !!f.query.trim() || f.columns.length > 0;

/**
 * What the rule tests, computed from its conditions (a rule has no description of its own):
 * the common conditions, then the ones of the macro alone and of the sub-macro alone.
 */
export function ruleDescription(rule: CategorizationRule): string {
  return [...rule.conditions, ...(rule.macro_conditions ?? []), ...(rule.submacro_conditions ?? [])]
    .map(formatCondition)
    .join(' and ');
}

/** Value of a rule in a column filtered by values; '' is the sub-macro of a rule of the second pass, as the list shows it. */
export function columnValue(rule: CategorizationRule, column: ValueColumn): string {
  if (column === 'macro') return rule.macro_category;
  if (column === 'submacro') return rule.macro_only ? '' : rule.submacro_category;
  return rule.enabled !== false ? ACTIVE : INACTIVE;
}

function passes(rule: CategorizationRule, filter: RuleColumnFilter, readings: RuleReadings): boolean {
  switch (filter.op) {
    case 'in':
    case 'not_in': {
      if (FILTER_FAMILY[filter.column] !== 'values') return true;
      const has = filter.values.includes(columnValue(rule, filter.column as ValueColumn));
      return filter.op === 'in' ? has : !has;
    }
    case 'contains': {
      const text = `${readings.shown?.(rule) ?? ''} ${ruleDescription(rule)}`.toLowerCase();
      return text.includes(filter.value.trim().toLowerCase());
    }
    case 'between': {
      const value = filter.column === 'id' ? rule.rule_id : filter.column === 'hits' ? (readings.hits?.(rule) ?? null) : null;
      if (value === null) return false;
      return (filter.min === null || value >= filter.min) && (filter.max === null || value <= filter.max);
    }
  }
}

function matches(rule: CategorizationRule, query: string, readings: RuleReadings): boolean {
  if (!query) return true;
  return `${rule.rule_id} ${rule.macro_category} ${rule.submacro_category} ${ruleDescription(rule)} ${readings.shown?.(rule) ?? ''}`
    .toLowerCase()
    .includes(query);
}

/**
 * Rules matching the free search and the filter of every column, by number. The free search reads the number, both
 * categories, the description and what the list shows for the rule.
 */
export function filterRules(rules: CategorizationRule[], filters: RuleFilters, readings: RuleReadings = {}): CategorizationRule[] {
  const query = filters.query.trim().toLowerCase();
  return rules
    .filter((rule) => matches(rule, query, readings) && filters.columns.every((filter) => passes(rule, filter, readings)))
    .sort((a, b) => a.rule_id - b.rule_id);
}

/**
 * Values a column filter offers, with the number of rules of each, the most frequent first. Counted among the rules
 * the search and the OTHER columns keep: the filter of the column itself is left out, so its other values stay offered.
 */
export function valueCounts(
  rules: CategorizationRule[],
  filters: RuleFilters,
  column: ValueColumn,
  readings: RuleReadings = {},
): { value: string; count: number }[] {
  const others = { query: filters.query, columns: filters.columns.filter((filter) => filter.column !== column) };
  const counts = new Map<string, number>();
  for (const rule of filterRules(rules, others, readings)) {
    const value = columnValue(rule, column);
    counts.set(value, (counts.get(value) ?? 0) + 1);
  }
  return [...counts]
    .map(([value, count]) => ({ value, count }))
    .sort((a, b) => b.count - a.count || a.value.localeCompare(b.value));
}

/** One filter per column: `next` replaces the filter of `column`, null removes it. */
export function withColumnFilter(columns: RuleColumnFilter[], column: RuleColumn, next: RuleColumnFilter | null): RuleColumnFilter[] {
  const others = columns.filter((filter) => filter.column !== column);
  return next ? [...others, next] : others;
}

/**
 * The filters without the values no rule has any more (a new version may drop a macro): an orphan filter would hide
 * everything. The same array when nothing changes.
 */
export function prunedFilters(columns: RuleColumnFilter[], rules: CategorizationRule[]): RuleColumnFilter[] {
  let changed = false;
  const kept: RuleColumnFilter[] = [];
  for (const filter of columns) {
    if ((filter.op !== 'in' && filter.op !== 'not_in') || FILTER_FAMILY[filter.column] !== 'values') {
      kept.push(filter);
      continue;
    }
    const known = new Set(rules.map((rule) => columnValue(rule, filter.column as ValueColumn)));
    const values = filter.values.filter((value) => known.has(value));
    if (values.length === filter.values.length) {
      kept.push(filter);
      continue;
    }
    changed = true;
    if (values.length) kept.push({ ...filter, values });
  }
  return changed ? kept : columns;
}

const distinct = (values: string[]): string[] => [...new Set(values)].sort((a, b) => a.localeCompare(b));

export const macroOptions = (rules: CategorizationRule[]): string[] => distinct(rules.map((r) => r.macro_category));

/** Sub-macros of the selected macro, or of every rule when no macro is selected. */
export const submacroOptions = (rules: CategorizationRule[], macro: string): string[] =>
  distinct(rules.filter((r) => !macro || r.macro_category === macro).map((r) => r.submacro_category));
