/** Mirrors ExecutionAudit, CampaignSummary, RuleActivity and AuditDataResponse (hermes_back/app/api/schemas.py). */

export type AuditStage = 'raw' | 'transformed' | 'processed';

export const PIPELINE_NODES = [
  'data_ingestion',
  'data_transformation',
  'process_control',
  'action',
] as const;
export type PipelineNode = (typeof PIPELINE_NODES)[number];

export interface SourceAuditDetail {
  sha256: string | null;
  available: boolean;
}

export interface ParquetStages {
  ingested: boolean;
  transformed: boolean;
  processed: boolean;
}

export interface FdiStats {
  total_rows: number;
  fdi_rows: number;
  not_fdi_rows: number;
  blank_rows: number;
  filtered: boolean;
}

// ---------- Campaign summary (schema_version 2) ----------
export interface CampaignCoverage {
  macro_pct: number;
  submacro_pct: number;
  pair_pct: number;
}

export interface CampaignCoverageValue {
  uncovered_amount_pct: number;
  others_amount_pct: number;
  amount_column: string;
}

/** PREEXISTING, Q1, RULES_1, RULES_2, ML (only when the ML step ran), AI, DISCARDED, NONE. */
export type CampaignOriginCounts = Partial<Record<string, number>>;

export interface CampaignOrigin {
  macro: CampaignOriginCounts;
  submacro: CampaignOriginCounts;
}

export interface CampaignFinal {
  coverage: CampaignCoverage;
  coverage_value?: CampaignCoverageValue | null;
  origin: CampaignOrigin;
}

export interface CampaignCountPct {
  n: number;
  pct: number;
}

export interface CampaignCumulative {
  macro: CampaignCountPct;
  submacro: CampaignCountPct;
  pair: CampaignCountPct;
  missing_macro: CampaignCountPct;
  missing_submacro: CampaignCountPct;
  missing_pair: CampaignCountPct;
}

export type CampaignStepId = 'preexisting' | 'q1' | 'rules_pass1' | 'rules_pass2' | 'ml' | 'ai';

export interface CampaignStep {
  id: CampaignStepId;
  started_at: string;
  ended_at: string;
  duration_s: number;
  rows_in: number;
  resolved: { macro: number; submacro: number; pair: number };
  unresolved: { count: number; reasons: Record<string, number> };
  cumulative: CampaignCumulative;
  details: Record<string, unknown>;
}

export interface CampaignCheck {
  id: string;
  ok: boolean;
  expected: number;
  actual: number;
}

export interface CampaignBlocker {
  count: number;
  judged_status: 'ko' | 'pending';
}

export interface CampaignBlockers {
  ai_technical_failure: CampaignBlocker;
  ai_rejected: CampaignBlocker;
  ai_pending: CampaignBlocker;
  missing: CampaignBlocker;
  rule_conflict: CampaignBlocker;
  categorized_as_other: CampaignBlocker;
}

export interface CampaignAiSubmacroCompletion {
  enabled: boolean;
  eligible: number;
  requested: number;
  accepted: number;
  skipped_no_catalogue: number;
  resolved_by_q1: number;
  resolved_by_rules: number;
}

export interface CampaignAi {
  enabled: boolean;
  model: string | null;
  threshold: number;
  requested: number;
  accepted: number;
  rejected_incomplete: number;
  rejected_below_threshold: number;
  technical_failure: number;
  not_solicited: number;
  initial_conflicts_resolved: number;
  confidence_mean: number | null;
  confidence_median: number | null;
  borderline_accepted: number;
  borderline_margin: number;
  batches: number;
  duration_s: number;
  submacro_completion: CampaignAiSubmacroCompletion | null;
}

export interface CampaignQ1 {
  history_available: boolean;
  mapping_size: number;
  ambiguous_keys_excluded: number;
}

export interface RuleActivityRule {
  rule_id: number;
  pass: number;
  macro_category: string;
  submacro_category: string;
  hits: number;
  exclusive_hits: number;
  multi_hits: number;
  overlap_partners: number;
  conflict_partners: number;
}

export interface RuleActivityOverlap {
  rule_a: number;
  rule_b: number;
  rows: number;
  compatible_rows: number;
  conflict_rows: number;
  conflict_dimensions: ('macro' | 'submacro')[];
}

export interface RuleActivitySummary {
  active_rules: number;
  rules_without_hit: number;
  rules_with_overlap: number;
  rules_in_conflict: number;
  overlapping_pairs: number;
  conflicting_pairs: number;
  compatible_only_pairs: number;
}

export interface RuleActivity {
  version: 1;
  rows_evaluated: number;
  rows_with_hit: number;
  rules: RuleActivityRule[];
  overlaps: RuleActivityOverlap[];
  overlaps_truncated: boolean;
  summary: RuleActivitySummary;
  checks: CampaignCheck[];
}

export interface PreexistingReview {
  status_counts: Record<string, number>;
  ai_requested: number;
  ai_requested_by_reason: Record<string, number>;
}

export interface CampaignSummary {
  schema_version: 2;
  volumetry: FdiStats;
  steps: CampaignStep[];
  final: CampaignFinal;
  blockers: CampaignBlockers;
  ai: CampaignAi;
  q1: CampaignQ1;
  checks: CampaignCheck[];
  rule_activity?: RuleActivity | null;
  preexisting_review?: PreexistingReview | null;
  ml?: Record<string, unknown> | null;
  /** Steps chosen when a fused run was resumed (`step -> checked`); absent without a choice. */
  step_selection?: Record<string, boolean> | null;
  /** Entries the filters of the categorization removed; absent without a choice. */
  filters?: { start: number; filters: { key: string; removed: number; remaining: number }[]; final: number } | null;
}

// ---------- Rules snapshot (process_control.rules) ----------
export interface AuditRuleCondition {
  column: string;
  op: string;
  value?: unknown;
  other_column?: string | null;
}

export interface AuditRule {
  name: string;
  status: string;
  enabled?: boolean;
  any_of?: AuditRuleCondition[] | null;
  all_of?: AuditRuleCondition[] | null;
  none_of?: AuditRuleCondition[] | null;
}

// ---------- Execution manifest (public view, schema_version 1) ----------
export interface ManifestInput {
  original_reference?: string;
  size_bytes?: number;
  sha256?: string;
  source_params?: { mode?: string | null; sheet?: string | null };
}

export interface ManifestDeviation {
  kind: string;
  source_name?: string;
  before?: unknown;
  after?: unknown;
  sha256?: string;
}

export interface ManifestDiagnostic {
  sheet?: string;
  row?: number;
  cell?: string;
  formula_type?: string;
  kind?: string;
  position?: number;
  message?: string;
}

export interface ExecutionManifest {
  schema_version?: number;
  compiler_version?: string;
  engine_version?: string;
  stage?: string;
  rules_source?: string | null;
  choice_origin?: string | null;
  control_id?: string;
  control_version?: string;
  control_digest?: string;
  effective_rules?: Record<string, unknown>[];
  effective_rules_digest?: string;
  parent_run_id?: string | null;
  control_date?: string | null;
  options?: Record<string, unknown>;
  inputs?: Record<string, ManifestInput>;
  diagnostics?: ManifestDiagnostic[];
  deviations?: ManifestDeviation[];
  [key: string]: unknown;
}

export interface AuditSummary {
  run_id: string;
  control_id: string;
  control_version: string;
  started_at?: string | null;
  ended_at?: string | null;
  status?: string | null;
  sources: Record<string, SourceAuditDetail>;
  transform_metrics?: Record<string, unknown> | null;
  fdi_stats?: FdiStats | null;
  campaign_summary?: CampaignSummary | null;
  node_durations?: Partial<Record<PipelineNode, number>> | null;
  rules_snapshot: AuditRule[];
  status_counts: Record<string, number>;
  parquet_stages: ParquetStages;
  n_rows?: number | null;
  duration_s?: number | null;
  execution_manifest?: ExecutionManifest | null;
  replay_available: boolean;
}

export interface DataPreviewResponse {
  stage: string;
  source_name?: string | null;
  columns: string[];
  total_rows: number;
  limit: number;
  offset: number;
  rows: Record<string, unknown>[];
}
