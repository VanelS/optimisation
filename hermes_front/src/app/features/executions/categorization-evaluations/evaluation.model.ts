/**
 * Categorization evaluation DTOs. The evaluations router is not in the back-end repository
 * (partial reconstitution): shapes are derived from app/core/categorization_evaluations.py,
 * categorization_workflow.py, categorization_bulk_jobs.py and app/domain/categorization_evaluations.py.
 */
import type { ExplorerFilter } from '../rows-explorer/explorer.model';

export type EvaluationStatus = 'new' | 'accepted' | 'rejected' | 'to_follow';
export type WorkflowState = 'a_traiter' | 'proposee_ccc' | 'validee';
export type ActingProfile = 'ccc' | 'datr';
/** Filterable origins of the application categorization (RULE covers both rule passes). */
export type EvaluationOrigin = 'AI' | 'RULE' | 'Q1' | 'ML' | 'PREEXISTING' | 'NONE';
export const FILTER_ORIGINS: EvaluationOrigin[] = ['AI', 'RULE', 'Q1', 'ML'];
export const EVALUATION_STATUSES: EvaluationStatus[] = ['new', 'to_follow', 'accepted', 'rejected'];
/** Chip modifier per status / workflow state (global .chip-* classes). */
export const STATUS_CHIP: Record<EvaluationStatus, string> = {
  new: '',
  to_follow: 'chip-warn',
  accepted: 'chip-ok',
  rejected: 'chip-ko',
};
export const WORKFLOW_CHIP: Record<WorkflowState, string> = {
  a_traiter: '',
  proposee_ccc: 'chip-info',
  validee: 'chip-violet',
};

/** Business state persisted per row (BASE_FIELDS + EXTENDED_FIELDS of the back end). */
export interface EvaluationState {
  status: EvaluationStatus;
  business_macro: string | null;
  business_submacro: string | null;
  reason: string | null;
  comment_code: string | null;
  datr_macro: string | null;
  datr_submacro: string | null;
  datr_reason: string | null;
  datr_comment_code: string | null;
  datr_author: string | null;
  datr_updated_at: string | null;
  /** DATR's own KURE ticket (migration 51); absent from a back that predates it. */
  datr_ticket_link?: string | null;
  /** The CC&C proposal's KURE ticket. */
  ticket_link: string | null;
  final_macro: string | null;
  final_submacro: string | null;
  final_comment: string | null;
  validated_by: string | null;
  validated_at: string | null;
}

/**
 * One evaluation as the back returns it (EvaluationRow of app/api/categorization_evaluation_models.py).
 * It carries provenance and categories, not the accounting entry: amount, account, comment… come from
 * the processed file (`/processed-rows`), which the lines table passes to the analysis panel.
 */
export interface EvaluationRow extends EvaluationState {
  run_id: string;
  row_uid: string;
  source_name?: string | null;
  source_sheet?: string | null;
  source_record_ordinal?: number | null;
  source_physical_line?: number | null;
  business_key_hash?: string | null;
  /** Origin of the application macro / sub-macro (AI, RULE, PROPAGATION_RULES, Q1, ML…). */
  macro_origin?: string | null;
  submacro_origin?: string | null;
  operator_id?: string | null;
  operator_name?: string | null;
  initial_macro: string | null;
  initial_submacro: string | null;
  effective_macro: string | null;
  effective_submacro: string | null;
  comment_label?: string | null;
  categories_modified: boolean;
  /** 0 while the row has never been saved. */
  version: number;
  author?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  ccc_author_email?: string | null;
  entry_key?: string | null;
  application_rationale?: string | null;
}

export interface EvaluationPage {
  run_id: string;
  total: number;
  limit: number;
  offset: number;
  rows: EvaluationRow[];
}

/** Run-wide counts; the rate is null while no row has been evaluated. */
export interface EvaluationSummary {
  run_id: string;
  total: number;
  counts: Record<EvaluationStatus, number>;
  evaluated_count: number;
  modified_evaluated_count: number;
  modified_rate: number | null;
}

/** GET /{row_uid}/workflow: where the row stands between CC&C and DATR. */
export interface WorkflowRow {
  run_id: string;
  row_uid: string;
  workflow_state: WorkflowState;
  decision: 'ccc' | 'app' | null;
  decided_by_name: string | null;
  decided_at: string | null;
  author_name: string | null;
}

/** GET /{row_uid}/revisions: saved versions and workflow events of one row, oldest first. */
export interface RevisionItem {
  /** `revision` for a saved version, otherwise the workflow event (proposition_ccc, decision_ccc, decision_app, decision_datr…). */
  kind: string;
  at: string;
  version?: number | null;
  actor: string;
  actor_name?: string | null;
  actor_profile?: string | null;
  business_macro?: string | null;
  business_submacro?: string | null;
  reason?: string | null;
  status?: string | null;
  detail?: Record<string, unknown> | null;
}

export interface EvaluationFilters {
  status: EvaluationStatus | null;
  categories_modified: boolean | null;
  origins: EvaluationOrigin[];
  operator_id: string | null;
  my_lines: boolean;
}

export const EMPTY_FILTERS: EvaluationFilters = {
  status: null,
  categories_modified: null,
  origins: [],
  operator_id: null,
  my_lines: false,
};

/** An operator of the filter list (`count` when the back gives it). */
export interface OperatorOption {
  id: string;
  label: string;
  count?: number;
}

/** GET /operators as the back returns it. */
export interface EvaluationOperators {
  operators: { operator_id: string; operator_name: string | null }[];
  /** Operator id of the signed-in user in this run, null when no reliable match exists. */
  my_operator_id: string | null;
}

export interface CommentOption {
  code: string;
  label: string;
}

export interface TaxonomyMacro {
  macro: string;
  submacros: string[];
  dynamic_submacro?: boolean;
}

/** GET /{row_uid}/application-proposal: what the application proposed, read from the processed file. */
export interface ApplicationProposal {
  entry_key: string | null;
  rationale: string | null;
  macro_category: string | null;
  submacro_category: string | null;
  macro_resolved_by: string | null;
  submacro_resolved_by: string | null;
  available: boolean;
}

export interface AnalysisState {
  run_id: string;
  status: 'ouverte' | 'cloturee';
  closed_by: string | null;
  closed_by_name: string | null;
  closed_at: string | null;
  reopened_by: string | null;
  reopened_by_name: string | null;
  reopened_at: string | null;
  reopen_reason: string | null;
}

/** CC&C proposal fields (status is forced to to_follow by the server). */
export interface CccChanges {
  business_macro?: string | null;
  business_submacro?: string | null;
  reason?: string | null;
  comment_code?: string | null;
  ticket_link?: string | null;
}

/** DATR fields: `macro`/`submacro` fill the DATR box, `accepted` also the final values. */
export interface DatrChanges {
  status?: EvaluationStatus;
  macro?: string | null;
  submacro?: string | null;
  reason?: string | null;
  comment_code?: string | null;
  ticket_link?: string | null;
}

/** PATCH body: flat fields, `as_profile` names the role the change is written as. */
export type EvaluationPatch = { expected_version: number; as_profile: ActingProfile } & CccChanges & DatrChanges;

export type WorkflowDecision = 'ccc' | 'app' | 'return';

/** Column filters of the lines table: text per column (data table) or the rows explorer filters. */
export type ColumnFilters = Readonly<Record<string, string>> | readonly ExplorerFilter[];

/** The filters as the back's bulk-by-filter bodies take them (origins as one comma list). */
export interface WireFilters {
  status: EvaluationStatus | null;
  categories_modified: boolean | null;
  origins: string | null;
  operator_id: string | null;
  /** Lines table column filters: the former `{column: text}` or the rows explorer list, combined with AND. */
  column_filters?: ColumnFilters | null;
}

/** CC&C fields of a bulk write: the pair is required, blank optional fields keep each row's value. */
export interface CccBulkFields {
  business_macro: string;
  business_submacro: string;
  reason?: string;
  comment_code?: string;
  ticket_link?: string;
}

export interface EvaluationBulkRequest extends CccBulkFields {
  targets: { row_uid: string; expected_version: number }[];
}

export interface EvaluationBulkResponse {
  run_id: string;
  rows: EvaluationRow[];
}

export interface WorkflowBulkDecisionRequest {
  targets: { row_uid: string }[];
  decision: WorkflowDecision;
  reason: string | null;
}

export interface WorkflowDecisionResult {
  run_id: string;
  row_uids: string[];
  decision: WorkflowDecision;
}

export interface EvaluationBulkByFilterRequest extends CccBulkFields {
  filters: WireFilters;
  expected_count: number;
}

export interface WorkflowDecisionByFilterRequest {
  filters: WireFilters;
  decision: WorkflowDecision;
  reason: string | null;
  expected_count: number;
}

export type JobStatus = 'queued' | 'running' | 'succeeded' | 'failed';

export interface BulkJob {
  job_id: string;
  run_id: string;
  action: 'ccc' | 'decision';
  status: JobStatus;
  total: number;
  processed: number;
  skipped: number;
  error_code: string | null;
  error_detail: Record<string, unknown> | null;
  author?: string;
  created_at: string;
  started_at: string | null;
  updated_at: string;
  ended_at: string | null;
}

export interface ExportJob {
  job_id: string;
  run_id: string;
  status: JobStatus;
  total: number;
  processed: number;
  error_code: string | null;
  author?: string;
  created_at: string;
  started_at: string | null;
  updated_at: string;
  ended_at: string | null;
}

export interface ImportChange {
  row_uid: string;
  field: string;
  before: string | null;
  after: string | null;
}

export interface ImportError {
  row: number;
  row_uid: string | null;
  field: string | null;
  message: string;
}

/** One entry of POST …/import/preview: its editable fields before and after the import. */
export interface ImportChangeWire {
  row_uid: string;
  before: Record<string, string | null>;
  after: Record<string, string | null>;
}

/**
 * POST …/import/preview, as the server answers it. A workbook with an invalid line is refused whole (422 and its
 * reason), so a preview never carries errors. `omitted`: exported entries missing from the workbook, left as they are.
 */
export interface EvaluationImportPreviewWire {
  run_id: string;
  preview_id: string;
  changed: number;
  unchanged: number;
  omitted: number;
  changes: ImportChangeWire[];
}

/** The import preview as the dialog shows it (built by `importPreviewView`). */
export interface EvaluationImportPreview {
  preview_id: string;
  filename: string;
  total_rows: number;
  changed_rows: number;
  unchanged_rows: number;
  errors: ImportError[];
  /** One line per changed field; `changed_rows` counts the entries. */
  changes: ImportChange[];
  expires_at?: string;
}

/** POST …/import/{preview_id}/commit: `applied` entries were updated. */
export interface EvaluationImportCommit {
  run_id: string;
  preview_id: string;
  applied: number;
}

/** One processed row: the entry's values, plus its evaluation when it is linked to one. */
export interface ProcessedRow {
  values: Record<string, string | number | boolean | null>;
  row_uid: string | null;
  version: number | null;
  status: EvaluationStatus | null;
  categories_modified: boolean | null;
  linked: boolean;
}

/** GET /processed-rows (the lines table): processed columns plus evaluation fields. */
export interface ProcessedRowsPage {
  run_id: string;
  columns: string[];
  total: number;
  limit: number;
  offset: number;
  rows: ProcessedRow[];
}
