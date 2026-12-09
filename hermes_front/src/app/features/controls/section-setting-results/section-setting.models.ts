/** Section-setting results explorer, mirrored from hermes_back/app/api/schemas.py (SS* models). */

export interface SSColumnMeta {
  name: string;
  sortable: boolean;
  filterable: boolean;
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
}

export type SSStatus = 'OK' | 'KO' | 'PENDING' | string;

export interface SSRuleDiag {
  rule_id: string;
  label: string;
  status: SSStatus;
  detail: string;
  actual: string;
  expected: string;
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
