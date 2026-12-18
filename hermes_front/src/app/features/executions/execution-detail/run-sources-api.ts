import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { Api } from '../../../core/api';

/** GET /executions/{run_id}/sources: a file the run read, with its fingerprint. */
export interface RunSource {
  name: string;
  /** Name of the original file, the one the download is saved under. */
  filename: string;
  size_bytes: number | null;
  sha256: string | null;
  /** Still downloadable exactly as the run read it (fingerprint checked); false once deleted or replaced. */
  available: boolean;
}

/** Download address of a run's source file (the back serves it only while its fingerprint is unchanged). */
export function runSourceUrl(base: string, runId: string, name: string): string {
  return `${base}/executions/${encodeURIComponent(runId)}/sources/${encodeURIComponent(name)}`;
}

/** First characters of a SHA-256, enough to compare two runs at a glance; the full value goes in the tooltip. */
export function shortSha(sha: string | null | undefined, length = 12): string {
  return sha ? sha.slice(0, length) : '—';
}

/** Source files of a run: what it read, to compare runs and hand the same files back to the business. */
@Injectable({ providedIn: 'root' })
export class RunSourcesApi {
  private readonly http = inject(HttpClient);
  private readonly api = inject(Api);

  list(runId: string): Observable<RunSource[]> {
    return this.http.get<RunSource[]>(
      `${this.api.base}/executions/${encodeURIComponent(runId)}/sources`,
    );
  }

  url(runId: string, name: string): string {
    return runSourceUrl(this.api.base, runId, name);
  }
}
