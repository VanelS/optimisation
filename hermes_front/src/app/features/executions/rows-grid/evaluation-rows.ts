/**
 * Shapes RowsGrid reads from /categorization-evaluations/* in evaluation mode.
 * The back-end router is not in this repository yet, so readers accept the documented
 * variants (rows|items, operators array or wrapped) instead of trusting one guess.
 */
import type { AnalysisState, WorkflowDecision } from '../categorization-evaluations/evaluation.model';

export interface ProcessedRow {
  row_uid: string;
  values?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface ProcessedRowsPage {
  total: number;
  limit?: number;
  offset?: number;
  columns?: string[];
  rows?: ProcessedRow[];
  items?: ProcessedRow[];
}

export interface OperatorOption {
  id: string;
  label?: string | null;
  name?: string | null;
  email?: string | null;
}

/** Bulk DATR decisions in button order (WorkflowDecision of the evaluations model). */
export const GRID_DECISIONS: readonly WorkflowDecision[] = ['return', 'app', 'ccc'];
/** Back-end cap of row_uids per /decisions/bulk call. */
export const MAX_DECISION_ROWS = 100;
export const EVALUATION_ORIGINS = ['AI', 'RULE', 'Q1', 'ML'] as const;

export const pageRows = (p: ProcessedRowsPage | null | undefined): ProcessedRow[] => p?.rows ?? p?.items ?? [];

/** Business values of a processed row (nested `values` or the flat record without its uid). */
export function rowValues(r: ProcessedRow): Record<string, unknown> {
  if (r.values && typeof r.values === 'object') return r.values;
  const { row_uid: _uid, ...rest } = r;
  return rest;
}

export function pageColumns(p: ProcessedRowsPage | null | undefined): string[] {
  if (p?.columns?.length) return p.columns;
  const first = pageRows(p)[0];
  return first ? Object.keys(rowValues(first)) : [];
}

export function operatorList(raw: unknown): OperatorOption[] {
  const list = Array.isArray(raw)
    ? raw
    : ((raw as { operators?: unknown[]; items?: unknown[] } | null)?.operators ??
      (raw as { items?: unknown[] } | null)?.items ??
      []);
  return (list as OperatorOption[]).filter((o) => o && typeof o.id === 'string');
}

export const isAnalysisClosed = (raw: unknown): boolean =>
  (raw as Partial<AnalysisState> | null)?.status === 'cloturee';
