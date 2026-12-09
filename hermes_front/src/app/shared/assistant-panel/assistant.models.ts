/** Mirrors hermes_back/app/schemas/assistant_api.py (public assistant contracts). */

export interface AssistantIssue {
  code: string;
  message: string;
  source?: string | null;
  recovery: string;
}

export interface AssistantCapabilities {
  enabled: boolean;
  csrf_cookie_name: string;
  can_read: boolean;
  can_prepare: boolean;
  can_confirm: boolean;
  can_chat: boolean;
  chat_notice_version: 'chat-paid-v1';
  chat_notice: string;
  chat_requires_acknowledgement: boolean;
  artifact_generation: string[];
  models: string[];
  limits: Record<string, number>;
  business_ai_calls: 0;
}

export interface AssistantControlSummary {
  control_id: string;
  label: string;
  champion: string | null;
  versions: string[];
  source_names: string[];
}

export interface AssistantSourceRequirement {
  name: string;
  mode: string;
  required: boolean;
  sheet: string | null;
}

export interface AssistantExpectedExport {
  kind: string;
  format: string;
}

export interface AssistantControlDetail {
  control_id: string;
  version: string;
  label: string;
  definition_sha: string;
  sources: AssistantSourceRequirement[];
  blockers: AssistantIssue[];
  warnings: AssistantIssue[];
  expected_exports: AssistantExpectedExport[];
}

export interface AssistantInputEntry {
  ref: string;
  name: string;
  size: number;
  modified_at: string;
}

export interface AssistantMessage {
  id: string;
  sequence: number;
  role: string;
  content: string;
  created_at: string;
}

export interface AssistantConversation {
  id: string;
  mode: 'assistant';
  title: string;
  created_at: string;
  updated_at: string;
  messages: AssistantMessage[];
  can_chat: boolean;
  chat_acknowledged: boolean;
}

export interface AssistantConversationList {
  items: AssistantConversation[];
  total: number;
  limit: number;
  offset: number;
}

export interface AssistantPreparation {
  fingerprint: string;
  definition_sha: string;
  transformation_sha: string;
  template_sha?: string | null;
  source_sha: Record<string, string>;
  row_counts: Record<string, number>;
  expected_exports: AssistantExpectedExport[];
  warnings: AssistantIssue[];
  business_ai_calls: 0;
  business_ai_cost_eur: 0;
}

export type OperationState = 'draft' | 'prepared' | 'submitted' | 'expired';

export interface AssistantOperation {
  id: string;
  conversation_id: string;
  control_id: string;
  version: string;
  control_date: string | null;
  revision: number;
  state: OperationState;
  sources: Record<string, string>;
  preparation: AssistantPreparation | null;
  expires_at: string | null;
  run_id: string | null;
  created_at: string;
  updated_at: string;
  can_confirm: boolean;
}

export interface AssistantPreparationResult {
  operation: AssistantOperation;
  ready: boolean;
  blockers: AssistantIssue[];
  warnings: AssistantIssue[];
  expected_exports: AssistantExpectedExport[];
  business_ai_calls: 0;
  business_ai_cost_eur: 0;
}

export interface AssistantConfirmation {
  operation: AssistantOperation;
  status: 'submitted';
  replayed: boolean;
}

export interface AssistantOperationStatus {
  operation: AssistantOperation;
  run_status: 'queued' | 'running' | 'succeeded' | 'failed' | null;
  is_terminal: boolean;
  error_code: string | null;
}

export interface AssistantExecutionSummary extends AssistantOperationStatus {
  status_counts: Record<string, number>;
  n_rows: number | null;
  n_new_ko: number | null;
  links: Record<string, string>;
  business_ai_calls: 0;
}

export interface AssistantErrorDetail {
  code: string;
  message: string;
  blockers: AssistantIssue[];
  warnings: AssistantIssue[];
  recovery: string;
}

export interface AssistantTurn {
  request_id: string;
  conversation_id: string;
  state: 'pending' | 'completed' | 'ambiguous';
  replayed: boolean;
  messages: AssistantMessage[];
  actions: { tool: string; result: unknown; id?: string | null; state?: 'attempting' | 'completed' | 'failed' | null }[];
  usage: Record<string, number | null>;
  error: AssistantErrorDetail | null;
  diagnostic: { phase: string; provider_outcome: string; error_code: string | null; protocol: string; requires_review: boolean } | null;
  sequence: number;
}

// ---------- sessionStorage (FRONTEND.md 6.7) ----------

export const turnKey = (conversationId: string) => `hermes-assistant-turn:${conversationId}`;
export const confirmKey = (operationId: string, revision: number, fingerprint: string) =>
  `hermes-assistant-confirm:${operationId}:${revision}:${fingerprint}`;

/** sessionStorage can throw (disabled storage, quota); the assistant still works without it. */
export function readSession(key: string): string | null {
  try {
    return sessionStorage.getItem(key);
  } catch {
    return null;
  }
}
export function writeSession(key: string, value: string | null): void {
  try {
    if (value === null) sessionStorage.removeItem(key);
    else sessionStorage.setItem(key, value);
  } catch {
    // Recovery after reload is best effort only.
  }
}

/**
 * Idempotency key of a confirmation: stable for one (operation, revision, preparation), so a
 * retry after a network error or a reload replays the same submission instead of a second run.
 */
export function confirmationKey(operationId: string, revision: number, fingerprint: string): string {
  const key = confirmKey(operationId, revision, fingerprint);
  const existing = readSession(key);
  if (existing) return existing;
  const created = crypto.randomUUID();
  writeSession(key, created);
  return created;
}

/** `code` of an assistant ErrorDetail (`{ detail: { code, message, recovery } }`), if any. */
export function assistantErrorCode(error: unknown): string | null {
  const detail = (error as { error?: { detail?: unknown } } | null)?.error?.detail;
  return detail && typeof detail === 'object' && typeof (detail as { code?: unknown }).code === 'string'
    ? (detail as { code: string }).code
    : null;
}
