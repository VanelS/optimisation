/**
 * Shared API models, mirrored from hermes_back/app/api/schemas.py and app/schemas/*.
 * Feature-specific shapes (evaluations, assistant, audit, ML, section setting, chat)
 * live in their feature folder; the matching Api methods are generic.
 */

export type Json = Record<string, unknown>;

// ---------- Identity ----------
export type Role = 'controller' | 'manager' | 'admin';
export type UserProfileKind = 'ccc' | 'datr';

export interface MeResponse {
  sub?: string;
  email?: string;
  name?: string;
  given_name?: string;
  family_name?: string;
  role?: Role;
  profiles?: UserProfileKind[];
  can_switch_view?: boolean;
  'MyCompany-PrflFedrIden'?: string | string[];
  [key: string]: unknown;
}

// ---------- Controls ----------
export type RiskLevel = 'bas' | 'moyen' | 'élevé' | 'critique';
export type PlanningStepStatus = 'pending' | 'in_progress' | 'done' | 'blocked';
export type PlanningTrigger =
  | 'data_collection'
  | 'execution'
  | 'anomaly_review'
  | 'remediation'
  | 'validation'
  | 'closure';

export interface PlanningStep {
  id: string;
  name: string;
  responsible?: string | null;
  responsible_id?: string | null;
  start_date?: string | null;
  end_date?: string | null;
  status: PlanningStepStatus;
  trigger?: PlanningTrigger | null;
}

export interface Planning {
  start_date?: string | null;
  end_date?: string | null;
  category?: string | null;
  steps: PlanningStep[];
}

export interface LastExecution {
  run_id?: string;
  status?: string;
  started_at?: string;
  ended_at?: string;
  [key: string]: unknown;
}

export interface ControlSummary {
  control_id: string;
  label: string;
  champion: string | null;
  versions: string[];
  source_names: string[];
  optional_source_names?: string[];
  last_execution: LastExecution | null;
  manager?: string | null;
  section_code?: string | null;
  kure_status?: 'Open' | 'In review' | 'Closed' | null;
  periodicity?: string | null;
  source_modes?: Record<string, string>;
  source_sheets?: Record<string, string | null>;
  risk_level?: RiskLevel | null;
  planning?: Planning | null;
  /** Extra fields returned by GET /controls/{id} (description, owner, created_at…). */
  [key: string]: unknown;
}

export interface ControlVersionResponse {
  control_id: string;
  version: string;
  is_champion: boolean;
}

export interface HistoryEvent {
  event_id: string;
  correlation_id: string;
  control_id: string;
  run_id?: string | null;
  parent_run_id?: string | null;
  control_version?: string | null;
  action_type: string;
  occurred_at: string;
  author: string;
  origin: 'user' | 'system';
  result: string;
  description: string;
  metadata: Json;
  provenance: string;
}

export interface HistoryResponse {
  events: HistoryEvent[];
  next_cursor?: string | null;
  coverage_start?: string | null;
  coverage_warning?: string | null;
}

export interface ValidateSourceResult {
  ok: boolean;
  errors: string[];
  warnings: string[];
  sheets_found: string[];
  sheets_required: string[];
  size_mb: number;
  n_rows?: number | null;
}

export interface DryRunResult {
  control_id: string;
  version: string;
  n_rows_sampled: number;
  columns: string[];
  missing_rule_columns: string[];
  missing_identity_columns: string[];
  ok: boolean;
}

export type RulesSource = 'mapping' | 'inline';

export interface ExecuteRequest {
  sources: Record<string, string>;
  version?: string;
  control_date?: string;
  rules_source?: RulesSource;
  period_key?: string;
  /** Separator or encoding chosen in the file preview; the run reads these sources with them. */
  source_options?: Record<string, SourceReadOptions>;
  /** OD enrichment only: categorization started once the OD succeeds, with its `synthese_od.csv`. */
  chain?: ChainRequest;
}

/** hermes_back `ChainRequest`: every categorization source but `synthese_od` and the mapping. */
export interface ChainRequest {
  control_id: 'manual_entries_categorization';
  version?: string;
  sources: Record<string, string>;
  source_options?: Record<string, SourceReadOptions>;
}

/** hermes_back `SourceReadOptions`. */
export interface SourceReadOptions {
  separator?: ',' | ';' | '\t' | '|';
  encoding?: 'utf-8' | 'utf-8-sig' | 'latin-1' | 'cp1252';
}

/** hermes_back `OccurrenceRead`. */
export interface Occurrence {
  id: number;
  control_id: string;
  period_key: string;
  period_start: string;
  period_end: string;
  due_at: string;
  owner_name?: string | null;
  status: string;
  control_version?: string | null;
  current_run_id?: string | null;
  ko_total?: number | null;
  ko_unjudged?: number | null;
  [key: string]: unknown;
}

export interface EvidenceFile {
  name: string;
  size: number;
  modified_at: string;
  content_type: string;
}

export interface EvidenceListResponse {
  files: EvidenceFile[];
  total_size: number;
}

// ---------- Executions ----------
export type ExecutionStatus = 'queued' | 'running' | 'succeeded' | 'failed' | string;

export interface ExecutionSummary {
  run_id: string;
  control_id: string;
  control_version: string;
  control_date?: string | null;
  launched_by?: string | null;
  launched_by_name?: string | null;
  parent_run_id?: string | null;
  status: ExecutionStatus;
  current_node?: string | null;
  sources: Json;
  sources_sha?: Json;
  status_counts: Record<string, number>;
  n_rows?: number | null;
  n_ok?: number | null;
  n_ko?: number | null;
  n_pending?: number | null;
  n_new_ko?: number | null;
  duration_s?: number | null;
  send_status?: string | null;
  report_format?: string | null;
  excel_available: boolean;
  started_at?: string | null;
  ended_at?: string | null;
  error?: string | null;
  transform_metrics?: Json | null;
  audit_available?: boolean | null;
}

export interface StepProgress {
  step_key: string;
  parent_key?: string | null;
  ordinal: number;
  label?: string | null;
  status: string;
  done: number;
  total?: number | null;
  unit?: string | null;
  started_at?: string | null;
  updated_at?: string | null;
  ended_at?: string | null;
  message?: string | null;
}

export interface ExecutionDetail extends ExecutionSummary {
  mlflow_trace_url?: string | null;
  is_terminal: boolean;
  sends: { send_id: string; status: string; sent_at?: string | null; recipient?: string | null }[];
  steps: StepProgress[];
  last_heartbeat_at?: string | null;
  is_stalled: boolean;
  eta_s?: number | null;
}

export interface ExecutionAccepted {
  run_id: string;
  control_id: string;
  control_version: string;
  status: string;
  warnings: RerunIssue[];
}

export interface ArtifactEntry {
  name: string;
  path: string;
  size?: number | null;
  is_dir: boolean;
}

export interface RuleSummary {
  rule_name: string;
  n_ok: number;
  n_ko: number;
  n_total: number;
  pct_ko: number;
  expected_value?: string | null;
  current_value?: string | null;
  /** Written description of the rule (one string, or one per UI language), from the version that ran. */
  description?: string | { fr?: string | null; en?: string | null } | null;
}

export interface SectionRuleResult {
  rule_name: string;
  status: string;
  n_ko: number;
  detail?: string | null;
}

export interface SectionSummary {
  identity: Json;
  identity_key: string;
  rules: SectionRuleResult[];
  n_ko_total: number;
  unit_manager?: string | null;
  section_manager?: string | null;
  service_actual?: string | null;
  service_expected?: string | null;
  area?: string | null;
}

export interface RowDisposition {
  judgment: string;
  author?: string | null;
  date?: string | null;
}

export interface JudgedRow {
  identity_key?: string | null;
  identity: Json;
  source: { name?: string | null; sheet?: string | null; row?: number | null };
  control_status?: string | null;
  control_rule?: string | null;
  control_detail?: string | null;
  disposition?: RowDisposition | null;
}

export interface RowsPage {
  run_id: string;
  control_id: string;
  control_version: string;
  identity_columns: string[];
  total: number;
  limit: number;
  offset: number;
  rows: JudgedRow[];
}

// ---------- Dispositions ----------
export type Judgment = 'accepted' | 'rejected' | 'to_follow';

/** Why a decision was taken: wrong data in the source, a rule that is out of date, or an exception the business allows. */
export type ReasonCategory = 'incorrect_data' | 'obsolete_rule' | 'authorised_exception';
export const REASON_CATEGORIES: readonly ReasonCategory[] = ['incorrect_data', 'obsolete_rule', 'authorised_exception'];

export interface DispositionRequest {
  rule_name: string;
  judgment: Judgment;
  reason: string;
  author: string;
  reason_category?: ReasonCategory | null;
}

export interface Disposition {
  disposition_id: string;
  control_id: string;
  identity_key: string;
  rule_name: string;
  judgment: Judgment | string;
  reason: string;
  author: string;
  created_at: string;
  revoked_at?: string | null;
  control_version_at_disposition: string;
  run_id_at_disposition: string;
  valid_from_period?: string | null;
  valid_until_period?: string | null;
  /** Null on decisions taken before the category existed. */
  reason_category?: ReasonCategory | string | null;
}

// ---------- Rerun ----------
export interface RerunIssue {
  code: string;
  message: string;
  source_name?: string | null;
  requires_acknowledgement: boolean;
}

export interface RerunSourceContext {
  source_name: string;
  required: boolean;
  mode: string;
  sheet?: string | null;
  required_sheets: string[];
  physical_source: string;
  historical_selected: boolean;
  filename?: string | null;
  state: 'available' | 'missing' | 'changed' | 'unverifiable';
  reason?: string | null;
}

export interface RerunContext {
  parent_run_id: string;
  control_id: string;
  control_version: string;
  control_date: string | null;
  context_token: string;
  sources: RerunSourceContext[];
  blockers: RerunIssue[];
  warnings: RerunIssue[];
  execution_manifest?: Json | null;
  rules_source?: RulesSource | null;
  replay_available: boolean;
}

export interface RerunRequest {
  idempotency_key: string;
  context_token: string;
  control_date: string | null;
  sources: Record<string, { action: 'reuse' | 'replace' | 'remove'; filename?: string | null }>;
  acknowledged_warnings: string[];
  rules_source?: RulesSource | null;
}

// ---------- Inputs ----------
/** hermes_back `InputFileUploaded` (POST /inputs, chunked complete, mapping-corrections). */
export interface InputFileUploaded {
  name: string;
  size: number;
  modified_at: string;
}

// ---------- User profiles ----------
export interface UserProfileRecord {
  id: number | string;
  email: string;
  profile: UserProfileKind;
  granted_by?: string | null;
  granted_at?: string | null;
}
