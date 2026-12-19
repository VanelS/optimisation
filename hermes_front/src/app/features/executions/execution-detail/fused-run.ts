import { ExecutionSummary, StepProgress } from '../../../core/models';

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
}

export interface StepGroup {
  key: string;
  label: string;
  status: string;
  children: StepView[];
}

const record = (value: unknown): Record<string, unknown> | null =>
  value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : null;
const text = (value: unknown): string | null => (typeof value === 'string' && value ? value : null);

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

const view = (step: StepProgress, depth: number): StepView => ({
  ...step,
  depth,
  pct: step.total ? Math.min(100, Math.round((step.done / step.total) * 100)) : null,
});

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
    groups.push({ key, label: root?.label || key, status: root?.status ?? childrenStatus(inside), children });
  }
  return groups;
}
