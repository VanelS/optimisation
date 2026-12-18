/** Readers of GET /categorization-evaluations/processed-rows, as the lines table uses them. */
import type { AnalysisState, ProcessedRow, ProcessedRowsPage } from '../categorization-evaluations/evaluation.model';
import type { BulkTarget } from '../categorization-evaluations/evaluation-bulk';
import { ExplorerColumn, Overrides, isVisible } from '../rows-explorer/explorer.model';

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

/** The processed file's catalogue without the judgement column: only the judged mode shows and filters it. */
export function evaluationCatalog(columns: readonly ExplorerColumn[] | null | undefined): ExplorerColumn[] {
  return (columns ?? []).filter((c) => c.kind !== 'disposition');
}

/**
 * Columns of the categorization table, in the rows explorer's order and with its visibility choices. Without a
 * catalogue every column stays shown, in file order; columns the catalogue does not know stay shown, after it.
 */
export function shownColumns(names: readonly string[], catalog: readonly ExplorerColumn[], overrides: Overrides): string[] {
  if (!catalog.length) return [...names];
  const present = new Set(names);
  const known = new Set(catalog.map((c) => c.name));
  return [
    ...catalog.filter((c) => present.has(c.name) && isVisible(c, overrides)).map((c) => c.name),
    ...names.filter((n) => !known.has(n)),
  ];
}
