import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { environment } from '../../environments/environment';

export interface AdminControl {
  control_id: string;
  label: string;
  champion: string | null;
  enabled: boolean;
}
export interface AdminModel {
  key: string;
  label: string;
  /** Technical ID sent to the gateway: shown to administrators only. */
  model_id: string;
  /** True: wired by the server environment, cannot be removed here. */
  builtin: boolean;
  /** False: no gateway ID on the server, the model cannot answer even when enabled. */
  configured: boolean;
  enabled: boolean;
}
export interface ModelsState {
  models: AdminModel[];
  default_model: string;
}
export interface SpendRow {
  day: string;
  model: string;
  calls: number;
  tokens_in: number;
  tokens_out: number;
  cost_eur: number;
}
export interface RunningExecution {
  run_id: string;
  control_id: string;
  launched_by_name: string | null;
  started_at: string | null;
  current_node: string | null;
  last_heartbeat_at: string | null;
  is_stalled: boolean;
}
export interface AdminSchedule {
  control_id: string;
  frequency: string;
  active: boolean;
  default_owner_name?: string | null;
  updated_at?: string | null;
  updated_by?: string | null;
}
export interface AdminLog {
  email: string;
  action: string;
  action_start_time: string | null;
  duration_ms: number | null;
  description: string | null;
}
export type PromotionRole = 'controller' | 'manager' | 'admin';
/** Roles that may make a version the champion, and the last changes of that setting (oldest first). */
export interface PromotionRights {
  roles: PromotionRole[];
  changes: { at: string; by: string; roles: PromotionRole[] }[];
}
export type LlmMode = 'disabled' | 'gateway' | 'openai_compatible';
export interface AdminOverview extends ModelsState {
  controls: AdminControl[];
  promotion?: PromotionRights | null;
  /** Read-only: set by the server environment at start-up. */
  switches: Record<string, boolean>;
  llm_mode: LlmMode;
  llm_environment: string;
  pipeline_model: string;
  budget_per_run_eur: number;
  budget_per_day_eur: number;
  spent_today_eur: number;
  spend: SpendRow[];
  running: RunningExecution[];
  schedules: AdminSchedule[];
  /** null: no allow-list file, SSO roles apply. */
  admins: string[] | null;
  logs: AdminLog[];
}
export interface AvailableModels {
  /** `server`: read from the model server; `known`: models the application knows of. */
  source: 'server' | 'known';
  models: { model_id: string; label: string }[];
}
export interface GatewayHealth {
  mode: LlmMode;
  ok: boolean;
  detail?: string | null;
  latency_ms: number;
}

/** Admin console endpoints (`hermes_back/app/api/admin.py`). */
@Injectable({ providedIn: 'root' })
export class AdminConsoleApi {
  private readonly http = inject(HttpClient);
  private readonly base = `${environment.apiUrl}/admin`;

  overview(): Observable<AdminOverview> {
    return this.http.get<AdminOverview>(`${this.base}/overview`);
  }
  setControlEnabled(controlId: string, enabled: boolean): Observable<AdminControl> {
    return this.http.put<AdminControl>(`${this.base}/controls/${encodeURIComponent(controlId)}`, { enabled });
  }
  /** `admin` must stay in the list: the server refuses (422) a setting that would lock administrators out. */
  setPromotionRoles(roles: PromotionRole[]): Observable<PromotionRights> {
    return this.http.put<PromotionRights>(`${this.base}/promotion-roles`, { roles });
  }
  setModels(enabled: string[], defaultModel: string): Observable<ModelsState> {
    return this.http.put<ModelsState>(`${this.base}/models`, { enabled, default_model: defaultModel });
  }
  addModel(label: string, modelId: string): Observable<ModelsState> {
    return this.http.post<ModelsState>(`${this.base}/models`, { label, model_id: modelId });
  }
  availableModels(): Observable<AvailableModels> {
    return this.http.get<AvailableModels>(`${this.base}/models/available`);
  }
  deleteModel(key: string): Observable<ModelsState> {
    return this.http.delete<ModelsState>(`${this.base}/models/${encodeURIComponent(key)}`);
  }
  gatewayHealth(): Observable<GatewayHealth> {
    return this.http.get<GatewayHealth>(`${this.base}/gateway-health`);
  }
}
