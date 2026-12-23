import { ExecutionSummary, RuleSummary } from '../../../core/models';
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
  /** Checks this cause explains, when the causes are listed by file rather than under their check. */
  checks?: string[];
  /** Listed by file: the cause only explains checks to review, so it blocks nothing. */
  review?: boolean;
}

/** The causes listed under one check, for the grouping by file. */
export interface CheckCauses {
  /** Name of the check, as the run names it. */
  name: string;
  origins: AnomalyOrigin[];
  /** A check to review: its causes block nothing. */
  review?: boolean;
}

/** The causes to deal with in one file: what the business opens once to fix them all. */
export interface FileOrigins {
  source: string;
  /** File dropped for the source in this run; null when the run kept none. */
  file: string | null;
  /** Biggest first. */
  origins: AnomalyOrigin[];
}

export interface OriginText {
  /** What to do: the one line shown for the cause, the file beside it. */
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
/** Who acts, as the back says it for each cause (`actor`); runs older than that field fall back on the sets above. */
const ACTOR_OWNERS: Record<string, AnomalyOrigin['owner']> = { business: 'business', pipeline: 'team', review: 'check' };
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
    owner: ACTOR_OWNERS[text(raw['actor']) ?? ''] ?? (TEAM_CAUSES.has(code) ? 'team' : CHECK_CAUSES.has(code) ? 'check' : 'business'),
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

/** A declared coherence check, as far as its causes go (`CoherenceCheck`). */
interface ReviewedCheck {
  key: string;
  columns: string[];
  status: 'ko' | 'pending';
  escalated: boolean;
}

/**
 * Causes to list under the checks to review, by check key: the checks that block have theirs under the rule that
 * judged them KO. A check takes the causes of its columns; when a blocking check reads the same columns, the one to
 * review keeps the findings only (the data is there, to check): a gap in a file explains the blocking one.
 */
export function reviewOrigins(exec: Exec, checks: ReviewedCheck[]): Record<string, AnomalyOrigin[]> {
  const columnsOf = (check: ReviewedCheck) => [...check.columns].sort().join('|');
  const toReview = (check: ReviewedCheck) => check.status === 'pending' || check.escalated;
  const blocked = new Set(checks.filter((check) => !toReview(check)).map(columnsOf));
  const found = checks.filter(toReview).map((check) => {
    const origins = ruleOrigins(exec, check.columns);
    return [check.key, blocked.has(columnsOf(check)) ? origins.filter((origin) => origin.owner === 'check') : origins] as const;
  });
  return Object.fromEntries(found.filter(([, origins]) => origins.length > 0));
}

/**
 * Causes to list under the checks that block, by check key: those of the columns each one reads. The mirror of
 * `reviewOrigins`: when a check to review reads the same columns, the findings (the data is there, to check) are
 * left to it, and a check to review that blocks this run keeps its causes there, so each cause is listed once.
 */
export function blockingOrigins(exec: Exec, checks: ReviewedCheck[]): Record<string, AnomalyOrigin[]> {
  const columnsOf = (check: ReviewedCheck) => [...check.columns].sort().join('|');
  const blocks = (check: ReviewedCheck) => check.status === 'ko' && !check.escalated;
  const reviewed = new Set(checks.filter((check) => !blocks(check)).map(columnsOf));
  const found = checks.filter(blocks).map((check) => {
    const origins = ruleOrigins(exec, check.columns);
    return [check.key, reviewed.has(columnsOf(check)) ? origins.filter((origin) => origin.owner !== 'check') : origins] as const;
  });
  return Object.fromEntries(found.filter(([, origins]) => origins.length > 0));
}

/**
 * The checks no cause explains. Listed by file they would show nowhere, their entries counted but tied to no file:
 * the page names them on their own, with what to do, so a check never disappears with the view.
 */
export function withoutCause<C extends { key: string }>(checks: C[], origins: Record<string, AnomalyOrigin[] | undefined>): C[] {
  return checks.filter((check) => !origins[check.key]?.length);
}

/** How the causes are listed: under their check (as the coherence checks read), or under the file to open. */
export type OriginsView = 'check' | 'file';

/** The view a user chose, from what the browser kept: by file, the view of the one who corrects, unless they chose by check. */
export function originsView(stored: unknown): OriginsView {
  return stored === 'check' ? 'check' : 'file';
}

/**
 * The causes of the KO checks grouped by the file to act on: each cause once, with the checks whose KO it explains,
 * the files with the most entries first. The same causes as under the checks, arranged for the one who corrects.
 */
export function originsByFile(exec: Exec, rules: Pick<RuleSummary, 'rule_name' | 'columns'>[]): FileOrigins[] {
  return causesByFile(rules.map((rule) => ({ name: rule.rule_name, origins: ruleOrigins(exec, rule.columns) })));
}

/**
 * Causes grouped by the file to act on, whatever checks list them: the KO checks and the checks to review. Each
 * cause once, with the checks it explains; it is marked `review` only when no KO check explains it, so a cause that
 * blocks is never shown as one that does not.
 */
export function causesByFile(checks: CheckCauses[]): FileOrigins[] {
  const causes = new Map<string, AnomalyOrigin & { checks: string[] }>();
  for (const check of checks) {
    for (const found of check.origins) {
      const key = [found.column, found.code, found.rule, found.source].join('|');
      const known = causes.get(key);
      if (!known) {
        causes.set(key, { ...found, checks: [check.name], ...(check.review ? { review: true } : {}) });
        continue;
      }
      if (!known.checks.includes(check.name)) known.checks.push(check.name);
      if (!check.review) delete known.review;
    }
  }
  const files = new Map<string, FileOrigins>();
  for (const cause of causes.values()) {
    const group = files.get(cause.source) ?? { source: cause.source, file: cause.file, origins: [] };
    group.origins.push(cause);
    files.set(cause.source, group);
  }
  const rows = (group: FileOrigins) => group.origins.reduce((sum, cause) => sum + cause.rows, 0);
  return [...files.values()]
    .map((group) => ({ ...group, origins: group.origins.sort((a, b) => b.rows - a.rows) }))
    .sort((a, b) => rows(b) - rows(a) || a.source.localeCompare(b.source));
}

/**
 * The causes listed by file, split in two for the halted run: those that block, to fix before the categorization,
 * and those that only explain checks to review. A file that has both is on both sides; each side keeps the files
 * with the most entries first.
 */
export function splitCauses(files: FileOrigins[]): { blocking: FileOrigins[]; review: FileOrigins[] } {
  const rows = (group: FileOrigins) => group.origins.reduce((sum, cause) => sum + cause.rows, 0);
  const side = (review: boolean) =>
    files
      .map((group) => ({ ...group, origins: group.origins.filter((cause) => Boolean(cause.review) === review) }))
      .filter((group) => group.origins.length > 0)
      .sort((a, b) => rows(b) - rows(a) || a.source.localeCompare(b.source));
  return { blocking: side(false), review: side(true) };
}

/** Translation keys of the two sentences of a cause (what to do, and why), and their parameters. */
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
      sourceColumn: origin.sourceColumn ?? '',
      keyColumn: origin.keyColumn ?? '',
      column: origin.column,
    },
  };
}
