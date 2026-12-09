import { DestroyRef, Injectable, computed, inject, signal } from '@angular/core';
import { DraftRegistry } from '../../services/draft-registry';
import {
  CellRange,
  Dataset,
  DatasetColumn,
  DatasetConsolidation,
  DatasetDescriptor,
  GridHighlight,
  LoadedDatabase,
  LoadedWorkbook,
  PendingDataset,
  SourceKind,
  SqlResult,
  paletteColor,
} from '../models/sources.model';
import { FilenamePatternService } from './filename-pattern.service';
import { RangeService } from './range.service';

/** Dataset metadata kept in the encrypted draft: rows are excluded on purpose (size, data sensitivity). */
export type DatasetMeta = Omit<Dataset, 'rows'>;
export interface DatasetStoreDraft {
  source: SourceKind;
  datasets: DatasetMeta[];
}

const SOURCES: readonly SourceKind[] = ['demo', 'excel', 'sqlite'];
const isObj = (x: unknown): x is Record<string, unknown> => typeof x === 'object' && x !== null && !Array.isArray(x);
const isStrOrNull = (x: unknown) => x === null || typeof x === 'string';

export function isDatasetStoreDraft(x: unknown): x is DatasetStoreDraft {
  if (!isObj(x) || !SOURCES.includes(x['source'] as SourceKind) || !Array.isArray(x['datasets'])) return false;
  return x['datasets'].every(
    (d: unknown) =>
      isObj(d) &&
      typeof d['id'] === 'string' &&
      typeof d['name'] === 'string' &&
      (d['kind'] === 'excel' || d['kind'] === 'db') &&
      typeof d['fileName'] === 'string' &&
      typeof d['rowCount'] === 'number' &&
      ['sheet', 'range', 'sql', 'workbookId', 'databaseId', 'descriptorId'].every((k) => isStrOrNull(d[k])) &&
      Array.isArray(d['cols']) &&
      d['cols'].every((c: unknown) => isObj(c) && typeof c['name'] === 'string') &&
      isObj(d['mapping']),
  );
}

const newId = () => globalThis.crypto?.randomUUID?.() ?? `ds-${Date.now()}-${Math.random().toString(36).slice(2)}`;

/** Loader state shared by /charger-donnees and the wizard's ingestion step. */
@Injectable({ providedIn: 'root' })
export class DatasetStoreService {
  private readonly ranges = inject(RangeService);
  private readonly patterns = inject(FilenamePatternService);

  readonly source = signal<SourceKind>('demo');
  readonly workbook = signal<LoadedWorkbook | null>(null);
  readonly detection = signal<Record<string, string>>({});
  readonly sheetName = signal<string | null>(null);
  readonly selection = signal<CellRange | null>(null);
  readonly database = signal<LoadedDatabase | null>(null);
  readonly sql = signal('');
  readonly queryResult = signal<SqlResult | null>(null);
  readonly datasets = signal<Dataset[]>([]);
  readonly editingId = signal<string | null>(null);
  readonly pending = signal<PendingDataset | null>(null);

  readonly sheet = computed(() => {
    const wb = this.workbook();
    return wb?.feuilles.find((f) => f.nom === this.sheetName()) ?? wb?.feuilles[0] ?? null;
  });
  readonly detectedRange = computed(() => {
    const sheet = this.sheet();
    return sheet ? this.ranges.parseRange(this.detection()[sheet.nom]) : null;
  });

  /** Detected range of the sheet + ranges of datasets already taken from it, each with its colour. */
  readonly highlights = computed<GridHighlight[]>(() => {
    const wb = this.workbook();
    const sheet = this.sheet();
    if (!wb || !sheet) return [];
    const out: GridHighlight[] = [];
    const detected = this.detectedRange();
    if (detected) {
      const index = wb.feuilles.indexOf(sheet);
      out.push({ range: detected, color: paletteColor(index), label: 'LOADER.GRID.DETECTED' });
    }
    this.datasets().forEach((d, i) => {
      const r = d.kind === 'excel' && d.fileName === wb.fichier && d.sheet === sheet.nom ? this.ranges.parseRange(d.range) : null;
      if (r) out.push({ range: r, color: paletteColor(i), label: d.name });
    });
    return out;
  });

  constructor() {
    const unregister = inject(DraftRegistry).register<DatasetStoreDraft>({
      type: 'dataset-store',
      schemaVersion: 1,
      serialize: () => ({
        source: this.source(),
        datasets: this.datasets().map(({ rows: _rows, ...meta }) => meta),
      }),
      validate: isDatasetStoreDraft,
      restore: (draft) => {
        this.source.set(draft.source);
        this.datasets.set(draft.datasets.map((d) => ({ ...d, rows: [] })));
      },
      clear: () => this.reset(),
      isDirty: () => this.datasets().length > 0 || this.pending() !== null,
    });
    inject(DestroyRef).onDestroy(unregister);
  }

  selectSheet(name: string): void {
    this.sheetName.set(name);
    this.selection.set(null);
  }

  buildExcelPending(): void {
    const wb = this.workbook();
    const sheet = this.sheet();
    const sel = this.selection();
    if (!wb || !sheet || !sel || sel.r1 <= sel.r0) return;
    const table = this.ranges.extractTable(sheet.rows, sel);
    this.editingId.set(null);
    this.pending.set({
      kind: 'excel',
      name: this.freeName(this.ranges.slug(sheet.nom) || 'dataset'),
      fileName: wb.fichier,
      workbookId: wb.id,
      databaseId: null,
      sheet: sheet.nom,
      range: this.ranges.formatRange(sel),
      sql: null,
      cols: table.cols,
      mapping: this.defaultMapping(table.cols),
      rows: table.rows,
      saveAsReusable: false,
      filenamePattern: this.patterns.suggest(wb.fichier),
    });
  }

  buildDbPending(): void {
    const db = this.database();
    const res = this.queryResult();
    if (!db || !res || !res.colonnes.length) return;
    const all = { r0: 0, c0: 0, r1: res.lignes.length, c1: res.colonnes.length - 1 };
    const cols = this.ranges.extractTable([res.colonnes.map((c) => c.nom), ...res.lignes], all).cols;
    const table = /\bfrom\s+["`[]?(\w+)/i.exec(this.sql())?.[1] ?? 'query';
    this.editingId.set(null);
    this.pending.set({
      kind: 'db',
      name: this.freeName(this.ranges.slug(table) || 'query'),
      fileName: db.fichier,
      workbookId: null,
      databaseId: db.id,
      sheet: null,
      range: null,
      sql: this.sql().trim(),
      cols,
      mapping: this.defaultMapping(cols),
      rows: res.lignes,
      saveAsReusable: false,
      filenamePattern: this.patterns.suggest(db.fichier),
    });
  }

  patchPending(patch: Partial<PendingDataset>): void {
    this.pending.update((p) => (p ? { ...p, ...patch } : p));
  }

  /** Validates the pending dataset; returns an i18n error key, or the stored dataset. */
  commit(): { dataset?: Dataset; error?: string } {
    const p = this.pending();
    if (!p) return {};
    const name = p.name.trim();
    if (!name) return { error: 'LOADER.CONFIG.ERR_NAME_REQUIRED' };
    const editing = this.editingId();
    if (this.datasets().some((d) => d.id !== editing && d.name.toLowerCase() === name.toLowerCase())) {
      return { error: 'LOADER.CONFIG.ERR_NAME_TAKEN' };
    }
    const previous = this.datasets().find((d) => d.id === editing);
    const { saveAsReusable: _s, filenamePattern: _f, ...fields } = p;
    const dataset: Dataset = {
      ...fields,
      name,
      id: previous?.id ?? newId(),
      // A restored draft has no rows: keep the recorded count until the data is reloaded.
      rowCount: p.rows.length || previous?.rowCount || 0,
      descriptorId: previous?.descriptorId ?? null,
      contributions: previous?.contributions,
    };
    this.datasets.update((list) => (previous ? list.map((d) => (d.id === previous.id ? dataset : d)) : [...list, dataset]));
    this.pending.set(null);
    this.editingId.set(null);
    this.selection.set(null);
    return { dataset };
  }

  edit(id: string): void {
    const d = this.datasets().find((x) => x.id === id);
    if (!d) return;
    this.editingId.set(id);
    this.pending.set({ ...d, saveAsReusable: false, filenamePattern: this.patterns.suggest(d.fileName) });
  }

  remove(id: string): void {
    if (this.editingId() === id) this.cancelPending();
    this.datasets.update((list) => list.filter((d) => d.id !== id));
  }

  cancelPending(): void {
    this.pending.set(null);
    this.editingId.set(null);
  }

  setDescriptorId(datasetId: string, descriptorId: string): void {
    this.datasets.update((list) => list.map((d) => (d.id === datasetId ? { ...d, descriptorId } : d)));
  }

  /** "Consolidate all" result: replaces the dataset of the same name, or appends it. */
  addConsolidated(c: DatasetConsolidation, descriptor: DatasetDescriptor): void {
    const existing = this.datasets().find((d) => d.name.toLowerCase() === c.name.toLowerCase());
    const dataset: Dataset = {
      id: existing?.id ?? newId(),
      kind: 'excel',
      name: c.name,
      fileName: descriptor.filename_pattern,
      workbookId: null,
      databaseId: null,
      sheet: descriptor.sheet_name ?? null,
      range: descriptor.cell_range ?? null,
      sql: null,
      cols: c.cols,
      mapping: c.mapping,
      rows: c.rows,
      rowCount: c.rows.length,
      descriptorId: c.descriptor_id,
      contributions: c.sources,
    };
    this.datasets.update((list) => (existing ? list.map((d) => (d.id === existing.id ? dataset : d)) : [...list, dataset]));
  }

  reset(): void {
    this.source.set('demo');
    this.workbook.set(null);
    this.detection.set({});
    this.sheetName.set(null);
    this.selection.set(null);
    this.database.set(null);
    this.sql.set('');
    this.queryResult.set(null);
    this.datasets.set([]);
    this.cancelPending();
  }

  private defaultMapping(cols: DatasetColumn[]): Record<string, string> {
    return Object.fromEntries(cols.map((c) => [c.name, this.ranges.slug(c.name) || c.name]));
  }

  private freeName(base: string): string {
    const taken = new Set(this.datasets().map((d) => d.name.toLowerCase()));
    let name = base;
    for (let n = 2; taken.has(name.toLowerCase()); n++) name = `${base}_${n}`;
    return name;
  }
}
