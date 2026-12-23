import { ExecutionSummary } from '../../../core/models';
import { record, text } from './fused-run';

/**
 * The gate of a fused run: after its enrichment the run always stops, on its coherence KO or for the choice of the
 * categorization steps alone. Pure reading of what the back writes for that stop and for what follows it: the gate
 * (`fusion.gate`), the chosen steps (`fusion.steps`), the coherence checks and the filter report of the enrichment,
 * and the outcome of pass 2 in the campaign summary.
 */

/** The six categorization steps, in the order they are played and shown. The first one cannot be unchecked. */
export const CATEGORIZATION_STEPS = ['rules_pass1', 'rules_pass2', 'q1', 'ml', 'ai', 'preexisting'] as const;
export type CategorizationStep = (typeof CATEGORIZATION_STEPS)[number];
export type StepChoice = Record<CategorizationStep, boolean>;

/** The choice a halted run starts with: pass 1 alone. */
export function defaultChoice(): StepChoice {
  return { rules_pass1: true, rules_pass2: false, q1: false, ml: false, ai: false, preexisting: false };
}

const choice = (raw: unknown, fallback: boolean): StepChoice => {
  const values = record(raw) ?? {};
  return Object.fromEntries(
    CATEGORIZATION_STEPS.map((step) => [step, step === 'rules_pass1' || (typeof values[step] === 'boolean' ? values[step] : fallback)]),
  ) as StepChoice;
};

/** Why a fused run stopped after its enrichment, and the steps that may be chosen there. */
export interface FusedGate {
  /** `ko`: coherence KO to accept or to fix; `choice`: nothing blocks, the steps are to be chosen. */
  reason: 'ko' | 'choice';
  ko: number;
  /** Checks "to review" that block this run because a categorization rule reads their column. */
  escalated: string[];
  available: StepChoice;
}

/**
 * The gate of a halted fused run (`fusion.gate`). A run halted before the gate existed has none: it stopped on its
 * KO, and every step may be chosen.
 */
export function fusedGate(exec: Pick<ExecutionSummary, 'status' | 'transform_metrics'> | null | undefined): FusedGate | null {
  const fusion = record(record(exec?.transform_metrics)?.['fusion']);
  if (!exec || !fusion || exec.status !== 'halted') return null;
  const gate = record(fusion['gate']);
  const escalated = gate?.['escalated'];
  return {
    reason: gate?.['reason'] === 'choice' ? 'choice' : 'ko',
    ko: Number(gate?.['ko']) || 0,
    escalated: Array.isArray(escalated) ? escalated.filter((key): key is string => typeof key === 'string') : [],
    available: choice(gate?.['available'], true),
  };
}

/** The steps chosen when the run was resumed, by whom and when (`fusion.steps`); null before the choice. */
export function chosenSteps(
  exec: Pick<ExecutionSummary, 'transform_metrics'> | null | undefined,
): { steps: CategorizationStep[]; byName: string | null; at: string | null } | null {
  const chosen = record(record(record(exec?.transform_metrics)?.['fusion'])?.['steps']);
  if (!chosen || !record(chosen['selection'])) return null;
  const selection = choice(chosen['selection'], false);
  return {
    steps: CATEGORIZATION_STEPS.filter((step) => selection[step]),
    byName: text(chosen['by_name']) ?? text(chosen['by']),
    at: text(chosen['at']),
  };
}

export interface CoherenceCheck {
  key: string;
  /** Enriched columns the check reads: its causes are those of these columns. */
  columns: string[];
  /** `ko` stops the run until someone decides; `pending` is to review and blocks nothing. */
  status: 'ko' | 'pending';
  rows: number;
  /** A check to review that blocks this run: a categorization rule reads its column. */
  escalated: boolean;
}

/** Coherence checks of the enrichment that have entries, blocking ones first then by volume. */
export function coherenceChecks(exec: Pick<ExecutionSummary, 'transform_metrics'> | null | undefined): CoherenceCheck[] {
  const metrics = record(exec?.transform_metrics);
  const checks = record(record(metrics?.['enrichment'])?.['transform_metrics'])?.['coherence_checks'];
  const raised = record(record(metrics?.['fusion'])?.['gate'])?.['escalated'];
  const escalated = new Set(Array.isArray(raised) ? raised : []);
  return (Array.isArray(checks) ? checks : [])
    .map(record)
    .flatMap((check): CoherenceCheck[] => {
      const key = text(check?.['key']);
      const rows = Number(check?.['n_rows']) || 0;
      if (!key || rows <= 0) return [];
      const blocking = check?.['status'] === 'ko' || escalated.has(key);
      const read = check?.['columns'];
      const columns = Array.isArray(read) ? read.filter((column): column is string => typeof column === 'string') : [];
      return [{ key, columns, status: blocking ? 'ko' : 'pending', rows, escalated: check?.['status'] !== 'ko' && escalated.has(key) }];
    })
    .sort((a, b) => Number(b.status === 'ko') - Number(a.status === 'ko') || b.rows - a.rows);
}

/**
 * The rules of the control that judged entries KO, put under the declared checks that read one of their columns.
 * A check and such a rule say the same anomaly under two names (the check is declared by the enrichment, the rule
 * belongs to the version of the control that ran): read together, the anomaly is said once. `others` are the rules
 * no check accounts for; they stay listed on their own, so nothing a rule found is lost.
 */
export function rulesByCheck<R extends { rule_name: string; columns?: string[] }>(
  checks: Pick<CoherenceCheck, 'key' | 'columns'>[],
  rules: R[],
): { byCheck: Record<string, R[]>; others: R[] } {
  const reads = (check: Pick<CoherenceCheck, 'columns'>, rule: R) => (rule.columns ?? []).some((column) => check.columns.includes(column));
  const byCheck = Object.fromEntries(
    checks.map((check) => [check.key, rules.filter((rule) => reads(check, rule))] as const).filter(([, found]) => found.length > 0),
  );
  return { byCheck, others: rules.filter((rule) => !checks.some((check) => reads(check, rule))) };
}

export interface FilterReport {
  start: number;
  filters: { key: string; removed: number; remaining: number }[];
  final: number;
}

const report = (raw: unknown): FilterReport | null => {
  const found = record(raw);
  if (!found || !Array.isArray(found['filters']) || typeof found['start'] !== 'number') return null;
  let remaining = found['start'];
  const filters = found['filters'].map(record).flatMap((step) => {
    const key = text(step?.['key']);
    if (!key) return [];
    remaining -= Number(step?.['removed']) || 0;
    return [{ key, removed: Number(step?.['removed']) || 0, remaining }];
  });
  return { start: found['start'], filters, final: remaining };
};

/**
 * Entries removed filter by filter, from the dropped file to the categorized volume: the filters of the enrichment,
 * then those of the categorization once it has run. Null when the run counted none.
 */
export function filterReport(exec: Pick<ExecutionSummary, 'transform_metrics'> | null | undefined): FilterReport | null {
  const metrics = record(exec?.transform_metrics);
  const first = report(record(record(metrics?.['enrichment'])?.['transform_metrics'])?.['filter_report']);
  const second = report(record(metrics?.['campaign_summary'])?.['filters']);
  if (!first || !second) return first ?? second;
  // The categorization starts from what the enrichment kept. If the two volumes differ, the difference is shown as
  // a step of its own rather than hidden in the totals.
  const gap = first.final === second.start ? [] : [{ key: PHASE_GAP, removed: first.final - second.start }];
  return report({ start: first.start, filters: [...first.filters, ...gap, ...second.filters] });
}

/** Step added to a filter report when the categorization did not start from the volume the enrichment kept. */
export const PHASE_GAP = 'phase_gap';

/** What the pass-2 stage of a run with chosen steps says of its proposals: made, kept, replaced by a later step. */
export interface Pass2Outcome {
  proposed: number;
  kept: number;
  replaced: { step: string; rows: number }[];
}

/** Proposals of pass 2 and what became of them, from the details of its stage; null when the run counted none. */
export function pass2Outcome(details: unknown): Pass2Outcome | null {
  const found = record(details);
  if (!found || typeof found['proposed'] !== 'number') return null;
  const replaced = Object.entries(record(found['replaced']) ?? {})
    .map(([step, rows]) => ({ step, rows: Number(rows) || 0 }))
    .filter((entry) => entry.rows > 0);
  return { proposed: found['proposed'], kept: Number(found['kept']) || 0, replaced };
}

/** Proposals of pass 2 of a run, read in the stage of its campaign summary. */
export function runPass2(exec: Pick<ExecutionSummary, 'transform_metrics'> | null | undefined): Pass2Outcome | null {
  const stages = record(record(exec?.transform_metrics)?.['campaign_summary'])?.['steps'];
  const stage = (Array.isArray(stages) ? stages : []).map(record).find((found) => found?.['id'] === 'rules_pass2');
  return pass2Outcome(stage?.['details']);
}
