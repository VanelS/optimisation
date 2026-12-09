import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { Json, MeResponse } from '../core/models';
import { environment } from '../environments/environment';

/** GET /session (200 active, 401 absent | locked | revoked | expired). */
export interface SessionStatusResponse {
  status: string;
  user?: MeResponse | null;
  idle_expires_at?: string | null;
  absolute_expires_at?: string | null;
}

/** Row of GET /session/drafts. */
export interface DraftSummary {
  draft_id: string;
  draft_type: string;
  schema_version: number;
  label?: string | null;
  created_at: string;
  updated_at: string;
  expires_at: string;
}

/** Server-encrypted draft (POST /session/drafts/encrypt, GET /session/drafts/{id}). Opaque to the front. */
export interface DraftEnvelope extends DraftSummary {
  key_version: string;
  nonce: string;
  ciphertext: string;
  aad: string;
}

export interface DraftEncryptRequest {
  draft_type: string;
  schema_version: number;
  label?: string | null;
  payload: unknown;
}

/** Session and draft endpoints (hermes_back/app/api/session.py). CSRF is added by the credentials interceptor. */
@Injectable({ providedIn: 'root' })
export class SessionApi {
  private readonly http = inject(HttpClient);
  private readonly base = `${environment.apiUrl}/session`;

  status(): Observable<SessionStatusResponse> {
    return this.http.get<SessionStatusResponse>(this.base);
  }
  refresh(): Observable<SessionStatusResponse> {
    return this.http.post<SessionStatusResponse>(`${this.base}/refresh`, {});
  }
  lock(): Observable<{ status: string }> {
    return this.http.post<{ status: string }>(`${this.base}/lock`, {});
  }
  encryptDraft(body: DraftEncryptRequest): Observable<DraftEnvelope> {
    return this.http.post<DraftEnvelope>(`${this.base}/drafts/encrypt`, body);
  }
  decryptDraft(envelope: DraftEnvelope): Observable<{ payload: Json }> {
    return this.http.post<{ payload: Json }>(`${this.base}/drafts/decrypt`, { envelope });
  }
  listDrafts(): Observable<{ drafts: DraftSummary[] }> {
    return this.http.get<{ drafts: DraftSummary[] }>(`${this.base}/drafts`);
  }
  getDraft(id: string): Observable<DraftEnvelope> {
    return this.http.get<DraftEnvelope>(`${this.base}/drafts/${encodeURIComponent(id)}`);
  }
  deleteDraft(id: string): Observable<{ status: string }> {
    return this.http.delete<{ status: string }>(`${this.base}/drafts/${encodeURIComponent(id)}`);
  }
  deleteDraftsByType(type: string): Observable<{ status: string }> {
    return this.http.delete<{ status: string }>(
      `${this.base}/drafts/by-type/${encodeURIComponent(type)}`,
    );
  }
}
