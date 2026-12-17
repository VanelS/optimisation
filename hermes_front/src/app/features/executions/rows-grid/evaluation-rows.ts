/** Readers of GET /categorization-evaluations/processed-rows, as the lines table uses them. */
import type { AnalysisState, ProcessedRow, ProcessedRowsPage } from '../categorization-evaluations/evaluation.model';
import type { BulkTarget } from '../categorization-evaluations/evaluation-bulk';

export type { ProcessedRow, ProcessedRowsPage };

/** What the analysis panel needs to open on a row of the lines table: its evaluation and its entry. */
export interface EvaluateRequest {
  uid: string;
  values: Record<string, unknown>;
}

export const pageRows = (p: ProcessedRowsPage | null | undefined): ProcessedRow[] => p?.rows ?? [];

export function rowValues(r: ProcessedRow): Record<string, unknown> {
  return r.values ?? {};
}

export function pageColumns(p: ProcessedRowsPage | null | undefined): string[] {
  if (p?.columns?.length) return p.columns;
  const first = pageRows(p)[0];
  return first ? Object.keys(rowValues(first)) : [];
}

/** A row can be evaluated only when it is linked to an evaluation (it then has a uid and a version). */
export function bulkTarget(r: ProcessedRow): BulkTarget | null {
  return r.linked && r.row_uid ? { row_uid: r.row_uid, version: r.version ?? 0, status: r.status } : null;
}

export const isAnalysisClosed = (raw: Partial<AnalysisState> | null | undefined): boolean => raw?.status === 'cloturee';
