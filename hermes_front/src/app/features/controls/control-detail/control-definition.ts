import { CategorizationRule } from '../../../core/categorization-expression';

/** Raw version JSON (GET /controls/{id}/versions/{v}), as far as these screens read it. */
export interface JudgeCondition {
  column: string;
  op: string;
  value?: unknown;
  other_column?: string | null;
}

export interface JudgeRule {
  name: string;
  status: string;
  enabled?: boolean;
  any_of?: JudgeCondition[] | null;
  all_of?: JudgeCondition[] | null;
  none_of?: JudgeCondition[] | null;
  /** What the rule does, in words: one string, or one per UI language (`Rule.description` of the back). */
  description?: RuleDescription | null;
}

export type RuleDescription = string | { fr?: string | null; en?: string | null };

export interface SourceDefinition {
  mode?: string;
  sheet?: string | null;
  required?: boolean;
  [key: string]: unknown;
}

export interface ControlDefinition {
  control_id: string;
  label: string;
  data_ingestion?: { sources?: Record<string, SourceDefinition> };
  data_transformation?: { engine?: string; params?: Record<string, unknown> };
  process_control?: { identity_columns?: string[]; default_status?: string; rules?: JudgeRule[] };
  [key: string]: unknown;
}

export type RuleMode = 'all_of' | 'any_of' | 'none_of';

export const SECTION_SETTING_ID = 'section_setting';

/** Controls whose champion carries categorization rules (panel in Configuration → Rules). */
export const isCategorizationControl = (id: string): boolean =>
  id === 'manual_entries_categorization' || id.includes('manual_entries') || id.startsWith('ME-');

export const judgeRules = (def: ControlDefinition | null): JudgeRule[] => def?.process_control?.rules ?? [];

export const ruleMode = (rule: JudgeRule): RuleMode =>
  rule.any_of ? 'any_of' : rule.all_of ? 'all_of' : 'none_of';

export const ruleConditions = (rule: JudgeRule): JudgeCondition[] => rule.any_of ?? rule.all_of ?? rule.none_of ?? [];

export const isRuleEnabled = (rule: JudgeRule): boolean => rule.enabled !== false;

export function categorizationRules(def: ControlDefinition | null): CategorizationRule[] {
  const rules = def?.data_transformation?.params?.['categorization_rules'];
  return Array.isArray(rules) ? (rules as CategorizationRule[]) : [];
}

const valueText = (v: unknown): string =>
  Array.isArray(v) ? `(${v.map(valueText).join(', ')})` : typeof v === 'string' ? `'${v}'` : String(v);

/** Rule DSL as text, used when a rule has no description: `[service] contains 'CMF' · [active] eq true`. */
export function describeConditions(rule: JudgeRule): string {
  return ruleConditions(rule)
    .map((c) => {
      if (c.other_column) return `[${c.column}] ${c.op} [${c.other_column}]`;
      return c.value === undefined || c.value === null ? `[${c.column}] ${c.op}` : `[${c.column}] ${c.op} ${valueText(c.value)}`;
    })
    .join(' · ');
}
