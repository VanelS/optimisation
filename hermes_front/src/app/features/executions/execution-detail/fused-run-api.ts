import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { Api } from '../../../core/api';
import { ArtifactEntry, ExecutionAccepted } from '../../../core/models';
import { StepChoice } from './fused-gate';
import { FusedPhase } from './fused-run';

export const CONTINUE_ERROR_KEY = 'EXECUTIONS.FUSED.CONTINUE_ERROR';

/** Why a halted run could not be resumed: the reason of a refusal (409, 422), else the screen's own message key. */
export function continueError(e: HttpErrorResponse): string {
  const detail: unknown = e.error?.detail;
  return (e.status === 409 || e.status === 422) && typeof detail === 'string' && detail ? detail : CONTINUE_ERROR_KEY;
}

/** Routes proper to a fused run: resuming a halted run, and the files of one of its two phases. */
@Injectable({ providedIn: 'root' })
export class FusedRunApi {
  private readonly http = inject(HttpClient);
  private readonly api = inject(Api);

  private url(runId: string, suffix: string): string {
    return `${this.api.base}/executions/${encodeURIComponent(runId)}${suffix}`;
  }

  /**
   * POST /executions/{run_id}/continue: the categorization starts, once, with the chosen steps. Without a choice
   * the body is empty and the back plays pass 1 alone.
   */
  continue(runId: string, steps?: StepChoice): Observable<ExecutionAccepted> {
    return this.http.post<ExecutionAccepted>(this.url(runId, '/continue'), steps ? { steps } : {});
  }

  artifacts(runId: string, phase: FusedPhase): Observable<ArtifactEntry[]> {
    return this.http.get<ArtifactEntry[]>(this.url(runId, '/artifacts'), { params: { phase } });
  }

  artifactUrl(runId: string, name: string, phase: FusedPhase): string {
    return `${this.url(runId, `/artifacts/${encodeURIComponent(name)}`)}?phase=${phase}`;
  }
}
