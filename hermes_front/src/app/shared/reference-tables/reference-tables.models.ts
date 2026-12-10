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

/** One row operation, as the assistant proposes it; the back end validates it like an import. */
export interface ReferenceOperation {
  op: 'add' | 'update' | 'deactivate' | 'activate';
  sheet: string;
  match?: ReferenceRow;
  row?: ReferenceRow;
}

export const ACTIVE_COLUMN = 'Active';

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
