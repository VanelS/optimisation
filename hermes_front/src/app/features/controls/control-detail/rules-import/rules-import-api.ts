import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { Api } from '../../../../core/api';
import { CategorizationRule } from '../../../../core/categorization-expression';
import { ControlVersionResponse } from '../../../../core/models';

/** What the champion and the file say for one rule (macro, sub-macro, active). */
export interface RuleOutcome {
  macro_category: string;
  submacro_category: string;
  enabled: boolean;
}

export interface RuleDiffDetail {
  /** Row of the mapping file the rule comes from. */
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
  details: RuleDiffDetail[];
}

/** POST /controls/{id}/categorization-rules/import/preview: nothing is saved. */
export interface CategorizationImportPreview {
  filename: string;
  champion: string | null;
  rule_count: number;
  /** Sent back with the import: the server refuses (409) a file that now compiles differently. */
  rules_digest: string;
  rules: CategorizationRule[];
  diff: RulesDiff;
  macro_categories: string[];
  criteria_columns: { column: string; frequency: number }[];
}

/** A formula of the mapping that does not compile, with its cell. */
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

/** Rules of the categorization control imported from the mapping file (Rules tab), then used by every run. */
@Injectable({ providedIn: 'root' })
export class RulesImportApi {
  private readonly http = inject(HttpClient);
  private readonly api = inject(Api);

  private url(controlId: string, suffix: string): string {
    return `${this.api.base}/controls/${encodeURIComponent(controlId)}/categorization-rules/${suffix}`;
  }

  preview(controlId: string, filename: string): Observable<CategorizationImportPreview> {
    return this.http.post<CategorizationImportPreview>(this.url(controlId, 'import/preview'), { filename });
  }

  save(controlId: string, filename: string, rulesDigest: string, makeChampion: boolean): Observable<ControlVersionResponse> {
    return this.http.post<ControlVersionResponse>(this.url(controlId, 'import'), {
      filename,
      rules_digest: rulesDigest,
      make_champion: makeChampion,
    });
  }
}
