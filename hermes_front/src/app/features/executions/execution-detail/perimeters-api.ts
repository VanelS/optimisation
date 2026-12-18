import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { Api } from '../../../core/api';
import { ExecutionDetail } from '../../../core/models';

/** Where the perimeter workbook of a categorization run stands, in the run metrics (`perimeters_workbook`). */
export interface PerimetersWorkbook {
  status: 'failed' | 'regenerated';
  error?: string;
  file?: string;
  regenerated_at?: string;
  regenerated_by?: string | null;
}

/** POST /executions/{run_id}/perimeters. */
export interface PerimetersRegenerated {
  file: string;
}

/**
 * The cause when the perimeter workbook of a succeeded run could not be written, else null.
 * An empty string means a failure without a recorded cause.
 */
export function perimetersFailure(run: ExecutionDetail | null): string | null {
  if (run?.status !== 'succeeded') return null;
  const workbook = run.transform_metrics?.['perimeters_workbook'];
  if (!workbook || typeof workbook !== 'object' || Array.isArray(workbook)) return null;
  const { status, error } = workbook as Partial<PerimetersWorkbook>;
  if (status !== 'failed') return null;
  return typeof error === 'string' ? error : '';
}

/** The server's `detail` when it says why, else null (the screen then shows its own message). */
export function regenerationError(e: HttpErrorResponse): string | null {
  const detail: unknown = e.error?.detail;
  return typeof detail === 'string' && detail ? detail : null;
}

/** Rebuilds the perimeter workbook of a run from its judged rows: neither the rules nor the AI run again. */
@Injectable({ providedIn: 'root' })
export class PerimetersApi {
  private readonly http = inject(HttpClient);
  private readonly api = inject(Api);

  regenerate(runId: string): Observable<PerimetersRegenerated> {
    return this.http.post<PerimetersRegenerated>(
      `${this.api.base}/executions/${encodeURIComponent(runId)}/perimeters`,
      {},
    );
  }
}
