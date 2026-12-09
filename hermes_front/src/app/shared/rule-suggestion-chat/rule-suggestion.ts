import { Json } from '../../core/models';

/** POST /controls/{id}/suggest-rules (hermes_back SuggestRulesResponse + prompts/suggest_rules). */
export interface SuggestedCondition {
  column: string;
  op: string;
  value?: unknown;
  other_column?: string | null;
}

export interface SuggestedRule {
  name: string;
  status?: string;
  enabled?: boolean;
  rationale?: string;
  all_of?: SuggestedCondition[] | null;
  any_of?: SuggestedCondition[] | null;
  none_of?: SuggestedCondition[] | null;
}

export interface RuleSuggestionResponse {
  analysis: string;
  suggestions: SuggestedRule[];
  needs_data_files?: boolean;
  expected_sources?: { source_name: string }[];
  column_issues?: { rule_name: string; invalid_column: string; suggestions: string[] }[];
}

export type RuleMode = 'all_of' | 'any_of' | 'none_of';
const MODES: RuleMode[] = ['all_of', 'any_of', 'none_of'];

/** The engine's Rule accepts exactly one non-empty composition; anything else is not importable. */
export function ruleMode(rule: SuggestedRule): RuleMode | null {
  const used = MODES.filter((m) => (rule[m]?.length ?? 0) > 0);
  return used.length === 1 ? used[0] : null;
}

/** Engine rule JSON (main_pipeline_control Rule): extra keys such as `rationale` are refused. */
export function toControlRule(rule: SuggestedRule): Json | null {
  const mode = ruleMode(rule);
  if (!mode || !rule.name?.trim()) return null;
  return {
    name: rule.name.trim(),
    status: rule.status || 'ko',
    enabled: rule.enabled ?? true,
    [mode]: rule[mode]!.map((c) => {
      const out: Json = { column: c.column, op: c.op };
      if (c.value !== undefined && c.value !== null) out['value'] = c.value;
      if (c.other_column) out['other_column'] = c.other_column;
      return out;
    }),
  };
}

/** Copy of `definition` with the rules added to process_control.rules (same name → replaced). */
export function mergeRules(definition: Json, rules: Json[]): Json {
  const copy = structuredClone(definition);
  const pc = ((copy['process_control'] as Json | undefined) ??= {});
  const current = Array.isArray(pc['rules']) ? (pc['rules'] as Json[]) : [];
  const names = new Set(rules.map((r) => r['name']));
  pc['rules'] = [...current.filter((r) => !names.has(r['name'])), ...rules];
  return copy;
}

/** "amount gt 1000", "a col_eq b", "status in [OK, KO]" */
export function formatCondition(c: SuggestedCondition): string {
  const rhs =
    c.other_column ??
    (c.value === undefined || c.value === null ? '' : Array.isArray(c.value) ? `[${c.value.join(', ')}]` : String(c.value));
  return [c.column, c.op, rhs].filter(Boolean).join(' ');
}
