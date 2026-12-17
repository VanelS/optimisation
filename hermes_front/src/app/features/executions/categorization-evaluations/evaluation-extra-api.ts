import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { Api } from '../../../core/api';
import { WorkflowRow } from './evaluation.model';

/** Evaluation endpoints the shared Api facade does not expose. */
@Injectable({ providedIn: 'root' })
export class EvaluationExtraApi {
  private readonly http = inject(HttpClient);
  private readonly api = inject(Api);

  workflow(runId: string, rowUid: string): Observable<WorkflowRow> {
    return this.http.get<WorkflowRow>(`${this.api.evaluationsUrl(runId)}/${encodeURIComponent(rowUid)}/workflow`);
  }
}
