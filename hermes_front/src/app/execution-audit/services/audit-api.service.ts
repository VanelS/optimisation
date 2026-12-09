import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { toParams } from '../../core/api';
import { environment } from '../../environments/environment';
import { AuditStage, AuditSummary, DataPreviewResponse } from '../models/audit.model';

/** GET /executions/{runId}/audit and /audit/data (not covered by the core Api facade). */
@Injectable({ providedIn: 'root' })
export class AuditApiService {
  private readonly http = inject(HttpClient);
  private readonly base = `${environment.apiUrl}/executions`;

  getAuditSummary$(runId: string): Observable<AuditSummary> {
    return this.http.get<AuditSummary>(`${this.base}/${encodeURIComponent(runId)}/audit`);
  }

  getAuditData$(
    runId: string,
    stage: AuditStage,
    opts: { source?: string | null; limit?: number; offset?: number } = {},
  ): Observable<DataPreviewResponse> {
    return this.http.get<DataPreviewResponse>(`${this.base}/${encodeURIComponent(runId)}/audit/data`, {
      params: toParams({ stage, source: opts.source, limit: opts.limit, offset: opts.offset }),
    });
  }
}
