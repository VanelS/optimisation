import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable, concatMap, from, last, switchMap } from 'rxjs';
import { environment } from '../environments/environment';
import {
  ArtifactEntry,
  ControlSummary,
  ControlVersionResponse,
  Disposition,
  DispositionRequest,
  DryRunResult,
  EvidenceFile,
  EvidenceListResponse,
  ExecuteRequest,
  ExecutionAccepted,
  ExecutionDetail,
  ExecutionSummary,
  HistoryResponse,
  InputFileUploaded,
  Json,
  Occurrence,
  Planning,
  RerunContext,
  RerunRequest,
  RiskLevel,
  RowsPage,
  RuleSummary,
  RulesSource,
  SectionSummary,
  SourceReadOptions,
  UserProfileKind,
  UserProfileRecord,
  ValidateSourceResult,
} from './models';

type Params = Record<string, string | number | boolean | null | undefined | readonly string[]>;

/** Drops null/undefined/'' so they never reach the query string. */
export function toParams(params: Params = {}): HttpParams {
  let p = new HttpParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === null || v === undefined || v === '') continue;
    if (Array.isArray(v)) v.forEach((item) => (p = p.append(k, String(item))));
    else p = p.set(k, String(v));
  }
  return p;
}

const enc = encodeURIComponent;
export const CHUNK_SIZE = 5 * 1024 * 1024;

/**
 * Le SEUL endroit du front qui parle HTTP pour les contrôles, exécutions, évaluations,
 * chat, assistant et profils. CSRF and credentials are added by the interceptors.
 */
@Injectable({ providedIn: 'root' })
export class Api {
  private readonly http = inject(HttpClient);
  readonly base = environment.apiUrl;

  // ---------------- Controls ----------------
  listControls(): Observable<ControlSummary[]> {
    return this.http.get<ControlSummary[]>(`${this.base}/controls`);
  }
  getControl(id: string): Observable<ControlSummary> {
    return this.http.get<ControlSummary>(`${this.base}/controls/${enc(id)}`);
  }
  /** `section`: events that concern that section code; `actions`: comma-separated action types. */
  getHistory(
    id: string,
    cursor?: string | null,
    filters: { section?: string; actions?: string } = {},
  ): Observable<HistoryResponse> {
    return this.http.get<HistoryResponse>(`${this.base}/controls/${enc(id)}/history`, {
      params: toParams({ cursor, ...filters }),
    });
  }
  getVersion(id: string, version: string): Observable<Json> {
    return this.http.get<Json>(`${this.base}/controls/${enc(id)}/versions/${enc(version)}`);
  }
  /** POST /controls with {control_id, definition} (the legacy /controles route never existed). */
  createControl(controlId: string, definition: Json): Observable<ControlVersionResponse> {
    return this.http.post<ControlVersionResponse>(`${this.base}/controls`, {
      control_id: controlId,
      definition,
    });
  }
  createVersion(id: string, definition: Json, makeChampion = true): Observable<ControlVersionResponse> {
    return this.http.post<ControlVersionResponse>(`${this.base}/controls/${enc(id)}/versions`, {
      definition,
      make_champion: makeChampion,
    });
  }
  setChampion(id: string, version: string): Observable<ControlVersionResponse> {
    return this.http.put<ControlVersionResponse>(`${this.base}/controls/${enc(id)}/champion`, { version });
  }
  updatePlanning(
    id: string,
    body: { risk_level?: RiskLevel | null; planning?: Planning | null; make_champion?: boolean },
  ): Observable<ControlVersionResponse> {
    return this.http.put<ControlVersionResponse>(`${this.base}/controls/${enc(id)}/planning`, body);
  }
  deleteVersion(id: string, version: string): Observable<void> {
    return this.http.delete<void>(`${this.base}/controls/${enc(id)}/versions/${enc(version)}`);
  }
  toggleRules(
    id: string,
    version: string,
    enabledRules: string[],
    makeChampion = false,
  ): Observable<ControlVersionResponse> {
    return this.http.post<ControlVersionResponse>(`${this.base}/controls/${enc(id)}/versions/${enc(version)}/toggle-rules`, {
      enabled_rules: enabledRules,
      make_champion: makeChampion,
    });
  }
  execute(id: string, body: ExecuteRequest): Observable<ExecutionAccepted> {
    return this.http.post<ExecutionAccepted>(`${this.base}/controls/${enc(id)}/executions`, body);
  }
  validateSource(
    id: string,
    body: { source_name: string; filename: string; version?: string; rules_source?: RulesSource },
  ): Observable<ValidateSourceResult> {
    return this.http.post<ValidateSourceResult>(`${this.base}/controls/${enc(id)}/validate-source`, body);
  }
  dryRun(
    id: string,
    body: {
      sources: Record<string, string>;
      version?: string;
      rules_source?: RulesSource;
      sample_rows?: number;
      source_options?: Record<string, SourceReadOptions>;
    },
  ): Observable<DryRunResult> {
    return this.http.post<DryRunResult>(`${this.base}/controls/${enc(id)}/dry-run`, body);
  }
  /** Settings tables stored with the champion version. */
  getReferenceTables<T = Json>(id: string): Observable<T> {
    return this.http.get<T>(`${this.base}/controls/${enc(id)}/reference-tables`);
  }
  /** Diff and errors of a workbook import or of row operations. Saves nothing. */
  previewReferenceTables<T = Json>(id: string, input: { file?: File; operations?: unknown[] }): Observable<T> {
    const form = new FormData();
    if (input.file) form.append('file', input.file);
    if (input.operations) form.append('operations', JSON.stringify(input.operations));
    return this.http.post<T>(`${this.base}/controls/${enc(id)}/reference-tables/preview`, form);
  }
  saveReferenceTables(
    id: string,
    body: {
      tables: Record<string, Record<string, string>[]>;
      base_version: string | null;
      make_champion: boolean;
      reason?: string;
    },
  ): Observable<ControlVersionResponse> {
    return this.http.post<ControlVersionResponse>(`${this.base}/controls/${enc(id)}/reference-tables`, body);
  }
  suggestRules<T = Json>(id: string, form: FormData): Observable<T> {
    return this.http.post<T>(`${this.base}/controls/${enc(id)}/suggest-rules`, form);
  }
  mappingDiagnostics<T = Json>(id: string, context: Json): Observable<T> {
    return this.http.post<T>(`${this.base}/controls/${enc(id)}/mapping-diagnostics`, context);
  }
  mappingAssistance<T = Json>(id: string, body: Json): Observable<T> {
    return this.http.post<T>(`${this.base}/controls/${enc(id)}/mapping-assistance`, body);
  }
  correctMapping(id: string, body: Json): Observable<InputFileUploaded> {
    return this.http.post<InputFileUploaded>(`${this.base}/controls/${enc(id)}/mapping-corrections`, body);
  }
  getCategorizationRules<T = Json>(id: string): Observable<T[]> {
    return this.http.get<T[]>(`${this.base}/controls/${enc(id)}/categorization-rules`);
  }
  getCategorizationRuleActivity<T = Json>(id: string, body: { run_id?: string; rules?: Json[] }): Observable<T> {
    return this.http.post<T>(`${this.base}/controls/${enc(id)}/categorization-rules/activity`, body);
  }
  toggleCategorizationRules(id: string, enabledRuleIds: number[], makeChampion = false): Observable<ControlVersionResponse> {
    return this.http.post<ControlVersionResponse>(`${this.base}/controls/${enc(id)}/toggle-categorization-rules`, {
      enabled_rule_ids: enabledRuleIds,
      make_champion: makeChampion,
    });
  }
  upsertCategorizationRule(id: string, rule: Json, makeChampion = false): Observable<ControlVersionResponse> {
    return this.http.post<ControlVersionResponse>(`${this.base}/controls/${enc(id)}/upsert-categorization-rule`, {
      rule,
      make_champion: makeChampion,
    });
  }
  deleteCategorizationRule(id: string, ruleId: number, makeChampion = false): Observable<ControlVersionResponse> {
    return this.http.delete<ControlVersionResponse>(
      `${this.base}/controls/${enc(id)}/categorization-rules/${ruleId}`,
      { params: toParams({ make_champion: makeChampion }) },
    );
  }
  validateCategorizationRules<T = Json>(id: string): Observable<T> {
    return this.http.post<T>(`${this.base}/controls/${enc(id)}/validate-categorization-rules`, {});
  }
  listOccurrences(id: string, limit = 24): Observable<Occurrence[]> {
    return this.http.get<Occurrence[]>(`${this.base}/controls/${enc(id)}/occurrences`, {
      params: toParams({ limit }),
    });
  }
  listDispositions(id: string): Observable<Disposition[]> {
    return this.http.get<Disposition[]>(`${this.base}/controls/${enc(id)}/dispositions`);
  }
  listEvidence(id: string): Observable<EvidenceListResponse> {
    return this.http.get<EvidenceListResponse>(`${this.base}/controls/${enc(id)}/evidence`);
  }
  /** A document's text (cut to 12,000 characters), to give it to the assistant as context. */
  getEvidenceText(id: string, filename: string): Observable<{ name: string; text: string; truncated: boolean }> {
    return this.http.get<{ name: string; text: string; truncated: boolean }>(
      `${this.base}/controls/${enc(id)}/evidence/${enc(filename)}/text`,
    );
  }
  uploadEvidence(id: string, file: File): Observable<EvidenceFile> {
    const form = new FormData();
    form.append('file', file);
    return this.http.post<EvidenceFile>(`${this.base}/controls/${enc(id)}/evidence`, form);
  }
  downloadEvidence(id: string, filename: string): Observable<Blob> {
    return this.http.get(`${this.base}/controls/${enc(id)}/evidence/${enc(filename)}`, {
      responseType: 'blob',
    });
  }
  deleteEvidence(id: string, filename: string): Observable<void> {
    return this.http.delete<void>(`${this.base}/controls/${enc(id)}/evidence/${enc(filename)}`);
  }

  // ---------------- Dispositions ----------------
  judge(runId: string, identityKey: string, body: DispositionRequest): Observable<Disposition> {
    return this.http.post<Disposition>(
      `${this.base}/executions/${enc(runId)}/rows/${enc(identityKey)}/disposition`,
      body,
    );
  }
  revoke(dispositionId: string): Observable<void> {
    return this.http.delete<void>(`${this.base}/dispositions/${enc(dispositionId)}`);
  }

  // ---------------- Inputs ----------------
  uploadInput(file: File, sheet?: string | null, controlId?: string | null): Observable<InputFileUploaded> {
    const form = new FormData();
    // Explicit name: a file picked from a folder would otherwise be sent as "folder/name.csv".
    form.append('file', file, file.name);
    return this.http.post<InputFileUploaded>(`${this.base}/inputs`, form, {
      params: toParams({ sheet, control_id: controlId }),
    });
  }
  /** Sequential 5 MiB chunks: an edge proxy buffers whole bodies and resets large uploads. */
  uploadInputChunked(file: File, sheet?: string | null, controlId?: string | null): Observable<InputFileUploaded> {
    if (file.size <= CHUNK_SIZE) return this.uploadInput(file, sheet, controlId);
    const init$ = this.http.post<{ upload_id: string; chunk_size?: number }>(`${this.base}/inputs/upload/init`, {
      filename: file.name,
      total_size: file.size,
      sheet: sheet ?? null,
      control_id: controlId ?? null,
    });
    return init$.pipe(
      switchMap(({ upload_id, chunk_size }) => {
        const size = chunk_size || CHUNK_SIZE;
        const count = Math.ceil(file.size / size);
        const indexes = Array.from({ length: count }, (_, i) => i);
        return from(indexes).pipe(
          concatMap((index) => {
            const form = new FormData();
            form.append('file', file.slice(index * size, (index + 1) * size), file.name);
            return this.http.post(`${this.base}/inputs/upload/${enc(upload_id)}/chunk`, form, {
              params: toParams({ index }),
            });
          }),
          last(),
          switchMap(() =>
            this.http.post<InputFileUploaded>(`${this.base}/inputs/upload/${enc(upload_id)}/complete`, {}),
          ),
        );
      }),
    );
  }

  // ---------------- Executions ----------------
  listExecutions(params: {
    control_id?: string | null;
    status?: string | null;
    since?: string | null;
    until?: string | null;
    limit?: number;
    offset?: number;
  } = {}): Observable<ExecutionSummary[]> {
    return this.http.get<ExecutionSummary[]>(`${this.base}/executions`, { params: toParams(params) });
  }
  getExecution(runId: string): Observable<ExecutionDetail> {
    return this.http.get<ExecutionDetail>(`${this.base}/executions/${enc(runId)}`);
  }
  deleteExecution(runId: string): Observable<void> {
    return this.http.delete<void>(`${this.base}/executions/${enc(runId)}`);
  }
  getRerunContext(runId: string): Observable<RerunContext> {
    return this.http.get<RerunContext>(`${this.base}/executions/${enc(runId)}/rerun-context`);
  }
  rerunExecution(runId: string, body: RerunRequest): Observable<ExecutionAccepted> {
    return this.http.post<ExecutionAccepted>(`${this.base}/executions/${enc(runId)}/rerun`, body);
  }
  listArtifacts(runId: string): Observable<ArtifactEntry[]> {
    return this.http.get<ArtifactEntry[]>(`${this.base}/executions/${enc(runId)}/artifacts`);
  }
  artifactUrl(runId: string, name: string): string {
    return `${this.base}/executions/${enc(runId)}/artifacts/${enc(name)}`;
  }
  exportExcelUrl(runId: string): string {
    return `${this.base}/executions/${enc(runId)}/export-excel`;
  }
  listRows(
    runId: string,
    params: { status?: string | null; rule_name?: string | null; limit?: number; offset?: number } = {},
  ): Observable<RowsPage> {
    return this.http.get<RowsPage>(`${this.base}/executions/${enc(runId)}/rows`, { params: toParams(params) });
  }
  getRowAuditDetail<T = Json>(
    runId: string,
    identityKey: string,
    params: { rule_name?: string | null; evaluations_offset?: number; links_offset?: number; limit?: number } = {},
  ): Observable<T> {
    return this.http.get<T>(`${this.base}/executions/${enc(runId)}/rows/${enc(identityKey)}/audit-detail`, {
      params: toParams(params),
    });
  }
  getRulesSummary(runId: string): Observable<RuleSummary[]> {
    return this.http.get<RuleSummary[]>(`${this.base}/executions/${enc(runId)}/rules-summary`);
  }
  getSectionsSummary(runId: string): Observable<SectionSummary[]> {
    return this.http.get<SectionSummary[]>(`${this.base}/executions/${enc(runId)}/sections-summary`);
  }
  getSectionSettingMeta<T = Json>(runId: string): Observable<T> {
    return this.http.get<T>(`${this.base}/executions/${enc(runId)}/section-setting-results`);
  }
  getSectionSettingData<T = Json>(
    runId: string,
    viewKey: string,
    params: {
      limit?: number;
      offset?: number;
      search?: string;
      sort?: string;
      direction?: 'asc' | 'desc';
      filters?: string;
      ko_rules?: string;
      exact?: boolean;
    } = {},
  ): Observable<T> {
    return this.http.get<T>(`${this.base}/executions/${enc(runId)}/section-setting-results/${enc(viewKey)}`, {
      params: toParams(params),
    });
  }
  /** CSV of a view's rows: the page's filters without pagination, or the sections listed in `keys`. */
  exportSectionSettingRows(
    runId: string,
    viewKey: string,
    params: {
      search?: string;
      sort?: string;
      direction?: 'asc' | 'desc';
      filters?: string;
      ko_rules?: string;
      keys?: string;
      exact?: boolean;
    } = {},
  ): Observable<Blob> {
    return this.http.get(`${this.base}/executions/${enc(runId)}/section-setting-results/${enc(viewKey)}/export`, {
      params: toParams(params),
      responseType: 'blob',
    });
  }
  getSectionSettingReporting<T = Json>(runId: string): Observable<T> {
    return this.http.get<T>(`${this.base}/executions/${enc(runId)}/section-setting-reporting`);
  }
  getChatContextSummary<T = Json>(runId: string): Observable<T> {
    return this.http.get<T>(`${this.base}/executions/${enc(runId)}/chat-context`);
  }

  // ---------------- Categorization evaluations ----------------
  evaluationsUrl(runId: string): string {
    return `${this.base}/executions/${enc(runId)}/categorization-evaluations`;
  }
  listCategorizationEvaluations<T = Json>(runId: string, params: Params = {}): Observable<T> {
    return this.http.get<T>(this.evaluationsUrl(runId), { params: toParams(params) });
  }
  getCategorizationEvaluationSummary<T = Json>(runId: string): Observable<T> {
    return this.http.get<T>(`${this.evaluationsUrl(runId)}/summary`);
  }
  exportCategorizationEvaluations(runId: string, params: Params = {}): Observable<Blob> {
    return this.http.get(`${this.evaluationsUrl(runId)}/export`, { params: toParams(params), responseType: 'blob' });
  }
  startCategorizationFullExport<T = Json>(runId: string, params: Params = {}): Observable<T> {
    return this.http.post<T>(`${this.evaluationsUrl(runId)}/full-export`, {}, { params: toParams(params) });
  }
  getCategorizationFullExport<T = Json>(runId: string, jobId: string): Observable<T> {
    return this.http.get<T>(`${this.evaluationsUrl(runId)}/full-export/${enc(jobId)}`);
  }
  downloadCategorizationFullExport(runId: string, jobId: string): Observable<Blob> {
    return this.http.get(`${this.evaluationsUrl(runId)}/full-export/${enc(jobId)}/file`, { responseType: 'blob' });
  }
  previewCategorizationEvaluationImport<T = Json>(runId: string, file: File): Observable<T> {
    const form = new FormData();
    form.append('file', file);
    return this.http.post<T>(`${this.evaluationsUrl(runId)}/import/preview`, form);
  }
  commitCategorizationEvaluationImport<T = Json>(runId: string, previewId: string): Observable<T> {
    return this.http.post<T>(`${this.evaluationsUrl(runId)}/import/${enc(previewId)}/commit`, {});
  }
  getCategorizationEvaluationOperators<T = Json>(runId: string): Observable<T> {
    return this.http.get<T>(`${this.evaluationsUrl(runId)}/operators`);
  }
  bulkCategorizationEvaluations<T = Json>(runId: string, body: Json): Observable<T> {
    return this.http.post<T>(`${this.evaluationsUrl(runId)}/bulk`, body);
  }
  listCategorizationProcessedRows<T = Json>(runId: string, params: Params = {}): Observable<T> {
    return this.http.get<T>(`${this.evaluationsUrl(runId)}/processed-rows`, { params: toParams(params) });
  }
  getCategorizationEvaluationComments<T = Json>(runId: string): Observable<T[]> {
    return this.http.get<T[]>(`${this.evaluationsUrl(runId)}/comments`);
  }
  getCategorizationTaxonomy<T = Json>(runId: string): Observable<T[]> {
    return this.http.get<T[]>(`${this.evaluationsUrl(runId)}/taxonomy`);
  }
  getCategorizationAnalysis<T = Json>(runId: string): Observable<T> {
    return this.http.get<T>(`${this.evaluationsUrl(runId)}/analysis`);
  }
  closeCategorizationAnalysis<T = Json>(runId: string): Observable<T> {
    return this.http.post<T>(`${this.evaluationsUrl(runId)}/close`, {});
  }
  reopenCategorizationAnalysis<T = Json>(runId: string, reason: string): Observable<T> {
    return this.http.post<T>(`${this.evaluationsUrl(runId)}/reopen`, { reason });
  }
  decideCategorizationRows<T = Json>(runId: string, body: Json): Observable<T> {
    return this.http.post<T>(`${this.evaluationsUrl(runId)}/decisions/bulk`, body);
  }
  startCategorizationBulkByFilter<T = Json>(runId: string, body: Json): Observable<T> {
    return this.http.post<T>(`${this.evaluationsUrl(runId)}/bulk-by-filter`, body);
  }
  startCategorizationDecisionByFilter<T = Json>(runId: string, body: Json): Observable<T> {
    return this.http.post<T>(`${this.evaluationsUrl(runId)}/decisions/bulk-by-filter`, body);
  }
  getCategorizationBulkJob<T = Json>(runId: string, jobId: string): Observable<T> {
    return this.http.get<T>(`${this.evaluationsUrl(runId)}/bulk-jobs/${enc(jobId)}`);
  }
  getCategorizationEvaluation<T = Json>(runId: string, rowUid: string): Observable<T> {
    return this.http.get<T>(`${this.evaluationsUrl(runId)}/${enc(rowUid)}`);
  }
  patchCategorizationEvaluation<T = Json>(runId: string, rowUid: string, patch: Json): Observable<T> {
    return this.http.patch<T>(`${this.evaluationsUrl(runId)}/${enc(rowUid)}`, patch);
  }
  getCategorizationApplicationProposal<T = Json>(runId: string, rowUid: string): Observable<T> {
    return this.http.get<T>(`${this.evaluationsUrl(runId)}/${enc(rowUid)}/application-proposal`);
  }

  // ---------------- AI chat (execution chat) ----------------
  getChatModels<T = Json>(): Observable<T> {
    return this.http.get<T>(`${this.base}/ai/chat/models`);
  }
  chatWithPersistence<T = Json>(body: Json): Observable<T> {
    return this.http.post<T>(`${this.base}/ai/chat/v2`, body);
  }
  createConversation<T = Json>(body: Json): Observable<T> {
    return this.http.post<T>(`${this.base}/ai/chat/conversations`, body);
  }
  listConversations<T = Json>(params: { run_id?: string | null; limit?: number; offset?: number } = {}): Observable<T> {
    return this.http.get<T>(`${this.base}/ai/chat/conversations`, { params: toParams(params) });
  }
  getConversation<T = Json>(id: string): Observable<T> {
    return this.http.get<T>(`${this.base}/ai/chat/conversations/${enc(id)}`);
  }
  deleteConversation(id: string): Observable<void> {
    return this.http.delete<void>(`${this.base}/ai/chat/conversations/${enc(id)}`);
  }
  deleteAllConversations(): Observable<void> {
    return this.http.delete<void>(`${this.base}/ai/chat/conversations`);
  }
  getChatAuditEvidence<T = Json>(
    conversationId: string,
    messageId: string,
    params: { proof_index?: number; offset?: number; links_offset?: number } = {},
  ): Observable<T> {
    return this.http.get<T>(
      `${this.base}/ai/chat/conversations/${enc(conversationId)}/messages/${enc(messageId)}/audit-evidence`,
      { params: toParams(params) },
    );
  }
  generateSql(body: {
    business_spec: string;
    sources: Json[];
    identity_columns: string[];
    control_id: string;
  }): Observable<{ sql_query: string; sql_ref: string; generated_at: string }> {
    return this.http.post<{ sql_query: string; sql_ref: string; generated_at: string }>(
      `${this.base}/ai/sql-gen`,
      body,
    );
  }

  // ---------------- Global assistant ----------------
  private readonly assistant = `${this.base}/ai/assistant`;
  getAssistantCapabilities<T = Json>(): Observable<T> {
    return this.http.get<T>(`${this.assistant}/capabilities`);
  }
  searchAssistantControls(query: string, limit = 20): Observable<ControlSummary[]> {
    return this.http.get<ControlSummary[]>(`${this.assistant}/controls`, { params: toParams({ query, limit }) });
  }
  getAssistantControl<T = Json>(id: string, version: string): Observable<T> {
    return this.http.get<T>(`${this.assistant}/controls/${enc(id)}/versions/${enc(version)}`);
  }
  listAssistantInputs<T = Json>(limit = 50, offset = 0): Observable<T[]> {
    return this.http.get<T[]>(`${this.assistant}/inputs`, { params: toParams({ limit, offset }) });
  }
  createAssistantConversation<T = Json>(): Observable<T> {
    return this.http.post<T>(`${this.assistant}/conversations`, {});
  }
  listAssistantConversations<T = Json>(limit = 20, offset = 0): Observable<T> {
    return this.http.get<T>(`${this.assistant}/conversations`, { params: toParams({ limit, offset }) });
  }
  getAssistantConversation<T = Json>(id: string): Observable<T> {
    return this.http.get<T>(`${this.assistant}/conversations/${enc(id)}`);
  }
  acknowledgeAssistantChat<T = Json>(id: string): Observable<T> {
    return this.http.post<T>(`${this.assistant}/conversations/${enc(id)}/acknowledgement`, {
      notice_version: 'chat-paid-v1',
      acknowledged: true,
    });
  }
  sendAssistantMessage<T = Json>(conversationId: string, body: Json): Observable<T> {
    return this.http.post<T>(`${this.assistant}/conversations/${enc(conversationId)}/messages`, body);
  }
  getAssistantTurn<T = Json>(conversationId: string, requestId: string): Observable<T> {
    return this.http.get<T>(`${this.assistant}/conversations/${enc(conversationId)}/turns/${enc(requestId)}`);
  }
  createAssistantOperation<T = Json>(body: Json): Observable<T> {
    return this.http.post<T>(`${this.assistant}/operations`, body);
  }
  listAssistantOperations<T = Json>(conversationId: string, limit = 20, offset = 0): Observable<T[]> {
    return this.http.get<T[]>(`${this.assistant}/operations`, {
      params: toParams({ conversation_id: conversationId, limit, offset }),
    });
  }
  getAssistantOperation<T = Json>(id: string): Observable<T> {
    return this.http.get<T>(`${this.assistant}/operations/${enc(id)}`);
  }
  selectAssistantSources<T = Json>(id: string, body: Json): Observable<T> {
    return this.http.put<T>(`${this.assistant}/operations/${enc(id)}/sources`, body);
  }
  prepareAssistantOperation<T = Json>(id: string, revision: number): Observable<T> {
    return this.http.post<T>(`${this.assistant}/operations/${enc(id)}/prepare`, { revision });
  }
  confirmAssistantOperation<T = Json>(id: string, body: Json): Observable<T> {
    return this.http.post<T>(`${this.assistant}/operations/${enc(id)}/confirm`, body);
  }
  getAssistantOperationStatus<T = Json>(id: string): Observable<T> {
    return this.http.get<T>(`${this.assistant}/operations/${enc(id)}/status`);
  }
  getAssistantExecutionSummary<T = Json>(id: string): Observable<T> {
    return this.http.get<T>(`${this.assistant}/operations/${enc(id)}/summary`);
  }

  // ---------------- User profiles (admin) ----------------
  listUserProfiles(): Observable<UserProfileRecord[]> {
    return this.http.get<UserProfileRecord[]>(`${this.base}/admin/user-profiles`);
  }
  grantUserProfile(email: string, profile: UserProfileKind): Observable<UserProfileRecord> {
    return this.http.put<UserProfileRecord>(`${this.base}/admin/user-profiles`, { email, profile });
  }
  revokeUserProfile(id: number | string): Observable<void> {
    return this.http.delete<void>(`${this.base}/admin/user-profiles/${enc(String(id))}`);
  }
}

/** Triggers a browser download for a blob response. */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
