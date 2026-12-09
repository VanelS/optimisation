/** Shapes of hermes_back `mapping_assistance.py` (diagnostics, AI assistance, corrected copy). */

/** Exactly one of `filename` (+ optional `version`) or `run_id`. */
export interface MappingContext {
  filename?: string;
  version?: string;
  run_id?: string;
}

export interface MappingDiagnostic {
  diagnostic_id: string;
  sheet: string;
  row: number;
  cell: string;
  formula_type: 'macro' | 'submacro' | string;
  dimension: 'macro' | 'submacro' | string;
  kind: string;
  position: number;
  message: string;
  original_formula: string;
}

export interface MappingDiagnosticsResponse {
  version: string;
  source_sha256: string;
  compiler_version: number;
  status: 'valid' | 'invalid';
  diagnostics: MappingDiagnostic[];
}

export type MappingAssistanceStatus =
  | 'suggestion_valid'
  | 'suggestion_invalid'
  | 'no_suggestion'
  | 'disabled'
  | 'busy'
  | 'budget_exhausted'
  | 'unavailable';

export interface MappingAssistanceResult {
  diagnostic_id: string;
  explanation: string;
  suggested_formula: string | null;
  warnings: string[];
  status: MappingAssistanceStatus | string;
}

export interface MappingAssistanceResponse {
  model: string;
  results: MappingAssistanceResult[];
}

export interface MappingCorrectionsRequest extends MappingContext {
  expected_sha256: string;
  compiler_version: number;
  confirmed: true;
  corrections: { diagnostic_id: string; formula: string }[];
}

/** The corrected copy, published in data/inputs/ (same shape as an uploaded input). */
export interface PublishedMapping {
  name: string;
  size: number;
  modified_at: string;
}

/** The back end explains at most five diagnostics per call. */
export const MAX_ASSISTANCE_BATCH = 5;

export interface MappingErrorSummary {
  total: number;
  macro: number;
  submacro: number;
  cells: string[];
}

export function summarizeMappingErrors(diagnostics: readonly MappingDiagnostic[]): MappingErrorSummary {
  return {
    total: diagnostics.length,
    macro: diagnostics.filter((d) => d.dimension === 'macro').length,
    submacro: diagnostics.filter((d) => d.dimension === 'submacro').length,
    cells: [...new Set(diagnostics.map((d) => d.cell))],
  };
}
