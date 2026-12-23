import { ExecutionSummary, StepProgress } from '../../../core/models';
import { NodeState, TimelineItem } from '../../../shared/node-timeline/node-timeline';

/**
 * A fused run (`manual_entries_categorization` with an enrichment block) is one execution in two phases:
 * enrichment, then categorization. It stops at the `halted` status when the enrichment has coherence KO,
 * and can be resumed once. Pure reading of what the back writes in `transform_metrics.fusion` / `.enrichment`.
 */
export type FusedPhase = 'enrichment' | 'categorization';

export interface FusedRunView {
  /** Phase the run has reached. */
  phase: FusedPhase;
  /** Stopped at the enrichment, waiting for a decision. */
  halted: boolean;
  /** Rows of the enrichment by judged status (ok, ko, pending); empty until the enrichment has finished. */
  koByStatus: Record<string, number>;
  /** Rows judged by the enrichment, null until it has finished. */
  rows: number | null;
  /** Who chose to continue despite the coherence KO, when the run was resumed. */
  accepted: { byName: string | null; at: string | null; ko: number } | null;
}

export interface StepView extends StepProgress {
  /** 1 for a step right under its group, 2 for its own sub-steps. */
  depth: number;
  pct: number | null;
  /** Translation key of a planned step of a fused run; null: show the label the back gives. */
  labelKey: string | null;
}

export interface StepGroup {
  key: string;
  label: string;
  labelKey: string | null;
  status: string;
  children: StepView[];
  /** Seconds a finished phase took, from its first step to its last; null while it runs or when the steps carry no time. */
  durationS: number | null;
}

const NODES = ['data_ingestion', 'data_transformation', 'process_control', 'action'];
/** The ten steps a fused run plans: the two phases and, under each, the four pipeline nodes. */
const PLANNED = new Set(['enrichment', 'categorization'].flatMap((phase) => [phase, ...NODES.map((node) => `${phase}/${node}`)]));
const labelKey = (stepKey: string): string | null =>
  PLANNED.has(stepKey) ? `EXECUTIONS.FUSED.STEP.${stepKey.replace('/', '__').toUpperCase()}` : null;

export const record = (value: unknown): Record<string, unknown> | null =>
  value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : null;
export const text = (value: unknown): string | null => (typeof value === 'string' && value ? value : null);

/** The fused-run reading of an execution (detail or list row), or null when it is not a fused run. */
export function fusedRun(exec: Pick<ExecutionSummary, 'status' | 'transform_metrics'> | null | undefined): FusedRunView | null {
  const metrics = record(exec?.transform_metrics);
  const fusion = record(metrics?.['fusion']);
  if (!exec || !fusion) return null;
  const enrichment = record(metrics?.['enrichment']);
  const counts = record(enrichment?.['status_counts']) ?? {};
  const accepted = record(fusion['accepted']);
  return {
    phase: fusion['phase'] === 'categorization' ? 'categorization' : 'enrichment',
    halted: exec.status === 'halted',
    koByStatus: Object.fromEntries(Object.entries(counts).map(([status, count]) => [status, Number(count) || 0])),
    rows: typeof enrichment?.['n_rows'] === 'number' ? (enrichment['n_rows'] as number) : null,
    accepted: accepted
      ? { byName: text(accepted['by_name']) ?? text(accepted['by']), at: text(accepted['at']), ko: Number(accepted['ko']) || 0 }
      : null,
  };
}

/**
 * Names of the coherence checks that stop a fused run: the enabled rules of its enrichment at the `ko` status
 * (a rule at the `pending` status is reported but does not stop the run). Null when the back gives no rule list.
 */
export function blockingRules(exec: Pick<ExecutionSummary, 'transform_metrics'> | null | undefined): string[] | null {
  const rules = record(record(exec?.transform_metrics)?.['enrichment'])?.['rules'];
  if (!Array.isArray(rules)) return null;
  return rules
    .map(record)
    .filter((rule) => rule?.['status'] === 'ko' && rule['enabled'] !== false)
    .flatMap((rule) => text(rule?.['name']) ?? []);
}

/** Rules to list in the halt card, among those that have rows not OK: only the checks that stop the run. */
export function haltRules<T extends { rule_name: string }>(
  exec: Pick<ExecutionSummary, 'transform_metrics'> | null | undefined,
  rules: T[],
): T[] {
  const blocking = blockingRules(exec);
  return blocking ? rules.filter((rule) => blocking.includes(rule.rule_name)) : rules;
}

const view = (step: StepProgress, depth: number): StepView => ({
  ...step,
  depth,
  pct: step.total ? Math.min(100, Math.round((step.done / step.total) * 100)) : null,
  labelKey: labelKey(step.step_key),
});

/**
 * Seconds between the start of the first step right under a phase and the end of the last one, once all are over.
 * Read on the steps and not on the phase itself: a fused run waits at its gate between its two phases, and that
 * wait belongs to neither.
 */
function phaseDuration(children: StepView[]): number | null {
  const direct = children.filter((s) => s.depth === 1);
  const starts = direct.map((s) => Date.parse(s.started_at ?? ''));
  const ends = direct.map((s) => Date.parse(s.ended_at ?? ''));
  if (!direct.length || [...starts, ...ends].some(Number.isNaN)) return null;
  return Math.max(0, Math.round((Math.max(...ends) - Math.min(...starts)) / 1000));
}

/** Status of a group that has no step of its own: failed, else running, else done when every child is, else pending. */
function childrenStatus(children: StepProgress[]): string {
  if (children.some((s) => s.status === 'failed')) return 'failed';
  if (children.some((s) => s.status === 'running')) return 'running';
  return children.length && children.every((s) => s.status === 'done') ? 'done' : 'pending';
}

/**
 * Steps grouped by their root key (`enrichment/…`, `categorization/…`), in declaration order: one group per root,
 * its steps under it and their sub-steps right after them.
 */
export function groupSteps(steps: StepProgress[]): StepGroup[] {
  const sorted = [...steps].sort((a, b) => a.ordinal - b.ordinal);
  const rootOf = (key: string): string => key.split('/')[0];
  const groups: StepGroup[] = [];
  for (const key of [...new Set(sorted.map((s) => rootOf(s.step_key)))]) {
    const root = sorted.find((s) => s.step_key === key);
    const inside = sorted.filter((s) => s.step_key !== key && rootOf(s.step_key) === key);
    const children: StepView[] = [];
    for (const child of inside.filter((s) => s.step_key.split('/').length === 2)) {
      children.push(view(child, 1));
      for (const sub of inside.filter((s) => s.step_key.startsWith(`${child.step_key}/`))) children.push(view(sub, 2));
    }
    const status = root?.status ?? childrenStatus(inside);
    groups.push({ key, label: root?.label || key, labelKey: labelKey(key), status, children, durationS: phaseDuration(children) });
  }
  return groups;
}

/** The sub-step of the enrichment that reads the dropped files: shown as its own phase, before the enrichment. */
const LOADING_STEP = 'enrichment/data_ingestion';
export const LOADING_KEY = 'loading';

/**
 * Phases of a fused run as the user reads them: loading, enrichment, categorization. The back plans two phases and
 * reads the files as the first step of the enrichment; that step and its sub-steps are lifted into a phase of
 * their own, which takes its status. Any other run keeps the groups of `groupSteps`.
 */
export function phaseGroups(steps: StepProgress[]): StepGroup[] {
  return groupSteps(steps).flatMap((group) => {
    const loading = group.children.filter((s) => s.step_key === LOADING_STEP || s.step_key.startsWith(`${LOADING_STEP}/`));
    if (group.key !== 'enrichment' || !loading.length) return [group];
    const read = loading.find((s) => s.step_key === LOADING_STEP);
    const rest = group.children.filter((s) => !loading.includes(s));
    return [
      {
        key: LOADING_KEY,
        label: LOADING_KEY,
        labelKey: 'EXECUTIONS.FUSED.STEP.LOADING',
        status: read?.status ?? childrenStatus(loading),
        children: loading,
        durationS: phaseDuration(loading),
      },
      { ...group, children: rest, durationS: phaseDuration(rest) },
    ];
  });
}

const NODE_STATE: Record<string, NodeState> = { done: 'done', running: 'current', failed: 'failed' };

/** The steps right under a phase, as nodes of the pipeline timeline (sub-steps are left to the detailed list). */
export function timelineItems(group: StepGroup): TimelineItem[] {
  return group.children
    .filter((s) => s.depth === 1)
    .map((s) => ({ key: s.step_key, state: NODE_STATE[s.status] ?? 'pending', labelKey: s.labelKey, label: s.label || s.step_key }));
}
