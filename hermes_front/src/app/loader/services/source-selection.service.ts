import { HttpErrorResponse } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { Observable, catchError, finalize, forkJoin, map, of, switchMap } from 'rxjs';
import { SourcesApiService } from '../../core/api/sources-api.service';
import {
  BatchUpload,
  Database,
  DatabaseSummary,
  DatasetConsolidation,
  DatasetDescriptor,
  DatasetDescriptorCreate,
  LoadedDatabase,
  LoadedWorkbook,
  SourceKind,
  SqlResult,
  UploadedDatabase,
  UploadedWorkbook,
  Workbook,
  WorkbookSummary,
} from '../models/sources.model';
import { DatasetStoreService } from './dataset-store.service';
import { FilenamePatternService } from './filename-pattern.service';

export type LoaderZone = 'workbook' | 'upload' | 'database' | 'query' | 'descriptor' | 'consolidate';

interface WorkbookEntry {
  workbook: LoadedWorkbook;
  detection: Record<string, string>;
}

/** 4xx `detail` text when the back end gives one (422 reasons are meant for the user), else the i18n fallback. */
export function httpErrorMessage(e: unknown, fallback: string): string {
  if (e instanceof HttpErrorResponse && e.status >= 400 && e.status < 500) {
    const detail: unknown = (e.error as { detail?: unknown } | null)?.detail;
    if (typeof detail === 'string' && detail) return detail;
    if (Array.isArray(detail)) {
      const msgs = detail.map((d: { msg?: unknown }) => d?.msg).filter((m): m is string => typeof m === 'string');
      if (msgs.length) return msgs.join(' · ');
    }
  }
  return fallback;
}

const defaultQuery = (db: Database) => (db.tables[0] ? `SELECT *\nFROM   ${db.tables[0].nom}\nLIMIT  100;` : '');

/** Switches between the demo source and uploaded workbooks/databases; owns the calls to SourcesApiService. */
@Injectable({ providedIn: 'root' })
export class SourceSelectionService {
  private readonly api = inject(SourcesApiService);
  private readonly store = inject(DatasetStoreService);
  private readonly patterns = inject(FilenamePatternService);

  private readonly busyZones = signal<ReadonlySet<LoaderZone>>(new Set());
  readonly errors = signal<Partial<Record<LoaderZone, string>>>({});
  /** Workbooks accepted during this session (most recent first), and the last batch report. */
  readonly workbooks = signal<WorkbookSummary[]>([]);
  readonly lastBatch = signal<BatchUpload | null>(null);
  readonly activeWorkbookId = signal<string | null>(null);
  readonly descriptors = signal<DatasetDescriptor[]>([]);
  /** Excel descriptors matching at least one uploaded workbook. */
  readonly consolidable = computed(() =>
    this.descriptors().filter(
      (d) => d.source === 'excel' && this.workbooks().some((w) => this.patterns.matches(d.filename_pattern, w.fichier)),
    ),
  );

  private demo: { workbook: Workbook; detection: Record<string, string>; database: Database; sql: string } | null = null;
  private readonly cache = new Map<string, WorkbookEntry>();
  private sqliteDb: LoadedDatabase | null = null;
  private descriptorsLoaded = false;

  isBusy(zone: LoaderZone): boolean {
    return this.busyZones().has(zone);
  }

  /** Called when the loader opens: shows the current source again (state survives navigation). */
  init(): void {
    if (!this.descriptorsLoaded) this.loadDescriptors();
    if (!this.store.workbook() && !this.store.database()) this.select(this.store.source());
  }

  select(kind: SourceKind): void {
    this.store.source.set(kind);
    this.store.cancelPending();
    this.store.queryResult.set(null);
    this.errors.set({});
    if (kind === 'demo') {
      this.loadDemo();
    } else if (kind === 'excel') {
      const id = this.activeWorkbookId();
      this.showWorkbook(id ? (this.cache.get(id) ?? null) : null);
      this.showDatabase(null);
    } else {
      this.showWorkbook(null);
      this.showDatabase(this.sqliteDb);
    }
  }

  loadDemo(): void {
    if (this.demo) return this.applyDemo();
    const demo$ = forkJoin({
      workbook: this.api.workbook$<Workbook>(),
      detection: this.api.detection$(),
      database: this.api.database$<Database>(),
      sql: this.api.defaultSql$().pipe(map((r) => r.sql)),
    });
    this.run('workbook', demo$, 'COMMON.LOAD_ERROR', (d) => {
      this.demo = d;
      this.applyDemo();
    });
  }

  uploadWorkbooks(files: File[]): void {
    if (!files.length) return;
    this.run('upload', this.api.uploadWorkbooks$<BatchUpload>(files), 'LOADER.EXCEL.UPLOAD_ERROR', (res) => {
      this.lastBatch.set(res);
      const ids = new Set(res.acceptes.map((w) => w.id));
      this.workbooks.update((list) => [...res.acceptes, ...list.filter((w) => !ids.has(w.id))]);
      if (res.acceptes[0]) this.openWorkbook(res.acceptes[0].id);
    });
  }

  openWorkbook(id: string): void {
    this.activeWorkbookId.set(id);
    const cached = this.cache.get(id);
    if (cached) return this.showWorkbook(cached);
    const wb$ = forkJoin({
      workbook: this.api.uploadedWorkbook$<UploadedWorkbook>(id),
      detection: this.api.uploadedDetection$(id),
    });
    this.run('workbook', wb$, 'COMMON.LOAD_ERROR', (entry) => {
      this.cache.set(id, entry);
      if (this.store.source() === 'excel' && this.activeWorkbookId() === id) this.showWorkbook(entry);
    });
  }

  uploadDatabase(file: File): void {
    const db$ = this.api
      .uploadDatabase$<DatabaseSummary>(file)
      .pipe(switchMap((s) => this.api.uploadedDatabase$<UploadedDatabase>(s.id)));
    this.run('database', db$, 'LOADER.DB.UPLOAD_ERROR', (db) => {
      this.sqliteDb = db;
      if (this.store.source() === 'sqlite') this.showDatabase(db);
    });
  }

  /** Demo database: simulated result (the back end does not execute it). Uploaded: real read-only query. */
  runQuery(): void {
    const db = this.store.database();
    const sql = this.store.sql().trim();
    if (!db || !sql) return;
    const query$: Observable<SqlResult> = db.id ? this.api.runQuery$<SqlResult>(db.id, sql) : this.api.executeSql$<SqlResult>(sql);
    this.store.queryResult.set(null);
    this.run('query', query$, 'LOADER.DB.QUERY_ERROR', (r) => this.store.queryResult.set(r));
  }

  loadDescriptors(): void {
    this.run('descriptor', this.api.descriptors$<DatasetDescriptor>(), 'LOADER.RAIL.DESCRIPTORS_ERROR', (list) => {
      this.descriptorsLoaded = true;
      this.descriptors.set(list);
    });
  }

  saveDescriptor(datasetId: string, body: DatasetDescriptorCreate): void {
    this.run('descriptor', this.api.createDescriptor$<DatasetDescriptor>({ ...body }), 'LOADER.RAIL.DESCRIPTOR_ERROR', (d) => {
      this.descriptors.update((list) => [d, ...list]);
      this.store.setDescriptorId(datasetId, d.id);
    });
  }

  /** Applies every matching Excel descriptor to all uploaded workbooks; one failure does not hide the others. */
  consolidateAll(): void {
    const list = this.consolidable();
    if (!list.length) return;
    const calls = list.map((d) =>
      this.api.applyDescriptorToAll$<DatasetConsolidation>(d.id).pipe(
        map((c) => ({ d, c, error: null as string | null })),
        catchError((e: unknown) => of({ d, c: null, error: `${d.name} : ${httpErrorMessage(e, 'LOADER.RAIL.CONSOLIDATE_ERROR')}` })),
      ),
    );
    this.run('consolidate', forkJoin(calls), 'LOADER.RAIL.CONSOLIDATE_ERROR', (results) => {
      results.forEach((r) => r.c && this.store.addConsolidated(r.c, r.d));
      const failed = results.filter((r) => r.error).map((r) => r.error);
      if (failed.length) this.setError('consolidate', failed.join('\n'));
    });
  }

  private applyDemo(): void {
    const d = this.demo;
    if (!d || this.store.source() !== 'demo') return;
    this.showWorkbook({ workbook: { ...d.workbook, id: null }, detection: d.detection });
    this.store.database.set({ ...d.database, id: null });
    this.store.sql.set(d.sql);
  }

  private showWorkbook(entry: WorkbookEntry | null): void {
    this.store.workbook.set(entry?.workbook ?? null);
    this.store.detection.set(entry?.detection ?? {});
    this.store.sheetName.set(entry?.workbook.feuilles[0]?.nom ?? null);
    this.store.selection.set(null);
  }

  private showDatabase(db: LoadedDatabase | null): void {
    this.store.database.set(db);
    this.store.sql.set(db ? defaultQuery(db) : '');
    this.store.queryResult.set(null);
  }

  private run<T>(zone: LoaderZone, obs: Observable<T>, fallback: string, next: (v: T) => void): void {
    this.busyZones.update((s) => new Set(s).add(zone));
    this.setError(zone, null);
    obs
      .pipe(
        finalize(() =>
          this.busyZones.update((s) => {
            const copy = new Set(s);
            copy.delete(zone);
            return copy;
          }),
        ),
      )
      .subscribe({ next, error: (e: unknown) => this.setError(zone, httpErrorMessage(e, fallback)) });
  }

  private setError(zone: LoaderZone, message: string | null): void {
    this.errors.update((all) => {
      const copy = { ...all };
      if (message) copy[zone] = message;
      else delete copy[zone];
      return copy;
    });
  }
}
