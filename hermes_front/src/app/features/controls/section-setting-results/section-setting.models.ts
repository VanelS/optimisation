/** Section-setting results explorer, mirrored from hermes_back/app/api/schemas.py (SS* models). */

export type SSColumnKind = 'result' | 'id' | 'check' | 'source' | 'computed';

export interface SSColumnMeta {
  name: string;
  sortable: boolean;
  filterable: boolean;
  /** Set on control-family views only. */
  kind?: SSColumnKind | null;
  /** Former technical name (parquet column) of a renamed column. */
  source?: string | null;
}

/** One control family: counts and KO reasons aggregated from the rows of `view_key`. */
export interface SSFamilyMeta {
  key: string;
  label: string;
  view_key: string;
  total: number;
  n_ok: number;
  n_ko: number;
  n_pending: number;
  reasons: { label: string; count: number }[];
  /** The family's rules with their KO count; absent on an older back end. */
  rule_counts?: { rule_id: string; label: string; n_ko: number }[];
}

export interface SSKpi {
  total_sections: number;
  total_anomalies_service: number;
  total_anomalies_unit_mgr: number;
  total_anomalies_sec_mgr: number;
  conformity_pct: number;
  n_ok: number;
  n_ko: number;
  n_pending: number;
}

export interface SSViewMeta {
  key: string;
  label: string;
  group: string;
  group_label: string;
  columns: SSColumnMeta[];
  pinned_column?: string | null;
  default_sort_column?: string | null;
  default_sort_direction: 'asc' | 'desc';
  row_count: number;
  unique_sections?: number | null;
  kpi?: SSKpi | null;
}

export interface SSGroupMeta {
  key: string;
  label: string;
  views: SSViewMeta[];
  total_rows: number;
  unique_sections?: number | null;
  kpi?: SSKpi | null;
}

/** GET /executions/{runId}/section-setting-results */
export interface SSResultsMeta {
  groups: SSGroupMeta[];
  kpi: SSKpi;
  default_view: string;
  families?: SSFamilyMeta[];
}

export type SSStatus = 'OK' | 'KO' | 'PENDING' | string;

export interface SSRuleDiag {
  rule_id: string;
  label: string;
  status: SSStatus;
  detail: string;
  actual: string;
  expected: string;
  /** Settings rule that decided the result (service rule only). */
  applied_rule?: string;
  is_default?: boolean;
  /** section_label | bu5 | bu3 | bu2 | entity | entity_prefix */
  default_level?: string;
}

export interface SSRowDiagnostic {
  section_code: string;
  section_status: SSStatus;
  rules: SSRuleDiag[];
  n_ko: number;
  n_pending: number;
  n_ok: number;
}

export type SSRow = Record<string, string | number | boolean | null>;

/** GET /executions/{runId}/section-setting-results/{viewKey} */
export interface SSDataPage {
  view_key: string;
  columns: string[];
  pinned_column?: string | null;
  total: number;
  limit: number;
  offset: number;
  rows: SSRow[];
  diagnostics: Record<string, SSRowDiagnostic>;
}
