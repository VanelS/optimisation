import { JudgeCondition, JudgeRule, RuleDescription, ruleConditions, ruleMode } from './control-definition';

/** Translation function, as `TranslateService.instant` (key + interpolation params). */
export type Translate = (key: string, params?: Record<string, unknown>) => string;

const K = 'CONTROLS.RULE_TEXT.';

/** The written description in the UI language: a plain string, or the entry for `lang`, else the other one. */
export function writtenDescription(description: RuleDescription | null | undefined, lang: string): string | null {
  if (!description) return null;
  if (typeof description === 'string') return description.trim() || null;
  const own = lang === 'en' ? description.en : description.fr;
  const other = lang === 'en' ? description.fr : description.en;
  return own?.trim() || other?.trim() || null;
}

/** A cross-column comparison, written `col_*` in the DSL or `eq`/`ne`/`lt`/`gt` with `other_column`. */
const CROSS: Record<string, string> = { col_eq: 'COL_EQ', col_lt: 'COL_LT', col_gt: 'COL_GT', eq: 'COL_EQ', ne: 'COL_NE', lt: 'COL_LT', gt: 'COL_GT' };

const OPS: Record<string, string> = {
  eq: 'EQ',
  ne: 'NE',
  lt: 'LT',
  le: 'LE',
  gt: 'GT',
  ge: 'GE',
  in: 'IN',
  not_in: 'NOT_IN',
  is_null: 'IS_NULL',
  not_null: 'NOT_NULL',
  contains: 'CONTAINS',
  starts_with: 'STARTS_WITH',
  matches: 'MATCHES',
  between: 'BETWEEN',
  between_exclusive: 'BETWEEN_EXCLUSIVE',
};

function literal(value: unknown, t: Translate): string {
  if (typeof value === 'string') return t(K + 'QUOTE', { value });
  if (typeof value === 'boolean') return t(K + (value ? 'TRUE' : 'FALSE'));
  if (value === null || value === undefined) return t(K + 'EMPTY');
  return String(value);
}

/** One condition in words: `Section_T_NT est différent de « T »`. */
export function describeCondition(c: JudgeCondition, t: Translate): string {
  const column = c.column;
  if (c.other_column && CROSS[c.op]) return t(K + 'OP.' + CROSS[c.op], { column, other: c.other_column });
  const key = OPS[c.op];
  if (!key) return t(K + 'OP.UNKNOWN', { column, op: c.op, value: literal(c.value, t) });
  if (key === 'IS_NULL' || key === 'NOT_NULL') return t(K + 'OP.' + key, { column });
  if (key === 'BETWEEN' || key === 'BETWEEN_EXCLUSIVE') {
    const [low, high] = Array.isArray(c.value) ? c.value : [c.value, undefined];
    return t(K + 'OP.' + key, { column, low: literal(low, t), high: literal(high, t) });
  }
  if (key === 'IN' || key === 'NOT_IN') {
    const list = (Array.isArray(c.value) ? c.value : [c.value]).map((v) => literal(v, t)).join(t(K + 'LIST_SEP'));
    return t(K + 'OP.' + key, { column, value: list });
  }
  return t(K + 'OP.' + key, { column, value: literal(c.value, t) });
}

/**
 * The rule in words, built from its conditions:
 * « Signale une anomalie quand Section_T_NT est différent de « T ». »
 * The opening depends on the status the rule gives (ko, pending, ok), the joint on the mode (all_of, any_of, none_of).
 */
export function describeRule(rule: JudgeRule, t: Translate): string {
  const parts = ruleConditions(rule).map((c) => describeCondition(c, t));
  if (!parts.length) return '';
  const mode = ruleMode(rule);
  const conditions =
    mode === 'none_of'
      ? t(K + 'NONE_OF', { list: parts.join(t(K + 'NONE_SEP')) })
      : parts.join(t(K + (mode === 'any_of' ? 'JOIN_ANY' : 'JOIN_ALL')));
  const lead = rule.status === 'pending' ? 'LEAD_PENDING' : rule.status === 'ok' ? 'LEAD_OK' : 'LEAD_KO';
  return t(K + lead, { conditions });
}

/** The conditions that trigger the rule, in words and without the lead: « Section_T_NT est différent de « T » ». */
export function ruleCondition(rule: JudgeRule | null, t: Translate): string | null {
  if (!rule) return null;
  const parts = ruleConditions(rule).map((c) => describeCondition(c, t));
  if (!parts.length) return null;
  const mode = ruleMode(rule);
  return mode === 'none_of'
    ? t(K + 'NONE_OF', { list: parts.join(t(K + 'NONE_SEP')) })
    : parts.join(t(K + (mode === 'any_of' ? 'JOIN_ANY' : 'JOIN_ALL')));
}

/** What the results table shows: the written description, else the sentence built from the conditions. */
export function ruleText(rule: JudgeRule | null, summaryDescription: RuleDescription | null | undefined, lang: string, t: Translate): string | null {
  return writtenDescription(rule?.description, lang) ?? writtenDescription(summaryDescription, lang) ?? (rule ? describeRule(rule, t) || null : null);
}
