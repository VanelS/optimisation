/** Settings tables stored with a control version, mirrored from hermes_back/app/api/schemas.py (ReferenceTables*). */

export type ReferenceRow = Record<string, string>;
export type ReferenceTableSet = Record<string, ReferenceRow[]>;

/** GET /controls/{id}/reference-tables */
export interface ReferenceTables {
  control_id: string;
  version: string | null;
  tables: ReferenceTableSet;
  /** Sheet → its columns, in display order. */
  sheets: Record<string, string[]>;
  /** False while the settings still come from an uploaded workbook. */
  stored: boolean;
}

export interface ReferenceChange {
  sheet: string;
  change: 'added' | 'changed' | 'removed';
  key: string;
  before: ReferenceRow | null;
  after: ReferenceRow | null;
  columns?: string[];
}

/** POST /controls/{id}/reference-tables/preview: nothing is saved. */
export interface ReferenceTablesPreview {
  base_version: string | null;
  tables: ReferenceTableSet;
  diff: ReferenceChange[];
  errors: string[];
}

export const ACTIVE_COLUMN = 'Active';

/** A row operation, as POST /controls/{id}/reference-tables/preview takes them (`operations`). */
export interface ReferenceOperation {
  sheet: string;
  op: 'add' | 'update' | 'deactivate' | 'activate';
  /** Column → value designating the ONE row an update or (de)activation applies to. */
  match?: ReferenceRow;
  row?: ReferenceRow;
}

/** Every column of a row: the criteria that designate it, and it alone. */
export const matchOf = (columns: string[], row: ReferenceRow): ReferenceRow =>
  Object.fromEntries(columns.map((c) => [c, row[c] ?? '']));

/** The operation that turns `original` into `values`: an addition without an original, null when nothing changed. */
export function rowOperation(
  sheet: string,
  columns: string[],
  original: ReferenceRow | null,
  values: ReferenceRow,
): ReferenceOperation | null {
  const clean = Object.fromEntries(columns.map((c) => [c, (values[c] ?? '').trim()]));
  if (!original) return Object.values(clean).some(Boolean) ? { sheet, op: 'add', row: clean } : null;
  const changed = Object.fromEntries(columns.filter((c) => clean[c] !== (original[c] ?? '')).map((c) => [c, clean[c]]));
  return Object.keys(changed).length ? { sheet, op: 'update', match: matchOf(columns, original), row: changed } : null;
}

/** "Service: HP · Mode: Force" for the given columns (or every non-empty one), skipping blanks. */
export function describeRow(row: ReferenceRow | null, columns?: string[]): string {
  if (!row) return '';
  return (columns ?? Object.keys(row).filter((c) => c !== ACTIVE_COLUMN))
    .filter((c) => row[c] !== '' && row[c] !== undefined)
    .map((c) => `${c}: ${row[c]}`)
    .join(' · ');
}

/** What a change shows on each side: the changed cells of an edit, the whole row otherwise. */
export function changeSides(c: ReferenceChange): { before: string; after: string } {
  if (c.change === 'changed') {
    // A blank cell still has to show: "Comment: " would hide that a value was removed.
    const side = (row: ReferenceRow | null) => (c.columns ?? []).map((col) => `${col}: ${row?.[col] || '∅'}`).join(' · ');
    return { before: side(c.before), after: side(c.after) };
  }
  return { before: describeRow(c.before), after: describeRow(c.after) };
}
