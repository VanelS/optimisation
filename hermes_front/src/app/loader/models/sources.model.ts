/**
 * Loader shapes. API types mirror hermes_back/app/schemas/{sources,workbooks,datasets}.py
 * (French field names are the wire format); the rest is front-only state.
 */

export type CellValue = number | string;

// ---------- API ----------
export interface Sheet {
  nom: string;
  rows: CellValue[][];
}
export interface Workbook {
  fichier: string;
  taille: string;
  feuilles: Sheet[];
}
export interface UploadedWorkbook extends Workbook {
  id: string;
}
export interface WorkbookSummary {
  id: string;
  fichier: string;
  taille: string;
  feuilles: string[];
  uploaded_at: string;
}
export interface RejectedUpload {
  fichier: string;
  motif: string;
}
export interface BatchUpload {
  acceptes: WorkbookSummary[];
  refuses: RejectedUpload[];
}

export interface DbColumn {
  nom: string;
  type: string;
  cle?: string | null;
}
export interface DbTable {
  nom: string;
  cols: DbColumn[];
  lignes: number;
}
export interface Database {
  fichier: string;
  taille: string;
  tables: DbTable[];
}
export interface UploadedDatabase extends Database {
  id: string;
}
export interface DatabaseSummary {
  id: string;
  fichier: string;
  taille: string;
  tables: string[];
  uploaded_at: string;
}
export interface SqlResult {
  colonnes: { nom: string; type: string }[];
  lignes: CellValue[][];
  duree_ms: number;
  /** Only on uploaded databases (row cap reached). */
  tronque?: boolean;
}

export type DatasetKind = 'excel' | 'db';
export type DatasetColumnType = 'nombre' | 'texte';
export interface DatasetColumn {
  name: string;
  type: DatasetColumnType;
}
export interface DatasetDescriptorCreate {
  name: string;
  source: DatasetKind;
  filename_pattern: string;
  sheet_name?: string | null;
  cell_range?: string | null;
  sql?: string | null;
  cols: DatasetColumn[];
  mapping: Record<string, string>;
}
export interface DatasetDescriptor extends DatasetDescriptorCreate {
  id: string;
  created_at: string;
  updated_at: string;
}
export interface DatasetConsolidation {
  descriptor_id: string;
  name: string;
  cols: DatasetColumn[];
  mapping: Record<string, string>;
  rows: CellValue[][];
  sources: { filename: string; rows: number }[];
}

// ---------- Front-only ----------
/** 0-based, inclusive, normalized (r0 <= r1, c0 <= c1). */
export interface CellRange {
  r0: number;
  c0: number;
  r1: number;
  c1: number;
}
export type SourceKind = 'demo' | 'excel' | 'sqlite';

/** A workbook/database as shown by the loader; `id` is null for the demo source. */
export type LoadedWorkbook = Workbook & { id: string | null };
export type LoadedDatabase = Database & { id: string | null };

export interface GridHighlight {
  range: CellRange;
  color: string;
  label: string;
}

/** Fields shared by a dataset being configured and a validated one. */
export interface DatasetFields {
  kind: DatasetKind;
  name: string;
  /** Workbook/database file name, or the filename pattern for a consolidation. */
  fileName: string;
  workbookId: string | null;
  databaseId: string | null;
  sheet: string | null;
  /** A1 range including the header row. */
  range: string | null;
  sql: string | null;
  cols: DatasetColumn[];
  /** Source header → target column name. */
  mapping: Record<string, string>;
  rows: CellValue[][];
}

export interface PendingDataset extends DatasetFields {
  saveAsReusable: boolean;
  filenamePattern: string;
}

export interface Dataset extends DatasetFields {
  id: string;
  rowCount: number;
  descriptorId: string | null;
  /** Files merged by "Consolidate all". */
  contributions?: { filename: string; rows: number }[];
}

/** Range / dataset colours (grid tint, rail swatch). */
export const PALETTE = ['#8b46d6', '#19b6d6', '#e0861a', '#1a7f4b', '#d6457a'] as const;
export const paletteColor = (index: number): string => PALETTE[index % PALETTE.length];
