import { JudgedRow } from '../../../core/models';

/*
 * Lines table of a run: every column of the judged result, filtered, sorted and exported server-side
 * (`/executions/{run_id}/rows-explorer`). The back decides column order, groups and default visibility;
 * this file only holds the pure view logic around it (visibility, filters, query parameters).
 */

export type ColumnGroup =
  | 'control'
  | 'categorization'
  | 'entry'
  | 'context'
  | 'other'
  | 'pipeline'
  | 'departments'
  | 'source';
export type ColumnKind = 'text' | 'number' | 'date' | 'bool' | 'status' | 'disposition';

export const GROUP_ORDER: readonly ColumnGroup[] = [
  'control',
  'categorization',
  'entry',
  'context',
  'other',
  'pipeline',
  'departments',
  'source',
];

export interface ExplorerColumn {
  name: string;
  group: ColumnGroup;
  kind: ColumnKind;
  default_visible: boolean;
}

export interface ExplorerRow extends JudgedRow {
  values: Record<string, unknown>;
}

export interface ExplorerPage {
  run_id: string;
  control_id: string;
  control_version: string;
  identity_columns: string[];
  columns: ExplorerColumn[];
  selected: string[];
  total: number;
  total_all: number;
  limit: number;
  offset: number;
  rows: ExplorerRow[];
}

export interface ExplorerValue {
  value: string | number | boolean;
  count: number;
}

export interface ExplorerValues {
  column: string;
  values: ExplorerValue[];
  empty: number;
  truncated: boolean;
}

/** `null` in a value list stands for empty cells. */
export type FilterValue = string | boolean | null;
export type ExplorerFilter =
  | { column: string; op: 'in' | 'not_in'; values: FilterValue[] }
  | { column: string; op: 'contains'; value: string }
  | { column: string; op: 'between'; min: number | string | null; max: number | string | null }
  | { column: string; op: 'empty' | 'not_empty' };

export interface ExplorerSort {
  column: string;
  desc: boolean;
}

/** What selects the rows: shared by the page, the value lists, the export and the batch judgement. */
export interface ExplorerScope {
  status: string;
  filters: readonly ExplorerFilter[];
}

export type QueryParams = Record<string, string | number | boolean | null>;

export const PAGE_SIZES = [50, 100, 200] as const;
export const DEFAULT_PAGE_SIZE = 100;
/** One request of the batch count: the back answers the total, rows are not needed. */
export const COUNT_ONLY = { limit: 1, offset: 0, columns: '[]' } as const;

// ---------------------------------------------------------------- columns

export type Overrides = Readonly<Record<string, boolean>>;

export function isVisible(column: ExplorerColumn, overrides: Overrides): boolean {
  return overrides[column.name] ?? column.default_visible;
}

/**
 * Columns to request, in catalogue order. The first identity column is always requested: it anchors
 * the row (sticky first column, opens the judgement panel) even when its group is hidden.
 */
export function requestedColumns(columns: readonly ExplorerColumn[], overrides: Overrides, pinned: string | null): string[] {
  const names = columns.filter((c) => isVisible(c, overrides)).map((c) => c.name);
  return pinned && columns.some((c) => c.name === pinned) ? [pinned, ...names.filter((n) => n !== pinned)] : names;
}

/** Columns of a loaded page in display order: pinned first, then catalogue order. */
export function displayColumns(columns: readonly ExplorerColumn[], selected: readonly string[], pinned: string | null): ExplorerColumn[] {
  const wanted = new Set(selected);
  const ordered = columns.filter((c) => wanted.has(c.name));
  const first = ordered.find((c) => c.name === pinned);
  return first ? [first, ...ordered.filter((c) => c !== first)] : ordered;
}

export interface Band {
  /** A group, or 'key' for the pinned identity column. */
  group: ColumnGroup | 'key';
  span: number;
}

/** Header band above the column titles: one cell per run of consecutive columns of a group. */
export function bandsOf(columns: readonly ExplorerColumn[], pinned: string | null): Band[] {
  const bands: Band[] = [];
  columns.forEach((c, i) => {
    const group = i === 0 && c.name === pinned ? 'key' : c.group;
    const last = bands[bands.length - 1];
    if (last && last.group === group) last.span++;
    else bands.push({ group, span: 1 });
  });
  return bands;
}

export interface GroupView {
  group: ColumnGroup;
  columns: ExplorerColumn[];
  shown: number;
}

export function groupsOf(columns: readonly ExplorerColumn[], overrides: Overrides): GroupView[] {
  return GROUP_ORDER.map((group) => {
    const list = columns.filter((c) => c.group === group);
    return { group, columns: list, shown: list.filter((c) => isVisible(c, overrides)).length };
  }).filter((g) => g.columns.length > 0);
}

/** Shows or hides a whole group; overrides equal to the default are dropped so the default can evolve. */
export function setVisibility(overrides: Overrides, columns: readonly ExplorerColumn[], show: boolean): Overrides {
  const next: Record<string, boolean> = { ...overrides };
  for (const c of columns) {
    if (show === c.default_visible) delete next[c.name];
    else next[c.name] = show;
  }
  return next;
}

// ---------------------------------------------------------------- filters

export function filterOf(filters: readonly ExplorerFilter[], column: string): ExplorerFilter | null {
  return filters.find((f) => f.column === column) ?? null;
}

/** One filter per column: a new one replaces the previous; `null` removes it. */
export function withFilter(filters: readonly ExplorerFilter[], column: string, filter: ExplorerFilter | null): ExplorerFilter[] {
  const others = filters.filter((f) => f.column !== column);
  return filter ? [...others, filter] : others;
}

export function filterableKind(kind: ColumnKind): 'values' | 'range' {
  return kind === 'number' || kind === 'date' ? 'range' : 'values';
}

/** The status column is filtered by the status switch above the table, not by its own filter. */
export function isFilterable(column: ExplorerColumn): boolean {
  return column.kind !== 'status';
}

export function scopeParams(scope: ExplorerScope, exceptColumn: string | null = null): QueryParams {
  const filters = scope.filters.filter((f) => f.column !== exceptColumn);
  return {
    status: scope.status || null,
    filters: filters.length ? JSON.stringify(filters) : null,
  };
}

/** Same columns whatever the order: the display order is decided here, not by the request. */
export function sameColumns(a: readonly string[] | null, b: readonly string[] | null): boolean {
  if (!a || !b || a.length !== b.length) return false;
  const set = new Set(b);
  return a.every((x) => set.has(x));
}

// ---------------------------------------------------------------- chips

export type FilterSummary =
  | { kind: 'values'; values: FilterValue[]; more: number; negated: boolean }
  | { kind: 'contains'; value: string }
  | { kind: 'range'; min: number | string | null; max: number | string | null }
  | { kind: 'empty' }
  | { kind: 'not_empty' };

/** What a filter chip says, before translation; long value lists are cut after `shown` values. */
export function summarize(filter: ExplorerFilter, shown = 2): FilterSummary {
  switch (filter.op) {
    case 'in':
    case 'not_in':
      return {
        kind: 'values',
        values: filter.values.slice(0, shown),
        more: Math.max(0, filter.values.length - shown),
        negated: filter.op === 'not_in',
      };
    case 'contains':
      return { kind: 'contains', value: filter.value };
    case 'between':
      return { kind: 'range', min: filter.min, max: filter.max };
    default:
      return { kind: filter.op };
  }
}

// ---------------------------------------------------------------- labels

export type Translate = (key: string, params?: Record<string, unknown>) => string;

/** A translated label when the column is a known one, else the technical name made readable. */
export function columnLabel(name: string, t: Translate): string {
  const key = `EXECUTIONS.EXPLORER.COL.${name}`;
  const label = t(key);
  if (label && label !== key) return label;
  const readable = name.replace(/^_+/, '').replace(/[_-]+/g, ' ').trim();
  return readable.charAt(0).toUpperCase() + readable.slice(1);
}

/** A cell value as a filter list or a chip shows it. */
export function valueLabel(kind: ColumnKind, value: FilterValue | number, t: Translate): string {
  if (value === null || value === '') return t('EXECUTIONS.EXPLORER.EMPTY_VALUE');
  if (kind === 'status') return t(`STATUS.${String(value).toUpperCase()}`);
  if (kind === 'disposition')
    return value === 'none' ? t('EXECUTIONS.EXPLORER.NOT_JUDGED') : t(`DISPOSITION.J_${String(value).toUpperCase()}`);
  if (kind === 'bool' || typeof value === 'boolean') return t(value === true || value === 'true' ? 'COMMON.YES' : 'COMMON.NO');
  return String(value);
}

// ---------------------------------------------------------------- cells

/** A categorization confidence as a 0..1 ratio, whether the pipeline wrote 0.87 or 87. */
export function confidenceRatio(value: unknown): number | null {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) return null;
  const ratio = value > 1 ? value / 100 : value;
  return ratio > 1 ? null : ratio;
}

export const CONFIDENCE_COLUMNS = new Set(['categorization_confidence']);
/** Short codes read better in mono: rules, keys, accounts, event codes. */
export const MONO_COLUMNS = new Set([
  'control_rule',
  'rule_id',
  'Key',
  'Document_Nb',
  'PCI',
  'Accounting_Event_Code',
  'identity_key',
  '_source_row',
]);
/** Categories read as tags, not as text. */
export const TAG_COLUMNS = new Set(['macro_category', 'submacro_category', 'categorization_source']);

// ---------------------------------------------------------------- preferences

const PREFS_PREFIX = 'hermes.rows-explorer.v1.';

/** Column choices are remembered per control, in this browser only. */
export function readOverrides(controlId: string): Overrides {
  try {
    const raw = localStorage.getItem(PREFS_PREFIX + controlId);
    const parsed: unknown = raw ? JSON.parse(raw) : null;
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return {};
    return Object.fromEntries(Object.entries(parsed).filter(([, v]) => typeof v === 'boolean')) as Overrides;
  } catch {
    return {};
  }
}

export function writeOverrides(controlId: string, overrides: Overrides): void {
  try {
    if (Object.keys(overrides).length) localStorage.setItem(PREFS_PREFIX + controlId, JSON.stringify(overrides));
    else localStorage.removeItem(PREFS_PREFIX + controlId);
  } catch {
    // Storage refused (private mode, quota): the choice simply lasts for this visit.
  }
}
