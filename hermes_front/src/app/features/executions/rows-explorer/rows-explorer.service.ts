import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { toParams } from '../../../core/api';
import { Judgment, ReasonCategory } from '../../../core/models';
import { environment } from '../../../environments/environment';
import { ExplorerFilter, ExplorerPage, ExplorerValues, QueryParams } from './explorer.model';

export interface BatchJudgeRequest {
  status: string | null;
  filters: readonly ExplorerFilter[];
  judgment: Judgment;
  reason: string;
  author: string;
  reason_category: ReasonCategory | null;
  /** The count shown before validating: the back refuses (409) if the batch changed since. */
  expected_count: number;
}

export interface BatchJudgeResult {
  created: number;
  conflicts: number;
}

/** `/executions/{run_id}/rows-explorer/*`: not part of the shared Api facade, so it lives with its feature. */
@Injectable({ providedIn: 'root' })
export class RowsExplorerApi {
  private readonly http = inject(HttpClient);
  private readonly base = environment.apiUrl;

  private url(runId: string, suffix = ''): string {
    return `${this.base}/executions/${encodeURIComponent(runId)}/rows-explorer${suffix}`;
  }

  page(runId: string, params: QueryParams): Observable<ExplorerPage> {
    return this.http.get<ExplorerPage>(this.url(runId), { params: toParams(params) });
  }

  values(runId: string, params: QueryParams): Observable<ExplorerValues> {
    return this.http.get<ExplorerValues>(this.url(runId, '/values'), { params: toParams(params) });
  }

  exportCsv(runId: string, params: QueryParams): Observable<Blob> {
    return this.http.get(this.url(runId, '/export'), { params: toParams(params), responseType: 'blob' });
  }

  judge(runId: string, body: BatchJudgeRequest): Observable<BatchJudgeResult> {
    return this.http.post<BatchJudgeResult>(this.url(runId, '/judge'), body);
  }
}
