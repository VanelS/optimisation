/**
 * Draft of the categorization rules: every change of the rules page (add, edit, enable, disable, delete) is kept
 * here until the user saves it as ONE version. Pure functions, plus the copy kept on this computer.
 */
import { CategorizationCondition, CategorizationRule, ExpressionNode, isExpressionCondition } from './categorization-expression';

export interface DraftSummary {
  added: number[];
  changed: number[];
  removed: number[];
  enabled: number[];
  disabled: number[];
}

export interface StoredDraft {
  /** Champion version the draft began on. */
  base: string;
  rules: CategorizationRule[];
}

export type RuleChange = 'added' | 'changed' | null;

const isOn = (rule: CategorizationRule): boolean => rule.enabled !== false;

function stable(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(stable);
  if (typeof value !== 'object' || value === null) return value;
  const source = value as Record<string, unknown>;
  return Object.fromEntries(
    Object.keys(source)
      .sort()
      .map((key) => [key, stable(source[key])]),
  );
}

/** What a rule decides, whatever its status and the order of its fields. */
function content(rule: CategorizationRule): string {
  const { enabled: _enabled, ...rest } = rule;
  return JSON.stringify(stable(rest));
}

export function draftSummary(base: readonly CategorizationRule[], draft: readonly CategorizationRule[]): DraftSummary {
  const stored = new Map(base.map((rule) => [rule.rule_id, rule]));
  const kept = new Set(draft.map((rule) => rule.rule_id));
  const summary: DraftSummary = { added: [], changed: [], removed: [], enabled: [], disabled: [] };
  for (const rule of draft) {
    const before = stored.get(rule.rule_id);
    if (!before) {
      summary.added.push(rule.rule_id);
      continue;
    }
    if (before !== rule && content(before) !== content(rule)) summary.changed.push(rule.rule_id);
    if (isOn(before) !== isOn(rule)) (isOn(rule) ? summary.enabled : summary.disabled).push(rule.rule_id);
  }
  summary.removed = base.filter((rule) => !kept.has(rule.rule_id)).map((rule) => rule.rule_id);
  return summary;
}

/** How many rules the draft touches: a rule edited and disabled counts once. */
export function changeCount(summary: DraftSummary): number {
  return new Set([...summary.added, ...summary.changed, ...summary.removed, ...summary.enabled, ...summary.disabled]).size;
}

/** Mark of a row of the draft: new, or different from the champion (content or status). */
export function ruleChanges(summary: DraftSummary): Map<number, RuleChange> {
  const marks = new Map<number, RuleChange>();
  for (const id of [...summary.changed, ...summary.enabled, ...summary.disabled]) marks.set(id, 'changed');
  for (const id of summary.added) marks.set(id, 'added');
  return marks;
}

/** The rule takes the place of the one with its number, or is added; rules stay in the order of their numbers. */
export function withRule(rules: readonly CategorizationRule[], rule: CategorizationRule): CategorizationRule[] {
  const others = rules.filter((r) => r.rule_id !== rule.rule_id);
  return [...others, rule].sort((a, b) => a.rule_id - b.rule_id);
}

export function withStatus(rules: readonly CategorizationRule[], ids: readonly number[], enabled: boolean): CategorizationRule[] {
  const wanted = new Set(ids);
  return rules.map((rule) => (wanted.has(rule.rule_id) && isOn(rule) !== enabled ? { ...rule, enabled } : rule));
}

export function withoutRules(rules: readonly CategorizationRule[], ids: readonly number[]): CategorizationRule[] {
  const gone = new Set(ids);
  return rules.filter((rule) => !gone.has(rule.rule_id));
}

/** Rules of the champion the draft removed, put back where their numbers place them. */
export function withRemovedBack(base: readonly CategorizationRule[], draft: readonly CategorizationRule[]): CategorizationRule[] {
  const kept = new Set(draft.map((rule) => rule.rule_id));
  return [...draft, ...base.filter((rule) => !kept.has(rule.rule_id))].sort((a, b) => a.rule_id - b.rule_id);
}

/**
 * A draft read back from this computer holds copies: a rule equal to the champion's is replaced by the champion's
 * own object, so an untouched rule is sent back to the server exactly as it was read.
 */
export function rebased(base: readonly CategorizationRule[], draft: readonly CategorizationRule[]): CategorizationRule[] {
  const stored = new Map(base.map((rule) => [rule.rule_id, rule]));
  return draft.map((rule) => {
    const before = stored.get(rule.rule_id);
    return before && content(before) === content(rule) && isOn(before) === isOn(rule) ? before : rule;
  });
}

// ---- columns and values offered by the builder ----

function expressionColumns(node: ExpressionNode, into: Set<string>): void {
  if (node.type === 'column') into.add(node.value);
  else if (node.type === 'unary') expressionColumns(node.operand, into);
  else if (node.type === 'binary') [node.left, node.right].forEach((child) => expressionColumns(child, into));
  else if (node.type === 'membership') [node.value, ...node.items].forEach((child) => expressionColumns(child, into));
  else if (node.type === 'call') node.args.forEach((child) => expressionColumns(child, into));
}

/** Columns the rules already use, then the other columns of the data, each once. */
export function offeredColumns(rules: readonly CategorizationRule[], dataColumns: readonly string[]): string[] {
  const used = new Set<string>();
  const read = (conditions?: CategorizationCondition[]) =>
    (conditions ?? []).forEach((c) => (isExpressionCondition(c) ? expressionColumns(c.expression, used) : c.column && used.add(c.column)));
  for (const rule of rules) [rule.conditions, rule.macro_conditions, rule.submacro_conditions].forEach(read);
  const sorted = (names: Iterable<string>) => [...names].sort((a, b) => a.localeCompare(b));
  return [...sorted(used), ...sorted(new Set(dataColumns.filter((name) => !used.has(name))))];
}

/** Values seen in a sample of the data, by column, the most frequent first. */
export function sampleValues(rows: readonly Record<string, string>[]): Record<string, string[]> {
  const counts = new Map<string, Map<string, number>>();
  for (const row of rows) {
    for (const [column, raw] of Object.entries(row)) {
      const value = String(raw ?? '').trim();
      if (!value) continue;
      const seen = counts.get(column) ?? new Map<string, number>();
      seen.set(value, (seen.get(value) ?? 0) + 1);
      counts.set(column, seen);
    }
  }
  return Object.fromEntries(
    [...counts].map(([column, seen]) => [column, [...seen].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([value]) => value)]),
  );
}

// ---- the copy kept on this computer ----

const KEY = 'hermes.rules-draft.';

export function readStoredDraft(controlId: string): StoredDraft | null {
  try {
    const raw = localStorage.getItem(KEY + controlId);
    const value = raw ? (JSON.parse(raw) as Partial<StoredDraft>) : null;
    return value && typeof value.base === 'string' && Array.isArray(value.rules) ? { base: value.base, rules: value.rules } : null;
  } catch {
    return null;
  }
}

/** null forgets the draft. Storage that refuses (private mode, quota) only costs the copy, never the draft itself. */
export function storeDraft(controlId: string, draft: StoredDraft | null): void {
  try {
    if (draft) localStorage.setItem(KEY + controlId, JSON.stringify(draft));
    else localStorage.removeItem(KEY + controlId);
  } catch {
    /* the draft stays in memory */
  }
}
