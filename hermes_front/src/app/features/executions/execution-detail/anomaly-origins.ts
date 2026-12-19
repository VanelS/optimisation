import { ExecutionSummary } from '../../../core/models';
import { fusedRun } from './fused-run';

/**
 * Where the anomalies of the OD enrichment come from. A coherence check says "PCI missing"; for each controlled
 * column the back says why (`transform_metrics.anomaly_origins`): empty in the entries, absent from a reference
 * file, written differently, left empty in the reference, or set by a rule of the processing. Pure reading: the
 * sentences are in the translation files, by cause code.
 */
export interface OriginValue {
  /** The value looked up (an account, a section, an operator...). */
  value: string;
  rows: number;
  /** What the reference holds for it, when the cause is a value that is present but not the expected one. */
  found: string | null;
}

export interface AnomalyOrigin {
  /** Enriched column the anomaly is on. */
  column: string;
  code: string;
  /** Rule of the processing, for the `processing_rule` cause. */
  rule: string | null;
  /** Source to act on, as the launch drawer names it. */
  source: string;
  /** File dropped for that source in this run. */
  file: string | null;
  sourceColumn: string | null;
  keyColumn: string | null;
  rows: number;
  /** Distinct values concerned; `values` holds the most frequent ones. */
  valueCount: number;
  values: OriginValue[];
  /** Values not listed here: they are in the downloadable file. */
  more: number;
  /**
   * Who acts: the business on its files, the Hermès team when the gap is in the processing, or nobody on a file
   * when the cause is a finding to check (the data is there).
   */
  owner: 'business' | 'team' | 'check';
}

export interface OriginText {
  /** What to do, in which file: the one line shown for the cause. */
  line: string;
  /** Why: the lookup that found nothing, or the rule of the processing. */
  operation: string;
  /** What to know about the column when its value is not read as such in the entries; null otherwise. */
  note: string | null;
  params: Record<string, string>;
}

type Exec = Pick<ExecutionSummary, 'status' | 'transform_metrics' | 'sources'> | null | undefined;

const CAUSES = new Set([
  'key_empty',
  'key_format',
  'key_absent',
  'value_empty',
  'business_value',
  'unexplained',
  'validator_empty',
  'same_operator',
]);
const PROCESSING_RULES = new Set(['pci_566', 'pci_not_numeric', 'ift_outstanding']);
/** Gaps of the processing itself: nothing for the business to fix in its files. */
const TEAM_CAUSES = new Set(['key_format', 'unexplained']);
/** Findings: the data is present, there is something to check, not a file to complete. */
const CHECK_CAUSES = new Set(['business_value', 'validator_empty', 'same_operator']);
const NOTED_COLUMNS = new Set(['Section_T_NT', 'Department', 'BU3_BU5_ShortName']);
const KEYS = 'EXECUTIONS.ORIGINS';

const record = (value: unknown): Record<string, unknown> | null =>
  value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : null;
const text = (value: unknown): string | null => (typeof value === 'string' && value ? value : null);
const count = (value: unknown): number => (typeof value === 'number' && Number.isFinite(value) ? value : 0);
const fileName = (path: unknown): string | null => text(path)?.split(/[\\/]/).pop() || null;

/**
 * Origins by controlled column. A fused run carries those of its enrichment, and only shows them while it is at
 * that phase: once at the categorization, the rules on screen are no longer the coherence checks.
 */
function originsByColumn(exec: Exec): Record<string, unknown> | null {
  const metrics = record(exec?.transform_metrics);
  const fused = fusedRun(exec);
  if (fused && fused.phase !== 'enrichment') return null;
  const own = fused ? record(record(metrics?.['enrichment'])?.['transform_metrics']) : metrics;
  return record(record(own?.['anomaly_origins'])?.['columns']);
}

function origin(column: string, raw: Record<string, unknown>, sources: Record<string, unknown> | null): AnomalyOrigin | null {
  const code = text(raw['code']);
  const source = text(raw['source']);
  if (!code || !source) return null;
  const values = (Array.isArray(raw['values']) ? raw['values'] : []).flatMap((entry): OriginValue[] => {
    const value = text(record(entry)?.['value']);
    return value ? [{ value, rows: count(record(entry)?.['n_rows']), found: text(record(entry)?.['found']) }] : [];
  });
  const valueCount = Math.max(count(raw['n_values']), values.length);
  return {
    column,
    code,
    rule: text(raw['rule']),
    source,
    file: fileName(sources?.[source]),
    sourceColumn: text(raw['source_column']),
    keyColumn: text(raw['key_column']),
    rows: count(raw['n_rows']),
    valueCount,
    values,
    more: valueCount - values.length,
    owner: TEAM_CAUSES.has(code) ? 'team' : CHECK_CAUSES.has(code) ? 'check' : 'business',
  };
}

/** True when the run can say where at least one anomaly comes from. */
export function hasOrigins(exec: Exec): boolean {
  return Object.values(originsByColumn(exec) ?? {}).some((column) => {
    const origins = record(column)?.['origins'];
    return Array.isArray(origins) && origins.length > 0;
  });
}

/** Origins of the anomalies of a rule: those of the columns it tests (`RuleSummary.columns`), biggest first. */
export function ruleOrigins(exec: Exec, columns: string[] | null | undefined): AnomalyOrigin[] {
  const byColumn = originsByColumn(exec);
  if (!byColumn || !columns?.length) return [];
  const sources = record(exec?.sources);
  return [...new Set(columns)]
    .flatMap((column) => {
      const origins = record(byColumn[column])?.['origins'];
      return (Array.isArray(origins) ? origins : []).flatMap((raw) => origin(column, record(raw) ?? {}, sources) ?? []);
    })
    .sort((a, b) => b.rows - a.rows);
}

/** Translation keys of the two sentences of a cause (what to do in which file, and why), and their parameters. */
export function originText(origin: AnomalyOrigin): OriginText {
  const rule = origin.rule && PROCESSING_RULES.has(origin.rule) ? origin.rule : 'other';
  const cause =
    origin.code === 'processing_rule' ? `PROCESSING_RULE.${rule.toUpperCase()}` : (CAUSES.has(origin.code) ? origin.code : 'unexplained').toUpperCase();
  return {
    line: `${KEYS}.${cause}.LINE`,
    operation: `${KEYS}.${cause}.OPERATION`,
    note: NOTED_COLUMNS.has(origin.column) ? `${KEYS}.NOTE.${origin.column.toUpperCase()}` : null,
    params: {
      source: origin.source,
      // The file the business opens; the source's name when the run kept none.
      file: origin.file ?? origin.source,
      sourceColumn: origin.sourceColumn ?? '',
      keyColumn: origin.keyColumn ?? '',
      column: origin.column,
    },
  };
}
