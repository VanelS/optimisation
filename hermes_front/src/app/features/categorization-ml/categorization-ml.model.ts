/**
 * ML categorization admin: types and defensive parsers.
 *
 * The admin router (`categorization_ml.py`) is not in this repository, so the shapes below are
 * derived from FRONTEND.md §5.10/§9.2.11 and `hermes_back/app/domain/categorization_ml*.py`
 * (training report, drift report, campaign pin). Parsers accept a bare array or an
 * `{items: [...]}` page, ignore unknown fields and drop entries without an identifier.
 */

/** `categorization_ml_data.MAX_BYTES`. */
export const ML_MAX_BYTES = 16 * 1024 * 1024;
export const ML_POLL_MS = 3000;
/** Allow-listed feature columns (`categorization_ml_data.FEATURES`). */
export const ML_FEATURES = [
  'Ledger_Group',
  'Accounting_Entry_Comment',
  'PCI',
  'eMatch_Product',
  'Accounting_Application',
  'Accounting_Event_Code',
  'RDJ_Product_Code',
  'Management_Application',
  'Section',
  'BU3_BU5_ShortName',
  'Mnemo_External_Party_FM',
] as const;
export const ML_IMPORT_KINDS = ['full', 'campaigns', 'labels'] as const;
export type MlImportKind = (typeof ML_IMPORT_KINDS)[number];
export const ML_MODES = ['off', 'shadow', 'assist'] as const;
export type MlMode = (typeof ML_MODES)[number];
export const ML_SEED_MAX = 2_147_483_647;

export interface MlDataset {
  dataset_id: string;
  kind: string | null;
  label: string | null;
  rows: number | null;
  documents: number | null;
  snapshot_sha256: string | null;
  taxonomy_version: string | null;
  created_at: string | null;
  created_by: string | null;
}

export interface MlCampaign {
  campaign_id: string;
  label: string | null;
  period: string | null;
  rows: number | null;
  created_at: string | null;
}

export interface MlPreview {
  rows: number | null;
  documents: number | null;
  couples: number | null;
  excluded: number | null;
  duplicates: number | null;
  features: string[];
  /** Columns outside ML_FEATURES (computed client-side). */
  unknown_features: string[];
  warnings: string[];
  snapshot_sha256: string | null;
}

export interface MlJob {
  job_id: string;
  dataset_id: string | null;
  seed: number | null;
  status: string;
  /** 0..1, null when the server does not report it. */
  progress: number | null;
  model_id: string | null;
  error: string | null;
  created_at: string | null;
  started_at: string | null;
  ended_at: string | null;
}

export interface MlMetrics {
  rows: number | null;
  documents: number | null;
  couple_accuracy: number | null;
  couple_macro_f1: number | null;
  macro_f1: number | null;
  top_k_recall: number | null;
  abstention: number | null;
}

export interface MlClassMetric {
  couple: string;
  rows: number | null;
  documents: number | null;
  recall: number | null;
}

export interface MlModel {
  model_id: string;
  dataset_id: string | null;
  job_id: string | null;
  created_at: string | null;
  /** Training representation chosen by the trainer: `category` or `tfidf`. */
  representation: string | null;
  features: string[];
  metrics: MlMetrics;
  classes: MlClassMetric[];
  limits: string[];
  model_sha256: string | null;
  report_sha256: string | null;
}

export interface MlDeployment {
  mode: string;
  model_id: string | null;
  version: number | null;
  status: string | null;
  updated_at: string | null;
  updated_by: string | null;
}

export interface MlDeploymentEvent {
  version: number | null;
  action: string;
  mode: string | null;
  model_id: string | null;
  actor: string | null;
  at: string | null;
}

export interface MlDriftFeature {
  feature: string;
  status: string;
  psi: number | null;
  unknown_rate: number | null;
  categories: number | null;
}

export interface MlDrift {
  rows: number | null;
  reference_rows: number | null;
  abstention: number | null;
  reference_abstention: number | null;
  features: MlDriftFeature[];
  limits: string[];
  report_sha256: string | null;
}

// ---- Primitive readers ----

type Obj = Record<string, unknown>;

function obj(v: unknown): Obj | null {
  return v !== null && typeof v === 'object' && !Array.isArray(v) ? (v as Obj) : null;
}
function str(v: unknown): string | null {
  if (typeof v === 'string') return v || null;
  return typeof v === 'number' && Number.isFinite(v) ? String(v) : null;
}
function num(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
}
function strs(v: unknown): string[] {
  return Array.isArray(v) ? v.map(str).filter((s): s is string => s !== null) : [];
}
/** A count given either as a number or as the array it counts. */
function count(v: unknown): number | null {
  return Array.isArray(v) ? v.length : num(v);
}
/** First non-null value among aliases (the back end is not available to pin names down). */
function pick(o: Obj, ...keys: string[]): unknown {
  for (const k of keys) if (o[k] !== undefined && o[k] !== null) return o[k];
  return null;
}

/** Macro/sub-macro couple: `["A","B"]`, its canonical JSON text, or a plain label → `A / B`. */
function couple(v: unknown): string | null {
  if (Array.isArray(v)) return strs(v).join(' / ') || null;
  const s = str(v);
  if (s?.startsWith('[')) {
    try {
      return couple(JSON.parse(s));
    } catch {
      return s;
    }
  }
  return s;
}

/** Accepts `[...]`, `{items: [...]}` (or `entries`/`data`/`history`); drops unparseable entries. */
export function parseList<T>(raw: unknown, item: (o: unknown) => T | null): T[] {
  const page = obj(raw);
  const rows = Array.isArray(raw)
    ? raw
    : page && pick(page, 'items', 'entries', 'data', 'history');
  if (!Array.isArray(rows)) return [];
  return rows.flatMap((r) => {
    const v = item(r);
    return v ? [v] : [];
  });
}

// ---- Entities ----

export function parseDataset(raw: unknown): MlDataset | null {
  const o = obj(raw) ?? {};
  const id = str(pick(o, 'dataset_id', 'id'));
  if (!id) return null;
  return {
    dataset_id: id,
    kind: str(o['kind']),
    label: str(pick(o, 'label', 'name')),
    rows: count(pick(o, 'rows', 'row_count')),
    documents: count(o['documents']),
    snapshot_sha256: str(pick(o, 'snapshot_sha256', 'sha256')),
    taxonomy_version: str(pick(o, 'taxonomy_version', 'taxonomy_revision')),
    created_at: str(o['created_at']),
    created_by: str(pick(o, 'created_by', 'imported_by')),
  };
}

export function parseCampaign(raw: unknown): MlCampaign | null {
  const o = obj(raw) ?? {};
  const id = str(pick(o, 'campaign_id', 'run_id', 'id'));
  if (!id) return null;
  return {
    campaign_id: id,
    label: str(pick(o, 'label', 'name', 'control_id')),
    period: str(o['period']),
    rows: count(pick(o, 'rows', 'row_count')),
    created_at: str(o['created_at']),
  };
}

export function parsePreview(raw: unknown): MlPreview {
  const o = obj(raw) ?? {};
  const features = strs(pick(o, 'features', 'columns'));
  const known = new Set<string>(ML_FEATURES);
  return {
    rows: count(pick(o, 'rows', 'records', 'row_count')),
    documents: count(o['documents']),
    couples: count(pick(o, 'couples', 'classes')),
    excluded: count(pick(o, 'excluded', 'exclusions')),
    duplicates: count(pick(o, 'duplicates', 'technical_duplicates')),
    features,
    unknown_features: features.filter((f) => !known.has(f)),
    warnings: strs(pick(o, 'warnings', 'limits')),
    snapshot_sha256: str(o['snapshot_sha256']),
  };
}

export function parseJob(raw: unknown): MlJob | null {
  const o = obj(raw) ?? {};
  const id = str(pick(o, 'job_id', 'id'));
  if (!id) return null;
  let progress = num(o['progress']);
  if (progress !== null) progress = Math.min(1, Math.max(0, progress > 1 ? progress / 100 : progress));
  return {
    job_id: id,
    dataset_id: str(o['dataset_id']),
    seed: num(o['seed']),
    status: (str(o['status']) ?? 'queued').toLowerCase(),
    progress,
    model_id: str(o['model_id']),
    error: str(pick(o, 'error', 'error_detail', 'detail')),
    created_at: str(o['created_at']),
    started_at: str(o['started_at']),
    ended_at: str(pick(o, 'ended_at', 'finished_at')),
  };
}

export function isActiveJob(job: MlJob): boolean {
  return job.status === 'queued' || job.status === 'running';
}

function parseMetrics(o: Obj): MlMetrics {
  return {
    rows: count(o['rows']),
    documents: count(o['documents']),
    couple_accuracy: num(o['couple_accuracy']),
    couple_macro_f1: num(o['couple_macro_f1']),
    macro_f1: num(o['macro_f1']),
    top_k_recall: num(o['top_k_recall']),
    abstention: num(o['abstention']),
  };
}

export function parseModel(raw: unknown): MlModel | null {
  const o = obj(raw) ?? {};
  const id = str(pick(o, 'model_id', 'id'));
  if (!id) return null;
  const report = obj(o['report']) ?? {};
  const manifest = obj(o['manifest']) ?? {};
  // List rows carry `metrics`; a detail may only carry the training report (`report.test`).
  const metrics = obj(o['metrics']) ?? obj(report['test']) ?? {};
  const classes = Array.isArray(metrics['classes']) ? metrics['classes'] : [];
  return {
    model_id: id,
    dataset_id: str(o['dataset_id']),
    job_id: str(o['job_id']),
    created_at: str(o['created_at']),
    representation: str(pick(o, 'representation', 'mode') ?? manifest['mode']),
    features: strs(pick(o, 'features') ?? manifest['features']),
    metrics: parseMetrics(metrics),
    classes: classes.flatMap((v) => {
      const c = obj(v);
      const name = c && couple(c['couple']);
      return c && name
        ? [{ couple: name, rows: num(c['rows']), documents: num(c['documents']), recall: num(c['recall']) }]
        : [];
    }),
    limits: strs(pick(o, 'limits') ?? report['limits']),
    model_sha256: str(pick(o, 'model_sha256', 'sha256')),
    report_sha256: str(pick(o, 'report_sha256') ?? manifest['report_sha256']),
  };
}

export function parseDeployment(raw: unknown): MlDeployment {
  const o = obj(raw) ?? {};
  return {
    mode: (str(o['mode']) ?? 'off').toLowerCase(),
    model_id: str(o['model_id']),
    version: num(pick(o, 'version', 'deployment_version')),
    status: str(o['status']),
    updated_at: str(pick(o, 'updated_at', 'deployed_at')),
    updated_by: str(pick(o, 'updated_by', 'deployed_by', 'actor')),
  };
}

export function parseDeploymentEvent(raw: unknown): MlDeploymentEvent | null {
  const o = obj(raw) ?? {};
  const action = str(o['action']);
  if (!action) return null;
  return {
    version: num(pick(o, 'version', 'deployment_version')),
    action: action.toLowerCase(),
    mode: str(o['mode']),
    model_id: str(o['model_id']),
    actor: str(pick(o, 'actor', 'updated_by', 'deployed_by')),
    at: str(pick(o, 'at', 'created_at', 'updated_at')),
  };
}

/** `categorical_drift` report: `features` is a map keyed by feature name. */
export function parseDrift(raw: unknown): MlDrift {
  const o = obj(raw) ?? {};
  const features = Object.entries(obj(o['features']) ?? {})
    .map(([feature, v]) => {
      const f = obj(v) ?? {};
      const counts = obj(f['counts']);
      return {
        feature,
        status: str(f['status']) ?? 'unknown',
        psi: num(f['psi']),
        unknown_rate: num(f['unknown_rate']),
        categories: num(f['categories']) ?? (counts ? Object.keys(counts).length : null),
      };
    })
    // Largest shift first; unmeasured features last.
    .sort((a, b) => (b.psi ?? -1) - (a.psi ?? -1) || a.feature.localeCompare(b.feature));
  return {
    rows: num(o['rows']),
    reference_rows: num(o['reference_rows']),
    abstention: num(o['abstention']),
    reference_abstention: num(o['reference_abstention']),
    features,
    limits: strs(o['limits']),
    report_sha256: str(o['report_sha256']),
  };
}

// ---- Import file checks ----

/** i18n key of the first problem with a chosen import file, or null when acceptable. */
export function validateMlFile(file: { name: string; size: number }): string | null {
  if (!/\.json$/i.test(file.name)) return 'ML.IMPORT.ERROR_TYPE';
  if (file.size === 0) return 'ML.IMPORT.ERROR_EMPTY';
  if (file.size > ML_MAX_BYTES) return 'ML.IMPORT.ERROR_SIZE';
  return null;
}

/** The file must be a JSON object or array (records); anything else is rejected before upload. */
export function parseMlJson(text: string): Obj | unknown[] | null {
  try {
    const v: unknown = JSON.parse(text.replace(/^﻿/, ''));
    return Array.isArray(v) || obj(v) ? (v as Obj | unknown[]) : null;
  } catch {
    return null;
  }
}
