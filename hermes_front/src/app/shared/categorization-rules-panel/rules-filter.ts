import { CategorizationRule, formatCondition } from '../../core/categorization-expression';

export type StatusFilter = 'all' | 'active' | 'inactive';

/** Filters of the categorization rules list: a free search plus one choice per field. */
export interface RuleFilters {
  query: string;
  macro: string;
  submacro: string;
  status: StatusFilter;
}

export const NO_FILTERS: RuleFilters = { query: '', macro: '', submacro: '', status: 'all' };

export const hasFilters = (f: RuleFilters): boolean =>
  !!f.query.trim() || !!f.macro || !!f.submacro || f.status !== 'all';

/**
 * What the rule tests, computed from its conditions (a rule has no description of its own):
 * the common conditions, then the ones of the macro alone and of the sub-macro alone.
 */
export function ruleDescription(rule: CategorizationRule): string {
  return [...rule.conditions, ...(rule.macro_conditions ?? []), ...(rule.submacro_conditions ?? [])]
    .map(formatCondition)
    .join(' and ');
}

const isActive = (rule: CategorizationRule) => rule.enabled !== false;

/** Rules matching every filter, by number. The free search reads the number, both categories and the description. */
export function filterRules(rules: CategorizationRule[], filters: RuleFilters): CategorizationRule[] {
  const query = filters.query.trim().toLowerCase();
  return rules
    .filter((rule) => {
      if (filters.macro && rule.macro_category !== filters.macro) return false;
      if (filters.submacro && rule.submacro_category !== filters.submacro) return false;
      if (filters.status !== 'all' && isActive(rule) !== (filters.status === 'active')) return false;
      if (!query) return true;
      return `${rule.rule_id} ${rule.macro_category} ${rule.submacro_category} ${ruleDescription(rule)}`
        .toLowerCase()
        .includes(query);
    })
    .sort((a, b) => a.rule_id - b.rule_id);
}

const distinct = (values: string[]): string[] => [...new Set(values)].sort((a, b) => a.localeCompare(b));

export const macroOptions = (rules: CategorizationRule[]): string[] => distinct(rules.map((r) => r.macro_category));

/** Sub-macros of the selected macro, or of every rule when no macro is selected. */
export const submacroOptions = (rules: CategorizationRule[], macro: string): string[] =>
  distinct(rules.filter((r) => !macro || r.macro_category === macro).map((r) => r.submacro_category));
