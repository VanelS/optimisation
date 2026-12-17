import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { Api } from '../../../core/api';
import { RevisionItem, WorkflowRow } from './evaluation.model';

/** Evaluation endpoints the shared Api facade does not expose. */
@Injectable({ providedIn: 'root' })
export class EvaluationExtraApi {
  private readonly http = inject(HttpClient);
  private readonly api = inject(Api);

  workflow(runId: string, rowUid: string): Observable<WorkflowRow> {
    return this.http.get<WorkflowRow>(`${this.api.evaluationsUrl(runId)}/${encodeURIComponent(rowUid)}/workflow`);
  }

  /** Saved versions and workflow events: dates and authors of the CC&C proposal, the DATR edits and the decision. */
  revisions(runId: string, rowUid: string): Observable<RevisionItem[]> {
    return this.http.get<RevisionItem[]>(`${this.api.evaluationsUrl(runId)}/${encodeURIComponent(rowUid)}/revisions`);
  }
}
