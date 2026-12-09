import { HttpErrorResponse } from '@angular/common/http';
import {
  AuditRule,
  AuditRuleCondition,
  ExecutionManifest,
  PIPELINE_NODES,
  PipelineNode,
  RuleActivityRule,
} from './models/audit.model';

export type NodeState = 'done' | 'failed' | 'running' | 'skipped' | 'waiting';

export interface TimelineNode {
  node: PipelineNode;
  state: NodeState;
  duration: number | null;
}

/** A node without a recorded duration is the failing/running one when it is the first gap. */
export function timelineNodes(
  status: string | null | undefined,
  durations: Partial<Record<PipelineNode, number>> | null | undefined,
): TimelineNode[] {
  const d = durations ?? {};
  const firstGap = PIPELINE_NODES.findIndex((n) => d[n] === undefined || d[n] === null);
  return PIPELINE_NODES.map((node, i) => {
    const duration = d[node] ?? null;
    let state: NodeState = 'waiting';
    if (duration !== null) state = 'done';
    else if (i === firstGap && status === 'failed') state = 'failed';
    else if (i === firstGap && (status === 'running' || status === 'queued')) state = 'running';
    else if (status === 'succeeded') state = 'skipped';
    return { node, state, duration };
  });
}

const PRIVATE_KEYS = new Set(['capture_root', 'run_params', 'archived_path']);

/** Defense in depth: the server already redacts, the UI never renders a filesystem path field. */
export function stripPrivateFields<T>(value: T): T {
  if (Array.isArray(value)) return value.map((v) => stripPrivateFields(v)) as T;
  if (value && typeof value === 'object') {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value)) {
      if (/path/i.test(k) || PRIVATE_KEYS.has(k)) continue;
      out[k] = stripPrivateFields(v);
    }
    return out as T;
  }
  return value;
}

/** Only schema_version 1 manifests are understood; anything else is not rendered. */
export function supportedManifest(m: ExecutionManifest | null | undefined): ExecutionManifest | null {
  return m && m.schema_version === 1 ? stripPrivateFields(m) : null;
}

/** Scalar options only: nested values (inline rules, semantics) are shown elsewhere or too large. */
export function scalarOptions(options: Record<string, unknown> | undefined): [string, unknown][] {
  return Object.entries(options ?? {}).filter(
    ([, v]) => v === null || ['string', 'number', 'boolean'].includes(typeof v),
  );
}

export const KNOWN_CHECKS = new Set([
  'total_rows',
  'origin_macro',
  'origin_submacro',
  'step_preexisting',
  'step_q1',
  'step_rules_pass1',
  'step_rules_pass2',
  'step_ml',
  'step_ai',
  'final_macro_pct',
  'final_submacro_pct',
  'final_pair_pct',
  'ko_status_counts',
  'hits_equal_exclusive_plus_multi',
  'rows_within_evaluated',
  'pair_rows_match_line_groups',
  'pair_rows_split_compatible_conflict',
]);

export function ruleMode(rule: AuditRule): {
  mode: 'any_of' | 'all_of' | 'none_of';
  conditions: AuditRuleCondition[];
} {
  if (rule.any_of) return { mode: 'any_of', conditions: rule.any_of };
  if (rule.all_of) return { mode: 'all_of', conditions: rule.all_of };
  return { mode: 'none_of', conditions: rule.none_of ?? [] };
}

/** `between` → "a … b", lists → "a, b", scalars as is. */
export function conditionValue(c: AuditRuleCondition): string {
  if (c.other_column) return c.other_column;
  const v = c.value;
  if (v === null || v === undefined) return '';
  if (Array.isArray(v)) return c.op.startsWith('between') ? v.join(' … ') : v.join(', ');
  return typeof v === 'object' ? JSON.stringify(v) : String(v);
}

export type RuleSortKey = keyof RuleActivityRule;

export function sortRules(
  rules: RuleActivityRule[],
  key: RuleSortKey,
  dir: 'asc' | 'desc',
): RuleActivityRule[] {
  const sign = dir === 'asc' ? 1 : -1;
  return [...rules].sort((a, b) => {
    const x = a[key];
    const y = b[key];
    const cmp = typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y));
    return cmp * sign || a.rule_id - b.rule_id;
  });
}

/** Percentage of a part, one decimal, 0 when the total is empty. */
export function pct(part: number, total: number): number {
  return total ? Math.round((1000 * part) / total) / 10 : 0;
}

function asHttpError(err: unknown): HttpErrorResponse | null {
  if (err instanceof HttpErrorResponse) return err;
  const cause = (err as { cause?: unknown } | null)?.cause;
  return cause instanceof HttpErrorResponse ? cause : null;
}

/** HTTP status of an error (also when wrapped by a resource), 0 when unknown. */
export function httpStatus(err: unknown): number {
  return asHttpError(err)?.status ?? 0;
}

/** Server `detail` when it is a readable string, else null (callers fall back to an i18n message). */
export function httpErrorDetail(err: unknown): string | null {
  const detail = (asHttpError(err)?.error as { detail?: unknown } | null)?.detail;
  if (typeof detail === 'string') return detail;
  const message = (detail as { message?: unknown } | null)?.message;
  return typeof message === 'string' ? message : null;
}

/** Server `detail` when it is a structured object (409 payloads carry a `code`), else null. */
export function httpErrorObject<T extends object = Record<string, unknown>>(err: unknown): T | null {
  const detail = (asHttpError(err)?.error as { detail?: unknown } | null)?.detail;
  return detail && typeof detail === 'object' ? (detail as T) : null;
}
