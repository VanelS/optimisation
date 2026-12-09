import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { environment } from '../../environments/environment';
import { toParams } from '../api';
import { Json } from '../models';

/**
 * Loader sources, dataset descriptors and ML administration.
 * Shapes are declared by the consumers (loader/, features/categorization-ml/), hence the generics.
 */
@Injectable({ providedIn: 'root' })
export class SourcesApiService {
  private readonly http = inject(HttpClient);
  private readonly base = environment.apiUrl;
  private readonly mlBase = `${environment.apiUrl}/admin/categorization-ml`;

  // ---- Demo source (mock data served by the back end) ----
  workbook$<T = Json>(): Observable<T> {
    return this.http.get<T>(`${this.base}/workbook`);
  }
  detection$<T = Record<string, string>>(): Observable<T> {
    return this.http.get<T>(`${this.base}/detection`);
  }
  database$<T = Json>(): Observable<T> {
    return this.http.get<T>(`${this.base}/database`);
  }
  defaultSql$(): Observable<{ sql: string }> {
    return this.http.get<{ sql: string }>(`${this.base}/sql/default`);
  }
  executeSql$<T = Json>(sql: string): Observable<T> {
    return this.http.post<T>(`${this.base}/sql/execute`, { sql });
  }

  // ---- Uploaded workbooks / databases ----
  uploadWorkbooks$<T = Json>(files: File[]): Observable<T> {
    const form = new FormData();
    files.forEach((f) => form.append('files', f));
    return this.http.post<T>(`${this.base}/workbooks/batch`, form);
  }
  uploadedWorkbook$<T = Json>(id: string): Observable<T> {
    return this.http.get<T>(`${this.base}/workbooks/${encodeURIComponent(id)}`);
  }
  uploadedDetection$(id: string): Observable<Record<string, string>> {
    return this.http.get<Record<string, string>>(`${this.base}/workbooks/${encodeURIComponent(id)}/detection`);
  }
  uploadDatabase$<T = Json>(file: File): Observable<T> {
    const form = new FormData();
    form.append('file', file);
    return this.http.post<T>(`${this.base}/databases`, form);
  }
  uploadedDatabase$<T = Json>(id: string): Observable<T> {
    return this.http.get<T>(`${this.base}/databases/${encodeURIComponent(id)}`);
  }
  runQuery$<T = Json>(id: string, sql: string): Observable<T> {
    return this.http.post<T>(`${this.base}/databases/${encodeURIComponent(id)}/query`, { sql });
  }

  // ---- Dataset descriptors ----
  createDescriptor$<T = Json>(body: Json): Observable<T> {
    return this.http.post<T>(`${this.base}/datasets`, body);
  }
  descriptors$<T = Json>(filename?: string): Observable<T[]> {
    return this.http.get<T[]>(`${this.base}/datasets`, { params: toParams({ filename }) });
  }
  applyDescriptorToAll$<T = Json>(id: string): Observable<T> {
    return this.http.post<T>(`${this.base}/datasets/${encodeURIComponent(id)}/apply-all`, {});
  }

  // ---- ML categorization admin ----
  mlDatasets$<T = Json>(limit = 50, offset = 0): Observable<T> {
    return this.http.get<T>(`${this.mlBase}/datasets`, { params: toParams({ limit, offset }) });
  }
  mlCampaigns$<T = Json>(limit = 50, offset = 0): Observable<T> {
    return this.http.get<T>(`${this.mlBase}/campaigns`, { params: toParams({ limit, offset }) });
  }
  mlPreview$<T = Json>(body: Json): Observable<T> {
    return this.http.post<T>(`${this.mlBase}/datasets/preview`, body);
  }
  mlImport$<T = Json>(body: Json): Observable<T> {
    return this.http.post<T>(`${this.mlBase}/datasets/import`, body);
  }
  mlCampaignImport$<T = Json>(body: Json): Observable<T> {
    return this.http.post<T>(`${this.mlBase}/datasets/campaigns`, body);
  }
  mlLabelsImport$<T = Json>(body: Json): Observable<T> {
    return this.http.post<T>(`${this.mlBase}/datasets/labels`, body);
  }
  mlJobs$<T = Json>(limit = 50, offset = 0): Observable<T> {
    return this.http.get<T>(`${this.mlBase}/jobs`, { params: toParams({ limit, offset }) });
  }
  mlJob$<T = Json>(id: string): Observable<T> {
    return this.http.get<T>(`${this.mlBase}/jobs/${encodeURIComponent(id)}`);
  }
  mlLaunch$<T = Json>(datasetId: string, seed: number): Observable<T> {
    return this.http.post<T>(`${this.mlBase}/jobs`, { dataset_id: datasetId, seed });
  }
  mlModels$<T = Json>(limit = 50, offset = 0): Observable<T> {
    return this.http.get<T>(`${this.mlBase}/models`, { params: toParams({ limit, offset }) });
  }
  mlModel$<T = Json>(id: string): Observable<T> {
    return this.http.get<T>(`${this.mlBase}/models/${encodeURIComponent(id)}`);
  }
  mlComparison$<T = Json>(body: Json): Observable<T> {
    return this.http.post<T>(`${this.mlBase}/comparisons`, body);
  }
  mlDeployment$<T = Json>(): Observable<T> {
    return this.http.get<T>(`${this.mlBase}/deployment`);
  }
  mlHistory$<T = Json>(limit = 20): Observable<T> {
    return this.http.get<T>(`${this.mlBase}/deployment/history`, { params: toParams({ limit }) });
  }
  mlPromote$<T = Json>(body: Json): Observable<T> {
    return this.http.post<T>(`${this.mlBase}/deployment/promote`, body);
  }
  mlRollback$<T = Json>(body: Json): Observable<T> {
    return this.http.post<T>(`${this.mlBase}/deployment/rollback`, body);
  }
  mlTaxonomy$<T = Json>(version: string): Observable<T> {
    return this.http.get<T>(`${this.mlBase}/taxonomy/${encodeURIComponent(version)}`);
  }
  mlDrift$<T = Json>(params: { campaign_id: string; baseline_campaign_id?: string; min_support?: number }): Observable<T> {
    return this.http.get<T>(`${this.mlBase}/metrics/drift`, { params: toParams(params) });
  }
}
