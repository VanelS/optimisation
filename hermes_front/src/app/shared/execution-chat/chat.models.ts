/** Mirrors hermes_back/app/schemas/ai.py (persisted execution chat). */

export interface ChatModel {
  key: string;
  label: string;
}

export interface ChatModelsResponse {
  models: ChatModel[];
  default_model: string;
}

export interface ChatArtifact {
  name: string;
  size: number;
  media_type: 'docx' | 'pdf' | 'pptx' | 'xlsx' | 'csv';
}

export interface ChatMessageRead {
  id: string;
  conversation_id: string;
  sequence: number;
  role: 'user' | 'assistant';
  content: string;
  model?: string | null;
  created_at: string;
  artifacts: ChatArtifact[];
  audit_details?: Record<string, unknown> | null;
  audit_evidence_unavailable?: boolean | null;
}

export interface ChatConversationSummary {
  id: string;
  run_id: string;
  control_id: string | null;
  title: string;
  model: string;
  created_at: string;
  updated_at: string;
  message_count: number;
  preview: string;
  assistant_version?: string | null;
  can_send: boolean;
  can_send_reason?: string | null;
}

export interface ChatConversationDetail {
  id: string;
  run_id: string;
  control_id: string | null;
  title: string;
  model: string;
  created_at: string;
  updated_at: string;
  messages: ChatMessageRead[];
  assistant_version?: string | null;
  source_run_id?: string | null;
  can_send: boolean;
  can_send_reason?: string | null;
}

export interface ChatConversationList {
  items: ChatConversationSummary[];
  total: number;
  limit: number;
  offset: number;
}

export type ChatMode = 'contextuel' | 'audit';

export interface ChatResponseV2 {
  conversation_id: string;
  answer: string;
  model: string;
  user_message: ChatMessageRead;
  assistant_message: ChatMessageRead;
  artifacts: ChatArtifact[];
  can_send: boolean;
  can_send_reason?: string | null;
}

/**
 * GET /ai/chat/conversations/{id}/messages/{messageId}/audit-evidence. The route is listed in
 * FRONTEND.md 9.2.8 but was not found in hermes_back: this shape is the front's contract
 * (one proof of the message's `audit_details.preuves`, evaluations and links paginated).
 */
export interface ChatAuditEvidence {
  message_id: string;
  proof_index: number;
  proof_count: number;
  proof: { id: string; execution_id: string; publication: string; scope: string; tool: string };
  facts: Record<string, string | number | boolean | null>;
  evaluations: Record<string, unknown>[];
  evaluations_total: number;
  offset: number;
  limit: number;
  links: Record<string, unknown>[];
  links_total: number;
  links_offset: number;
}

export type HistoryPeriod = 'TODAY' | 'YESTERDAY' | 'LAST_7_DAYS' | 'OLDER';
const PERIODS: HistoryPeriod[] = ['TODAY', 'YESTERDAY', 'LAST_7_DAYS', 'OLDER'];

/** Groups conversations by local calendar day of `updated_at`, most recent first. */
export function groupByPeriod<T extends { updated_at: string }>(
  items: readonly T[],
  now: Date = new Date(),
): { period: HistoryPeriod; items: T[] }[] {
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const day = 86_400_000;
  const periodOf = (iso: string): HistoryPeriod => {
    const t = new Date(iso).getTime();
    if (Number.isNaN(t) || t < startOfToday - 6 * day) return 'OLDER';
    if (t >= startOfToday) return 'TODAY';
    return t >= startOfToday - day ? 'YESTERDAY' : 'LAST_7_DAYS';
  };
  const time = (iso: string) => new Date(iso).getTime() || 0;
  const sorted = [...items].sort((a, b) => time(b.updated_at) - time(a.updated_at));
  return PERIODS.map((period) => ({ period, items: sorted.filter((i) => periodOf(i.updated_at) === period) })).filter(
    (g) => g.items.length > 0,
  );
}
