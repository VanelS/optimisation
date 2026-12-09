/**
 * Categorization evaluation DTOs. The evaluations router is not in the back-end repository
 * (partial reconstitution): shapes are derived from app/core/categorization_evaluations.py,
 * categorization_workflow.py, categorization_bulk_jobs.py and app/domain/categorization_evaluations.py.
 */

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
  ticket_link: string | null;
  final_macro: string | null;
  final_submacro: string | null;
  final_comment: string | null;
  validated_by: string | null;
  validated_at: string | null;
}

export interface EvaluationRow extends EvaluationState {
  run_id: string;
  row_uid: string;
  // Manual entry context
  document_nb: string | null;
  posting_date: string | null;
  account: string | null;
  account_label: string | null;
  section: string | null;
  entity: string | null;
  amount: number | null;
  currency: string | null;
  label: string | null;
  operator_id: string | null;
  // Application output (what the run computed)
  initial_macro: string | null;
  initial_submacro: string | null;
  origin: EvaluationOrigin | null;
  /** 0 while the row has never been saved. */
  version: number;
  author: string | null;
  updated_at: string | null;
  effective_macro: string | null;
  effective_submacro: string | null;
  categories_modified: boolean;
  // Workflow (beside the versioned evaluation)
  workflow_state: WorkflowState;
  decision: 'ccc' | 'app' | null;
  proposed_by: string | null;
  proposed_by_name: string | null;
  decided_by_name: string | null;
  decided_at: string | null;
}

export interface EvaluationPage {
  run_id: string;
  total: number;
  limit: number;
  offset: number;
  items: EvaluationRow[];
}

export interface EvaluationSummary {
  run_id: string;
  total: number;
  evaluated: number;
  categories_modified: number;
  by_status: Record<EvaluationStatus, number>;
  by_workflow: Record<WorkflowState, number>;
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

export interface OperatorOption {
  id: string;
  label: string;
  count: number;
}

export interface EvaluationOperators {
  items: OperatorOption[];
  /** Operator id of the signed-in user in this run, null when they booked no entry. */
  current_operator_id: string | null;
}

export interface CommentOption {
  code: string;
  label: string;
}

export interface TaxonomyMacro {
  macro: string;
  submacros: string[];
}

export interface ApplicationProposal {
  row_uid: string;
  macro: string | null;
  submacro: string | null;
  origin: EvaluationOrigin | null;
  source: string | null;
  confidence: 'high' | 'medium' | 'low' | null;
  rule_id: number | null;
  rationale: string | null;
  confidence_detail: string | null;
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

export type EvaluationPatch =
  | ({ profile: 'ccc'; expected_version: number } & CccChanges)
  | ({ profile: 'datr'; expected_version: number } & DatrChanges);

export type WorkflowDecision = 'ccc' | 'app' | 'return';

export interface EvaluationBulkRequest {
  profile: 'ccc';
  targets: { row_uid: string; expected_version: number }[];
  changes: CccChanges;
}

export interface EvaluationBulkResponse {
  updated: number;
  items: EvaluationRow[];
}

export interface WorkflowBulkDecisionRequest {
  row_uids: string[];
  decision: WorkflowDecision;
  reason: string | null;
}

export interface WorkflowDecisionResult {
  decided: string[];
}

export interface EvaluationBulkByFilterRequest {
  filters: EvaluationFilters;
  changes: CccChanges;
  expected_total: number;
}

export interface WorkflowDecisionByFilterRequest {
  filters: EvaluationFilters;
  decision: WorkflowDecision;
  reason: string | null;
  expected_total: number;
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
  author: string;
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
  author: string;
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

export interface EvaluationImportPreview {
  preview_id: string;
  filename: string;
  total_rows: number;
  changed_rows: number;
  unchanged_rows: number;
  errors: ImportError[];
  /** First changes only; `changed_rows` is the full count. */
  changes: ImportChange[];
  expires_at: string;
}

export interface EvaluationImportCommit {
  import_id: string;
  updated: number;
}

/** GET /processed-rows (consumed by the rows grid): processed columns plus evaluation fields. */
export interface ProcessedRowsPage {
  run_id: string;
  columns: string[];
  total: number;
  limit: number;
  offset: number;
  rows: (Record<string, unknown> & { row_uid: string })[];
}
