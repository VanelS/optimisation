import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable, catchError, switchMap, throwError } from 'rxjs';
import { Api } from '../../../../core/api';
import { CategorizationRule } from '../../../../core/categorization-expression';
import { ControlVersionResponse } from '../../../../core/models';

/** What the champion and the file say for one rule (macro, sub-macro, active). */
export interface RuleOutcome {
  macro_category: string;
  submacro_category: string;
  enabled: boolean;
}

/** `replace`: the file's rules become the rules. `merge`: they are added to the champion's or update them. */
export type ImportMode = 'replace' | 'merge';

export interface RuleDiffDetail {
  /** Number of the rule once imported (a removed rule: its number in the champion). */
  rule_id: number;
  kind: 'added' | 'changed' | 'removed';
  before: RuleOutcome | null;
  after: RuleOutcome | null;
}

export interface RulesDiff {
  added: number[];
  changed: number[];
  removed: number[];
  unchanged: number;
  /** Merge only: rules of the champion the file does not mention, kept as they are. */
  kept: number;
  details: RuleDiffDetail[];
}

/** POST /controls/{id}/categorization-rules/import/preview: nothing is saved. */
export interface CategorizationImportPreview {
  filename: string;
  champion: string | null;
  /** Rules read in the file. */
  rule_count: number;
  /** Sent back with the import: the server refuses (409) a file, a mode or rules that now give another result. */
  rules_digest: string;
  /** The rules as they would be saved (merge: the champion's included). */
  rules: CategorizationRule[];
  diff: RulesDiff;
  macro_categories: string[];
  criteria_columns: { column: string; frequency: number }[];
  mode: ImportMode;
  /** Rules of the version that would be saved. */
  result_count: number;
  /** Version a workbook exported from the rules page comes from; null for any other file. */
  source_version: string | null;
  /** The workbook was exported from another version than the champion: its rules may have changed since. */
  source_outdated: boolean;
}

/** A formula of the mapping that does not compile, or a wrong number / status cell (`kind: 'value'`), with its cell. */
export interface MappingDiagnostic {
  sheet?: string;
  row?: number;
  cell?: string;
  formula_type?: string;
  kind?: string;
  position?: number;
  message?: string;
}

/** The server's `detail`: a message, or `{ message, diagnostics }` when formulas of the file are at fault. */
export function importError(e: HttpErrorResponse): { message: string | null; diagnostics: MappingDiagnostic[] } {
  const detail: unknown = e.error?.detail;
  if (typeof detail === 'string') return { message: detail, diagnostics: [] };
  if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
    const d = detail as { message?: unknown; diagnostics?: unknown };
    return {
      message: typeof d.message === 'string' ? d.message : null,
      diagnostics: Array.isArray(d.diagnostics) ? (d.diagnostics as MappingDiagnostic[]) : [],
    };
  }
  return { message: null, diagnostics: [] };
}

/** Text of a small blob. `FileReader` rather than `Blob.text()`, which not every runtime of the app's tests has. */
function blobText(blob: Blob): Observable<string> {
  return new Observable<string>((observer) => {
    const reader = new FileReader();
    reader.onload = () => {
      observer.next(typeof reader.result === 'string' ? reader.result : '');
      observer.complete();
    };
    reader.onerror = () => {
      observer.next('');
      observer.complete();
    };
    reader.readAsText(blob);
  });
}

/** A refusal of a download arrives as a file: give it back as the usual `{ detail }` body so its reason can be shown. */
function readableError(e: HttpErrorResponse): Observable<never> {
  if (!(e.error instanceof Blob)) return throwError(() => e);
  return blobText(e.error).pipe(
    switchMap((text) => {
      let body: unknown = null;
      try {
        body = JSON.parse(text);
      } catch {
        // Not JSON (proxy page, empty body): the status alone is the error.
      }
      return throwError(() => new HttpErrorResponse({ error: body, status: e.status, statusText: e.statusText, url: e.url ?? undefined }));
    }),
  );
}

/** Rules of the categorization control imported from the mapping file (Rules tab), then used by every run. */
@Injectable({ providedIn: 'root' })
export class RulesImportApi {
  private readonly http = inject(HttpClient);
  private readonly api = inject(Api);

  private url(controlId: string, suffix: string): string {
    return `${this.api.base}/controls/${encodeURIComponent(controlId)}/categorization-rules/${suffix}`;
  }

  preview(controlId: string, filename: string, mode: ImportMode = 'replace'): Observable<CategorizationImportPreview> {
    return this.http.post<CategorizationImportPreview>(this.url(controlId, 'import/preview'), { filename, mode });
  }

  save(
    controlId: string,
    filename: string,
    rulesDigest: string,
    makeChampion: boolean,
    mode: ImportMode = 'replace',
  ): Observable<ControlVersionResponse> {
    return this.http.post<ControlVersionResponse>(this.url(controlId, 'import'), {
      filename,
      rules_digest: rulesDigest,
      make_champion: makeChampion,
      mode,
    });
  }

  /**
   * The draft of the rules page as ONE version. `baseVersion`: the champion the draft began on (409 when it moved;
   * null saves on the champion of the moment). `makeChampion` is refused (403) to a role that may not promote.
   */
  saveRules(
    controlId: string,
    rules: CategorizationRule[],
    baseVersion: string | null,
    makeChampion: boolean,
  ): Observable<ControlVersionResponse> {
    return this.http.post<ControlVersionResponse>(this.url(controlId, 'save'), {
      rules,
      base_version: baseVersion,
      make_champion: makeChampion,
    });
  }

  /** Workbook of the champion's rules (`ruleIds`, or all of them when null) that the import reads back. */
  export(controlId: string, ruleIds: number[] | null): Observable<Blob> {
    return this.http
      .post(this.url(controlId, 'export'), { rule_ids: ruleIds }, { responseType: 'blob' })
      .pipe(catchError((e: HttpErrorResponse) => readableError(e)));
  }
}
