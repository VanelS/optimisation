import { ChatContextSummary } from '../chat-context';
import { ExecutionSummary, Json } from '../models';
import { MOCK_CONTROLS, MOCK_EXECUTIONS } from './fixtures';
import { MockRoute, fail, reply } from './mock-types';

/**
 * Mock routes owned by the assistant area: execution chat (/ai/chat/*), chat context, global
 * assistant (/ai/assistant/*) and rule suggestion. Shared data: ./fixtures.ts (read-only import).
 */

const uuid = () => crypto.randomUUID();
const iso = (msAgo = 0) => new Date(Date.now() - msAgo).toISOString();
const HOUR = 3_600_000;
const DAY = 24 * HOUR;

/** Deterministic 64-hex digest stand-in (refs, sha256, fingerprints). */
function hex64(seed: string): string {
  let h = 2166136261;
  let out = '';
  for (let i = 0; out.length < 64; i++) {
    h ^= seed.charCodeAt(i % seed.length) + i;
    h = Math.imul(h, 16777619) >>> 0;
    out += h.toString(16).padStart(8, '0');
  }
  return out.slice(0, 64);
}

const assistantError = (status: number, code: string, recovery = 'retry_read') =>
  fail(status, { code, message: `assistant.${code}`, blockers: [], warnings: [], recovery });

// =====================================================================================
// Execution chat (/ai/chat/*)
// =====================================================================================

interface ChatMsg {
  id: string;
  conversation_id: string;
  sequence: number;
  role: 'user' | 'assistant';
  content: string;
  model: string | null;
  created_at: string;
  artifacts: never[];
  audit_details: Json | null;
  request_id?: string;
}
interface ChatConv {
  id: string;
  run_id: string;
  control_id: string | null;
  title: string;
  model: string;
  created_at: string;
  updated_at: string;
  messages: ChatMsg[];
  assistant_version: string | null;
  source_run_id: string | null;
  can_send: boolean;
  can_send_reason: string | null;
}

const SS_RUN = '01M7PZE8RK2A';
const MODELS = [
  { key: 'gpt-5.6-sol', label: 'GPT 5.6 Sol' },
  { key: 'claude-sonnet-4.6', label: 'Claude Sonnet 4.6' },
];

function chatAnswer(question: string, context: string, mode: string): string {
  const run = /^# Execution (\S+)/.exec(context)?.[1] ?? 'this run';
  const control = /^- Control: (\S+)/m.exec(context)?.[1];
  if (mode === 'audit') {
    return [
      '### Verified audit trail',
      `Row journey for execution \`${run}\` (facts projected server-side, page 1).`,
      '',
      '1. **Rules — pass 1**: no rule matched, macro missing at entry',
      '2. **Q-1 history**: 1 match, resolution `unique`',
      '3. **AI arbitration**: decision `PNL / FEES`, confidence **0.91** (threshold 0.80)',
      '',
      '[p1: execution=' + run + '; scope=result; tool=row_journey]',
    ].join('\n');
  }
  // The two kinds of proposal the real assistant can add to an answer (see core/assistant-blocks.ts).
  const action = (value: unknown) => `\n<<<HERMES_ACTION>>>\n${JSON.stringify(value)}\n<<<END_HERMES_ACTION>>>`;
  if (/r[èe]gle :|rule:|param[ée]trage|setting/i.test(question)) {
    return (
      'I can propose this change to the settings. It sets the service of section **2F1** to HP and adds a rule for ' +
      'Business unit 3 "Real Assets". Nothing is saved until you review and confirm it.' +
      action({
        type: 'settings',
        operations: [
          { op: 'update', sheet: 'DefaultService_BU_Section', match: { Section: '2F1' }, row: { Service: 'HP', Comment: 'HP - 2F1' } },
          {
            op: 'add',
            sheet: 'DefaultService_BU_Section',
            row: { 'eMatch - Business unit 3 - Full name': 'Real Assets', Service: 'CMF', 'Financing Tick': 'True', Mode: 'CMF/CMFR' },
          },
        ],
      })
    );
  }
  if (/[ée]choue|fails|filtre|filter|montre|show/i.test(question)) {
    return (
      'The rule that fails most is **Unit Manager FDI**. This filter shows the sections of the Manager control where it is KO.' +
      action({ type: 'filter', control: 'manager', status: 'KO', ko_rules: ['unit_mgr'] })
    );
  }
  const onScreen = /^\{"(?:results|settings)".*$/m.exec(context)?.[0];
  if (/section (\S+)/i.test(question) && onScreen) {
    const code = /section (\S+)/i.exec(question)![1];
    return `Section **${code}** is on your screen. From its diagnostic: the failing rules are listed with their actual and expected values, and the service rule shows which settings rule decided.`;
  }
  return [
    '### Summary',
    `For execution \`${run}\`${control ? ` of **${control}**` : ''}, regarding *${question.slice(0, 80)}*:`,
    '',
    '- **3 935** KO lines out of 5 079, concentrated on three rules',
    '- Conformity stands at **18.7 %** of sections',
    '- `unit_mgr_missing` alone explains more than a third of the anomalies',
    '',
    '| Rule | KO | % KO |',
    '|---|---:|---:|',
    '| unit_mgr_missing | 1 412 | 28.9% |',
    '| section_mgr_not_fdi | 964 | 19.7% |',
    '| service_incorrect | 611 | 12.5% |',
    '',
    'Do you want the breakdown **by area** or **by service**?',
  ].join('\n');
}

function message(conv: ChatConv, role: 'user' | 'assistant', content: string, msAgo = 0, extra: Partial<ChatMsg> = {}): ChatMsg {
  return {
    id: uuid(),
    conversation_id: conv.id,
    sequence: conv.messages.length + 1,
    role,
    content,
    model: role === 'assistant' ? conv.model : null,
    created_at: iso(msAgo),
    artifacts: [],
    audit_details: null,
    ...extra,
  };
}

function seedConversation(runId: string, controlId: string | null, title: string, msAgo: number, turns: [string, string][]): ChatConv {
  const conv: ChatConv = {
    id: uuid(),
    run_id: runId,
    control_id: controlId,
    title,
    model: 'gpt-5.6-sol',
    created_at: iso(msAgo + 5 * 60_000),
    updated_at: iso(msAgo),
    messages: [],
    assistant_version: controlId === 'section_setting' ? '1' : null,
    source_run_id: controlId === 'section_setting' ? runId : null,
    can_send: true,
    can_send_reason: null,
  };
  turns.forEach(([q, a], i) => {
    const at = msAgo + (turns.length - i) * 60_000;
    conv.messages.push(message(conv, 'user', q, at));
    conv.messages.push(message(conv, 'assistant', a, at - 20_000));
  });
  return conv;
}

const chatConversations: ChatConv[] = [
  seedConversation(SS_RUN, 'section_setting', 'Which rules drive the KO volume?', 2 * HOUR, [
    ['Which rules drive the KO volume?', chatAnswer('Which rules drive the KO volume?', `# Execution ${SS_RUN}\n- Control: section_setting`, 'contextuel')],
  ]),
  seedConversation(SS_RUN, 'section_setting', 'Sections without unit manager in Paris', DAY + 3 * HOUR, [
    ['List sections without unit manager in Paris', 'Of the **412** sections in Paris, **37** have no unit manager:\n\n- `SEC-P-0142` (HP)\n- `SEC-P-0187` (CMF)\n- `SEC-P-0203` (PnL-BS-EQ)\n\nThe full list is available in the Excel export.'],
  ]),
  seedConversation(SS_RUN, 'section_setting', 'Compare with the October run', 4 * DAY, [
    ['How does this compare with October?', 'KO volume is **stable** (3 935 vs 3 935) but pending sections dropped from **527** to **235**.'],
  ]),
  seedConversation(SS_RUN, 'section_setting', 'Financing tick anomalies', 12 * DAY, [
    ['Explain financing tick anomalies', 'The rule `financing_tick_inconsistent` is **under observation**: it flags sections whose financing tick contradicts the service.'],
  ]),
];

function summaryOf(c: ChatConv): Json {
  const last = c.messages[c.messages.length - 1];
  const { messages: _m, source_run_id: _s, ...rest } = c;
  return { ...rest, message_count: c.messages.length, preview: last ? last.content.slice(0, 120) : '' };
}

function auditDetails(runId: string): Json {
  return {
    version: 'audit-chat-evidence@1',
    preuves: [1, 2].map((n) => ({ id: `p${n}`, execution_id: runId, publication: hex64(runId + n).slice(0, 16), scope: 'result', tool: 'row_journey' })),
  };
}

// ---- Fallback data for endpoints owned by other areas (their files are registered first) ----

const SS_RULES = [
  ['unit_mgr_missing', 1412],
  ['section_mgr_not_fdi', 964],
  ['service_incorrect', 611],
  ['books_incoherent', 402],
  ['unit_mgr_on_hp', 318],
  ['service_incorrect_deactivated', 228],
] as const;

function rulesSummary(e: ExecutionSummary): Json[] {
  const total = e.n_rows ?? 0;
  const rules = e.control_id === 'section_setting' ? SS_RULES : ([['amount_threshold', 76], ['missing_counterparty', 31], ['duplicate_entry', 12]] as const);
  return rules.map(([rule_name, n_ko]) => {
    const ko = Math.min(n_ko, total);
    return { rule_name, n_ok: total - ko, n_ko: ko, n_total: total, pct_ko: total ? Math.round((ko / total) * 1000) / 10 : 0 };
  });
}

function chatContext(e: ExecutionSummary): ChatContextSummary {
  const n_ok = e.n_ok ?? 0;
  const n_ko = e.n_ko ?? 0;
  const n_pending = e.n_pending ?? 0;
  const total = n_ok + n_ko + n_pending;
  const areas = ['Paris', 'London', 'New York', 'Hong Kong'];
  const services = ['HP', 'CMF', 'CMFR', 'PnL-BS-EQ'];
  const managers = ['H. Tanaka', 'L. Bernard', 'M. Petit', 'N. Benali'];
  const share = [0.42, 0.27, 0.19, 0.12];
  return {
    kpi: { total_sections: total, n_ok, n_ko, n_pending, conformity_pct: total ? Math.round((n_ok / total) * 1000) / 10 : 100 },
    by_area: areas.map((area, i) => {
      const t = Math.round(total * share[i]);
      const ko = Math.round(n_ko * share[i]);
      const pending = Math.round(n_pending * share[i]);
      return { area, total: t, n_ko: ko, n_ok: t - ko - pending, n_pending: pending };
    }),
    by_service: services.map((service, i) => ({ service, total: Math.round(total * share[i]), n_ko: Math.round(n_ko * share[i]) })),
    by_unit_manager: managers.map((manager, i) => ({ manager, total: Math.round(total * share[i]), n_ko: Math.round(n_ko * share[i]) })),
    by_rule: SS_RULES.map(([rule, ko]) => ({ rule, n_ko: ko, pct_ko: total ? Math.round((ko / total) * 1000) / 10 : 0 })),
    sections_compact: Array.from({ length: 40 }, (_, i) => {
      const status = i % 5 === 0 ? 'OK' : i % 7 === 0 ? 'PENDING' : 'KO';
      return {
        code: `SEC-${areas[i % 4].slice(0, 1)}-${String(100 + i * 7).padStart(4, '0')}`,
        status,
        n_ko: status === 'KO' ? 1 + (i % 3) : 0,
        n_pending: status === 'PENDING' ? 1 : 0,
        area: areas[i % 4],
        service: services[i % 4],
        unit_mgr: managers[(i + 1) % 4],
        section_mgr: managers[(i + 2) % 4],
        ko_rules: status === 'KO' ? SS_RULES.slice(0, 1 + (i % 3)).map(([r]) => r) : [],
      };
    }),
    sections_total: total,
    sections_truncated: total > 40,
  };
}

function versionDefinition(controlId: string, version: string): Json {
  const control = MOCK_CONTROLS.find((c) => c.control_id === controlId);
  return {
    control_id: controlId,
    label: control?.label ?? controlId,
    version,
    data_ingestion: { sources: Object.fromEntries((control?.source_names ?? []).map((s) => [s, { mode: 'xlsx', sheet: null }])) },
    data_transformation: { engine: 'none', params: {} },
    process_control: {
      identity_columns: ['section_code'],
      default_status: 'ok',
      rules: SS_RULES.slice(0, 3).map(([name]) => ({ name, status: 'ko', enabled: true, all_of: [{ column: name, op: 'eq', value: true }] })),
    },
    action: { action: true },
  };
}

// =====================================================================================
// Global assistant (/ai/assistant/*)
// =====================================================================================

interface AMessage {
  id: string;
  sequence: number;
  role: string;
  content: string;
  created_at: string;
}
interface AConv {
  id: string;
  mode: 'assistant';
  title: string;
  created_at: string;
  updated_at: string;
  messages: AMessage[];
  acknowledged: boolean;
}
interface ATurn {
  request_id: string;
  conversation_id: string;
  content: string;
  polls: number;
  state: 'pending' | 'completed';
  messages: AMessage[];
}
interface AOperation {
  id: string;
  conversation_id: string;
  control_id: string;
  version: string;
  control_date: string | null;
  revision: number;
  state: 'draft' | 'prepared' | 'submitted' | 'expired';
  sources: Record<string, string>;
  preparation: Json | null;
  expires_at: string | null;
  run_id: string | null;
  created_at: string;
  updated_at: string;
  can_confirm: boolean;
  key?: string;
  statusPolls: number;
}

const AUDITED = new Set(['manual_entries_categorization', 'section_parameterization']);

const inputs = [
  ['synthese_od_2026-11.xlsx', 18_442_311, 2 * HOUR],
  ['mapping_categorization_v12.xlsx', 1_204_877, 26 * HOUR],
  ['bm_export_2026-11.xlsx', 3_871_002, 3 * DAY],
  ['matisse_sections_2026-11.csv', 942_118, 3 * DAY],
  ['perimeters_2026-11.xlsx', 611_420, 6 * DAY],
  ['rpg_fdi_2026-10.xlsx', 2_310_555, 34 * DAY],
].map(([name, size, ago]) => ({ ref: hex64(String(name)), name: String(name), size: Number(size), modified_at: iso(Number(ago)) }));

const aConversations: AConv[] = [
  {
    id: uuid(),
    mode: 'assistant',
    title: 'Run ME-001 for November',
    created_at: iso(DAY + HOUR),
    updated_at: iso(DAY),
    acknowledged: true,
    messages: [],
  },
];
aConversations[0].messages = [
  { id: uuid(), sequence: 1, role: 'user', content: 'Which files do I need to run ME-001 for November?', created_at: iso(DAY + HOUR) },
  {
    id: uuid(),
    sequence: 2,
    role: 'assistant',
    content:
      'Control **manual_entries_categorization** (`v004`) needs two sources:\n\n| Source | Required |\n|---|---|\n| `synthese_od` | yes |\n| `mapping_categorization` | yes |\n\nOpen **Run a control** to select them, prepare and confirm.',
    created_at: iso(DAY + HOUR - 30_000),
  },
];
const aTurns = new Map<string, ATurn>();
const aOperations: AOperation[] = [];

function convRead(c: AConv, withMessages: boolean): Json {
  return {
    id: c.id,
    mode: 'assistant',
    title: c.title,
    created_at: c.created_at,
    updated_at: c.updated_at,
    messages: withMessages ? c.messages : [],
    can_chat: c.acknowledged,
    chat_acknowledged: c.acknowledged,
  };
}

function turnRead(t: ATurn): Json {
  return {
    request_id: t.request_id,
    conversation_id: t.conversation_id,
    state: t.state,
    replayed: false,
    messages: t.messages,
    actions: t.state === 'completed' ? [{ tool: 'search_controls', result: { count: 3 }, id: 'a1', state: 'completed' }] : [],
    usage: { provider_calls: t.state === 'completed' ? 1 : 0, tool_calls: t.state === 'completed' ? 1 : 0, input_tokens_estimated: 812, output_tokens_limit: 1200, duration_ms: 2400 },
    error: null,
    diagnostic: null,
    sequence: t.messages.length,
  };
}

function controlDetail(controlId: string, version: string): Json | null {
  const c = MOCK_CONTROLS.find((x) => x.control_id === controlId);
  if (!c || !c.versions.includes(version)) return null;
  const blockers =
    controlId === 'section_setting'
      ? [{ code: 'unverified_specialized_pipeline', message: 'assistant.unverified_specialized_pipeline', source: null, recovery: 'review_selection' }]
      : controlId === 'od_data_generation'
        ? [{ code: 'unverified_business_exports', message: 'assistant.unverified_business_exports', source: null, recovery: 'review_selection' }]
        : [];
  const warnings =
    controlId === 'manual_entries_categorization'
      ? [{ code: 'degraded_structure_guards', message: 'assistant.degraded_structure_guards', source: 'mapping_categorization', recovery: 'review_selection' }]
      : [];
  return {
    control_id: c.control_id,
    version,
    label: c.label,
    definition_sha: hex64(`${controlId}@${version}`),
    sources: c.source_names.map((name) => ({ name, mode: name.includes('csv') ? 'csv' : 'xlsx', required: true, sheet: null })),
    blockers,
    warnings,
    expected_exports: [
      { kind: 'ingestion', format: 'parquet' },
      { kind: 'transformation', format: 'parquet' },
      { kind: 'processed', format: 'parquet' },
      { kind: 'processed', format: 'xlsx' },
    ],
  };
}

function opRead(op: AOperation): Json {
  const { key: _k, statusPolls: _p, ...rest } = op;
  return { ...rest };
}

function findOp(id: string): AOperation | undefined {
  return aOperations.find((o) => o.id === id);
}

function runStatus(op: AOperation): 'queued' | 'running' | 'succeeded' | null {
  if (!op.run_id) return null;
  if (op.statusPolls <= 1) return 'queued';
  return op.statusPolls <= 3 ? 'running' : 'succeeded';
}

function opStatus(op: AOperation): Json {
  const run_status = runStatus(op);
  return { operation: opRead(op), run_status, is_terminal: run_status === 'succeeded', error_code: null };
}

// =====================================================================================
// Rule suggestion (/controls/{id}/suggest-rules)
// =====================================================================================

const SS_SUGGESTIONS = [
  {
    name: 'SECTION_MANAGER_MISSING',
    status: 'ko',
    enabled: true,
    rationale: 'The procedure (§2.3) requires every active section to have a named section manager.',
    all_of: [{ column: 'section_mgr', op: 'is_null' }],
  },
  {
    name: 'SERVICE_NOT_EXPECTED',
    status: 'ko',
    enabled: true,
    rationale: 'The service derived from the hierarchy must match the service declared in eMatch.',
    none_of: [{ column: 'service_actual', op: 'col_eq', other_column: 'service_expected' }],
  },
  {
    name: 'FINANCING_TICK_INVALID',
    status: 'ko',
    enabled: true,
    rationale: 'Only Y and N are accepted values for the financing tick (annex B).',
    none_of: [{ column: 'financing_tick', op: 'in', value: ['Y', 'N'] }],
  },
  {
    name: 'UNIT_MANAGER_OUTSIDE_FDI',
    status: 'ko',
    enabled: true,
    rationale: 'Unit managers of front-office sections must belong to the FDI population.',
    all_of: [
      { column: 'unit_mgr', op: 'not_null' },
      { column: 'unit_mgr_population', op: 'ne', value: 'FDI' },
    ],
  },
];

const GENERIC_SUGGESTIONS = [
  {
    name: 'AMOUNT_ABOVE_THRESHOLD',
    status: 'ko',
    enabled: true,
    rationale: 'Manual entries above 1,000,000 EUR require a second approval.',
    all_of: [{ column: 'amount_eur', op: 'gt', value: 1000000 }],
  },
  {
    name: 'MISSING_JUSTIFICATION',
    status: 'ko',
    enabled: true,
    rationale: 'Every manual entry must carry a justification text.',
    any_of: [
      { column: 'justification', op: 'is_null' },
      { column: 'justification', op: 'eq', value: '' },
    ],
  },
  {
    name: 'ENTRY_ON_CLOSED_PERIOD',
    status: 'ko',
    enabled: true,
    rationale: 'Entries posted after the closing date of the period are not allowed.',
    all_of: [{ column: 'posting_date', op: 'col_gt', other_column: 'closing_date' }],
  },
];

function suggestRules(controlId: string, form: FormData | null): unknown {
  const question = (form?.get('question') as string | null) ?? null;
  let history: unknown[] = [];
  try {
    history = JSON.parse((form?.get('history') as string | null) ?? '[]');
  } catch {
    return fail(422, 'history must be a JSON array');
  }
  const file = form?.get('file');
  if (file instanceof File && !/\.(pdf|xlsx|xlsm)$/i.test(file.name)) {
    return fail(422, 'Format non supporté. Utilisez .xlsx, .xlsm ou .pdf');
  }
  const base = structuredClone(controlId === 'section_setting' ? SS_SUGGESTIONS : GENERIC_SUGGESTIONS);
  if (!history.length) {
    return {
      analysis:
        '### What I understood\nThe document describes the **monthly review** of the control scope.\n\n' +
        `I propose **${base.length} rules** that are not already defined. Column names were checked against the last successful run.`,
      suggestions: base,
    };
  }
  // Follow-up: tighten the first rule and drop the last one, as a refined answer would.
  const refined = base.slice(0, -1);
  refined[0] = { ...refined[0], rationale: `${refined[0].rationale} (refined: ${question?.slice(0, 60) ?? 'follow-up'})` };
  return {
    analysis: `Updated per your request${question ? `: *${question.slice(0, 80)}*` : ''}.\n\n- kept **${refined.length}** rules\n- removed \`${base[base.length - 1].name}\``,
    suggestions: refined,
  };
}

// =====================================================================================
// Routes
// =====================================================================================

export const assistantMocks: MockRoute[] = [
  // ---------- Execution chat ----------
  { method: 'GET', path: /^\/ai\/chat\/models$/, handle: () => ({ models: MODELS, default_model: 'gpt-5.6-sol' }) },
  {
    method: 'POST',
    path: /^\/ai\/chat\/v2$/,
    handle: ({ body }) => {
      const conv = chatConversations.find((c) => c.id === body?.conversation_id);
      if (!conv) return fail(404, 'Conversation introuvable.');
      if (!String(body.question ?? '').trim()) return fail(422, 'La question ne peut pas être vide.');
      if (!conv.can_send) return fail(403, 'Envoi bloqué : source de la conversation indisponible.');
      const replay = body.request_id && conv.messages.find((m) => m.request_id === body.request_id);
      const user = replay || message(conv, 'user', body.question, 0, { request_id: body.request_id });
      if (!replay) conv.messages.push(user);
      const assistant =
        (replay && conv.messages[conv.messages.indexOf(replay) + 1]) ||
        message(conv, 'assistant', chatAnswer(body.question, String(body.context ?? ''), body.mode), 0, {
          model: body.model,
          audit_details: body.mode === 'audit' ? auditDetails(conv.run_id) : null,
        });
      if (!replay) conv.messages.push(assistant);
      conv.updated_at = assistant.created_at;
      conv.model = body.model;
      if (conv.messages.length === 2) conv.title = String(body.question).slice(0, 80);
      return {
        conversation_id: conv.id,
        answer: assistant.content,
        model: assistant.model,
        user_message: user,
        assistant_message: assistant,
        artifacts: [],
        can_send: conv.can_send,
        can_send_reason: conv.can_send_reason,
      };
    },
  },
  {
    method: 'POST',
    path: /^\/ai\/chat\/conversations$/,
    handle: ({ body }) => {
      if (!body?.run_id) return fail(422, 'run_id is required');
      const conv = seedConversation(body.run_id, body.control_id ?? null, 'New conversation', 0, []);
      conv.model = body.model ?? 'gpt-5.6-sol';
      chatConversations.unshift(conv);
      return reply(201, conv);
    },
  },
  {
    method: 'GET',
    path: /^\/ai\/chat\/conversations$/,
    handle: ({ query }) => {
      const run = query.get('run_id');
      const limit = Number(query.get('limit') ?? 30);
      const offset = Number(query.get('offset') ?? 0);
      const items = chatConversations.filter((c) => !run || c.run_id === run);
      return { items: items.slice(offset, offset + limit).map(summaryOf), total: items.length, limit, offset };
    },
  },
  {
    method: 'DELETE',
    path: /^\/ai\/chat\/conversations$/,
    handle: () => {
      chatConversations.splice(0);
      return reply(204);
    },
  },
  {
    method: 'GET',
    path: /^\/ai\/chat\/conversations\/([^/]+)\/messages\/([^/]+)\/audit-evidence$/,
    handle: ({ params: [id, messageId], query }) => {
      const msg = chatConversations.find((c) => c.id === id)?.messages.find((m) => m.id === messageId);
      if (!msg?.audit_details) return fail(404, 'Preuves indisponibles.');
      const proofs = msg.audit_details['preuves'] as Json[];
      const proofIndex = Math.min(Number(query.get('proof_index') ?? 0), proofs.length - 1);
      const limit = 20;
      const offset = Number(query.get('offset') ?? 0);
      const linksOffset = Number(query.get('links_offset') ?? 0);
      const stages = ['rules_pass1', 'rules_pass2', 'q1', 'ml', 'ai'];
      const evaluations = Array.from({ length: 47 }, (_, i) => ({
        evaluation_id: `ev-${String(i + 1).padStart(3, '0')}`,
        stage: stages[i % stages.length],
        decision: i % 4 === 0 ? 'PNL / FEES' : null,
        confidence: i % 4 === 0 ? 0.91 : null,
        rule_id: i % 5 === 0 ? `R-${100 + i}` : null,
      }));
      const links = Array.from({ length: 12 }, (_, i) => ({ row_uid: hex64(`row${i}`).slice(0, 16), relation: i % 2 ? 'q1_match' : 'source_row', sheet: 'Synthèse OD' }));
      return {
        message_id: messageId,
        proof_index: proofIndex,
        proof_count: proofs.length,
        proof: proofs[proofIndex],
        facts: { row_uid: hex64(`${messageId}${proofIndex}`).slice(0, 16), trace_available: true, evaluation_coverage: 'complete' },
        evaluations: evaluations.slice(offset, offset + limit),
        evaluations_total: evaluations.length,
        offset,
        limit,
        links: links.slice(linksOffset, linksOffset + limit),
        links_total: links.length,
        links_offset: linksOffset,
      };
    },
  },
  {
    method: 'GET',
    path: /^\/ai\/chat\/conversations\/([^/]+)$/,
    handle: ({ params: [id] }) => chatConversations.find((c) => c.id === id) ?? fail(404, 'Conversation introuvable.'),
  },
  {
    method: 'DELETE',
    path: /^\/ai\/chat\/conversations\/([^/]+)$/,
    handle: ({ params: [id] }) => {
      const i = chatConversations.findIndex((c) => c.id === id);
      if (i < 0) return fail(404, 'Conversation introuvable.');
      chatConversations.splice(i, 1);
      return reply(204);
    },
  },
  {
    method: 'GET',
    path: /^\/executions\/([^/]+)\/chat-context$/,
    handle: ({ params: [runId] }) => {
      const e = MOCK_EXECUTIONS.find((x) => x.run_id === runId);
      if (!e || e.control_id !== 'section_setting' || e.status !== 'succeeded') return fail(404, 'Résultats section_setting introuvables pour ce run.');
      return chatContext(e);
    },
  },

  // ---------- Global assistant ----------
  {
    method: 'GET',
    path: /^\/ai\/assistant\/capabilities$/,
    handle: () => ({
      enabled: true,
      csrf_cookie_name: 'hermes_csrf',
      can_read: true,
      can_prepare: true,
      can_confirm: true,
      can_chat: true,
      chat_notice_version: 'chat-paid-v1',
      chat_notice: 'assistant.chat_paid_notice',
      chat_requires_acknowledgement: true,
      artifact_generation: [],
      models: ['gpt-5.6-sol', 'claude-sonnet-4.6'],
      limits: { max_message_chars: 4000, max_history_chars: 24000, max_context_chars: 60000, max_tool_calls: 6, chat_timeout_seconds: 90 },
      business_ai_calls: 0,
    }),
  },
  {
    method: 'GET',
    path: /^\/ai\/assistant\/controls$/,
    handle: ({ query }) => {
      const q = (query.get('query') ?? '').toLowerCase();
      const limit = Number(query.get('limit') ?? 20);
      return MOCK_CONTROLS.filter((c) => !q || c.control_id.includes(q) || c.label.toLowerCase().includes(q))
        .slice(0, limit)
        .map(({ control_id, label, champion, versions, source_names }) => ({ control_id, label, champion, versions, source_names }));
    },
  },
  {
    method: 'GET',
    path: /^\/ai\/assistant\/controls\/([^/]+)\/versions\/([^/]+)$/,
    handle: ({ params: [id, version] }) => controlDetail(id, version) ?? assistantError(404, 'control_not_found'),
  },
  {
    method: 'GET',
    path: /^\/ai\/assistant\/inputs$/,
    handle: ({ query }) => {
      const limit = Number(query.get('limit') ?? 100);
      const offset = Number(query.get('offset') ?? 0);
      return [...inputs].sort((a, b) => b.modified_at.localeCompare(a.modified_at)).slice(offset, offset + limit);
    },
  },
  {
    method: 'POST',
    path: /^\/ai\/assistant\/conversations$/,
    handle: () => {
      const now = iso();
      const c: AConv = { id: uuid(), mode: 'assistant', title: 'New conversation', created_at: now, updated_at: now, messages: [], acknowledged: false };
      aConversations.unshift(c);
      return reply(201, convRead(c, true));
    },
  },
  {
    method: 'GET',
    path: /^\/ai\/assistant\/conversations$/,
    handle: ({ query }) => {
      const limit = Number(query.get('limit') ?? 30);
      const offset = Number(query.get('offset') ?? 0);
      return { items: aConversations.slice(offset, offset + limit).map((c) => convRead(c, false)), total: aConversations.length, limit, offset };
    },
  },
  {
    method: 'DELETE',
    path: /^\/ai\/assistant\/conversations$/,
    handle: () => {
      aConversations.splice(0);
      return reply(204);
    },
  },
  {
    method: 'POST',
    path: /^\/ai\/assistant\/conversations\/([^/]+)\/acknowledgement$/,
    handle: ({ params: [id], body }) => {
      const c = aConversations.find((x) => x.id === id);
      if (!c) return assistantError(404, 'private_object_not_found');
      if (body?.notice_version !== 'chat-paid-v1' || body?.acknowledged !== true) return assistantError(422, 'invalid_arguments', 'review_arguments');
      c.acknowledged = true;
      return convRead(c, false);
    },
  },
  {
    method: 'POST',
    path: /^\/ai\/assistant\/conversations\/([^/]+)\/messages$/,
    handle: ({ params: [id], body }) => {
      const c = aConversations.find((x) => x.id === id);
      if (!c) return assistantError(404, 'private_object_not_found');
      if (!c.acknowledged) return assistantError(403, 'chat_acknowledgement_required', 'acknowledge_chat_notice');
      const content = String(body?.content ?? '').trim();
      if (!content || content.length > 4000 || !body?.request_id) return assistantError(422, 'invalid_arguments', 'review_arguments');
      const existing = aTurns.get(body.request_id);
      if (existing) {
        if (existing.conversation_id !== id || existing.content !== content) return assistantError(409, 'request_id_conflict', 'new_request_id');
        return { ...turnRead(existing), replayed: true };
      }
      if ([...aTurns.values()].some((t) => t.conversation_id === id && t.state === 'pending')) {
        return assistantError(409, 'conversation_busy', 'read_active_turn');
      }
      const user: AMessage = { id: uuid(), sequence: c.messages.length + 1, role: 'user', content, created_at: iso() };
      c.messages.push(user);
      if (c.messages.length === 1) c.title = content.slice(0, 60);
      c.updated_at = user.created_at;
      const turn: ATurn = { request_id: body.request_id, conversation_id: id, content, polls: 0, state: 'pending', messages: [user] };
      aTurns.set(turn.request_id, turn);
      return reply(202, turnRead(turn));
    },
  },
  {
    method: 'GET',
    path: /^\/ai\/assistant\/conversations\/([^/]+)\/turns\/([^/]+)$/,
    handle: ({ params: [id, requestId] }) => {
      const t = aTurns.get(requestId);
      const c = aConversations.find((x) => x.id === id);
      if (!t || !c || t.conversation_id !== id) return assistantError(404, 'private_object_not_found');
      if (t.state === 'pending' && ++t.polls >= 2) {
        const answer: AMessage = {
          id: uuid(),
          sequence: c.messages.length + 1,
          role: 'assistant',
          content:
            `Here is what I found for *${t.content.slice(0, 60)}*:\n\n` +
            '| Control | Champion | Last run |\n|---|---|---|\n' +
            MOCK_CONTROLS.slice(0, 3)
              .map((x) => `| \`${x.control_id}\` | ${x.champion ?? '—'} | ${x.last_execution?.status ?? 'never'} |`)
              .join('\n') +
            '\n\nI cannot launch anything myself: use **Run a control** to prepare and confirm a run.',
          created_at: iso(),
        };
        c.messages.push(answer);
        c.updated_at = answer.created_at;
        t.messages.push(answer);
        t.state = 'completed';
      }
      return turnRead(t);
    },
  },
  { method: 'GET', path: /^\/ai\/assistant\/conversations\/([^/]+)\/artifacts$/, handle: () => [] },
  {
    method: 'GET',
    path: /^\/ai\/assistant\/conversations\/([^/]+)\/artifacts\/([^/]+)\/download$/,
    handle: () => assistantError(404, 'private_object_not_found'),
  },
  {
    method: 'GET',
    path: /^\/ai\/assistant\/conversations\/([^/]+)$/,
    handle: ({ params: [id] }) => {
      const c = aConversations.find((x) => x.id === id);
      return c ? convRead(c, true) : assistantError(404, 'private_object_not_found');
    },
  },
  {
    method: 'DELETE',
    path: /^\/ai\/assistant\/conversations\/([^/]+)$/,
    handle: ({ params: [id] }) => {
      const i = aConversations.findIndex((x) => x.id === id);
      if (i < 0) return assistantError(404, 'private_object_not_found');
      aConversations.splice(i, 1);
      return reply(204);
    },
  },
  {
    method: 'POST',
    path: /^\/ai\/assistant\/operations$/,
    handle: ({ body }) => {
      if (!aConversations.some((c) => c.id === body?.conversation_id)) return assistantError(404, 'private_object_not_found');
      if (!controlDetail(body.control_id, body.version)) return assistantError(404, 'control_not_found');
      const now = iso();
      const op: AOperation = {
        id: uuid(),
        conversation_id: body.conversation_id,
        control_id: body.control_id,
        version: body.version,
        control_date: body.control_date ?? null,
        revision: 1,
        state: 'draft',
        sources: {},
        preparation: null,
        expires_at: null,
        run_id: null,
        created_at: now,
        updated_at: now,
        can_confirm: false,
        statusPolls: 0,
      };
      aOperations.unshift(op);
      return reply(201, opRead(op));
    },
  },
  {
    method: 'GET',
    path: /^\/ai\/assistant\/operations$/,
    handle: ({ query }) => {
      const conv = query.get('conversation_id');
      const limit = Number(query.get('limit') ?? 30);
      const offset = Number(query.get('offset') ?? 0);
      return aOperations.filter((o) => !conv || o.conversation_id === conv).slice(offset, offset + limit).map(opRead);
    },
  },
  {
    method: 'PUT',
    path: /^\/ai\/assistant\/operations\/([^/]+)\/sources$/,
    handle: ({ params: [id], body }) => {
      const op = findOp(id);
      if (!op) return assistantError(404, 'private_object_not_found');
      if (op.revision !== body?.revision || op.state === 'submitted' || op.state === 'expired') return assistantError(409, 'operation_conflict');
      const refs: Record<string, string> = body.refs ?? {};
      const known = MOCK_CONTROLS.find((c) => c.control_id === op.control_id)?.source_names ?? [];
      if (Object.keys(refs).some((k) => !known.includes(k))) return assistantError(422, 'unknown_source', 'review_selection');
      if (Object.values(refs).some((r) => !inputs.some((i) => i.ref === r))) return assistantError(404, 'input_not_found');
      Object.assign(op, { sources: refs, revision: op.revision + 1, state: 'draft', preparation: null, can_confirm: false, updated_at: iso() });
      return opRead(op);
    },
  },
  {
    method: 'POST',
    path: /^\/ai\/assistant\/operations\/([^/]+)\/prepare$/,
    handle: ({ params: [id], body }) => {
      const op = findOp(id);
      if (!op) return assistantError(404, 'private_object_not_found');
      if (op.revision !== body?.revision || op.state === 'submitted' || op.state === 'expired') return assistantError(409, 'operation_conflict');
      const detail = controlDetail(op.control_id, op.version)!;
      if (!Object.keys(op.sources).length) return assistantError(422, 'no_sources_selected', 'review_selection');
      const warnings = detail['warnings'] as Json[];
      const exports = detail['expected_exports'] as Json[];
      const source_sha = Object.fromEntries(Object.entries(op.sources).map(([n, ref]) => [n, hex64(ref + n)]));
      op.preparation = {
        fingerprint: hex64(`${op.id}:${op.revision}:${JSON.stringify(op.sources)}`),
        definition_sha: detail['definition_sha'],
        transformation_sha: hex64('transformation'),
        template_sha: null,
        source_sha,
        row_counts: Object.fromEntries(Object.keys(op.sources).map((n, i) => [n, [45_395, 1_212, 8_771, 640][i % 4]])),
        expected_exports: exports,
        warnings,
        business_ai_calls: 0,
        business_ai_cost_eur: 0,
      };
      Object.assign(op, {
        state: 'prepared',
        revision: op.revision + 1,
        expires_at: iso(-15 * 60_000),
        can_confirm: AUDITED.has(op.control_id),
        updated_at: iso(),
      });
      return { operation: opRead(op), ready: true, blockers: [], warnings, expected_exports: exports, business_ai_calls: 0, business_ai_cost_eur: 0 };
    },
  },
  {
    method: 'POST',
    path: /^\/ai\/assistant\/operations\/([^/]+)\/confirm$/,
    handle: ({ params: [id], body }) => {
      const op = findOp(id);
      if (!op) return assistantError(404, 'private_object_not_found');
      if (op.state === 'submitted' && op.key === body?.key) return reply(202, { operation: opRead(op), status: 'submitted', replayed: true });
      if (!AUDITED.has(op.control_id)) return assistantError(422, 'control_not_audited', 'review_selection');
      if (op.state !== 'prepared' || op.revision !== body?.revision || op.preparation?.['fingerprint'] !== body?.preparation_fingerprint) {
        return assistantError(409, 'operation_conflict');
      }
      Object.assign(op, { state: 'submitted', key: body.key, run_id: `01M9AS${hex64(op.id).slice(0, 6).toUpperCase()}`, can_confirm: false, updated_at: iso() });
      return reply(202, { operation: opRead(op), status: 'submitted', replayed: false });
    },
  },
  {
    method: 'GET',
    path: /^\/ai\/assistant\/operations\/([^/]+)\/status$/,
    handle: ({ params: [id] }) => {
      const op = findOp(id);
      if (!op) return assistantError(404, 'private_object_not_found');
      op.statusPolls++;
      return opStatus(op);
    },
  },
  {
    method: 'GET',
    path: /^\/ai\/assistant\/operations\/([^/]+)\/summary$/,
    handle: ({ params: [id] }) => {
      const op = findOp(id);
      if (!op) return assistantError(404, 'private_object_not_found');
      const done = runStatus(op) === 'succeeded';
      return {
        ...opStatus(op),
        status_counts: done ? { ok: 1658, ko: 412, pending: 73 } : {},
        n_rows: done ? 2143 : null,
        n_new_ko: done ? 37 : null,
        links: op.run_id
          ? { execution: `/api/executions/${op.run_id}`, ...(done ? { rows: `/api/executions/${op.run_id}/rows`, artifacts: `/api/executions/${op.run_id}/artifacts` } : {}) }
          : {},
        business_ai_calls: 0,
      };
    },
  },
  {
    method: 'GET',
    path: /^\/ai\/assistant\/operations\/([^/]+)$/,
    handle: ({ params: [id] }) => {
      const op = findOp(id);
      return op ? opRead(op) : assistantError(404, 'private_object_not_found');
    },
  },

  // ---------- Rule suggestion ----------
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/suggest-rules$/,
    handle: ({ params: [id], body }) => {
      if (!MOCK_CONTROLS.some((c) => c.control_id === id)) return fail(404, `Control '${id}' not found`);
      return suggestRules(id, body instanceof FormData ? body : null);
    },
  },

  // ---------- Fallbacks: only reached when the owning area's mock does not answer ----------
  {
    method: 'GET',
    path: /^\/executions\/([^/]+)$/,
    handle: ({ params: [id] }) => {
      const e = MOCK_EXECUTIONS.find((x) => x.run_id === id);
      return e
        ? { ...e, is_terminal: e.status !== 'running', sends: [], steps: [], is_stalled: false, mlflow_trace_url: null, last_heartbeat_at: null, eta_s: null }
        : fail(404, `Execution '${id}' not found`);
    },
  },
  {
    method: 'GET',
    path: /^\/executions\/([^/]+)\/rules-summary$/,
    handle: ({ params: [id] }) => {
      const e = MOCK_EXECUTIONS.find((x) => x.run_id === id);
      return e ? rulesSummary(e) : fail(404, `Execution '${id}' not found`);
    },
  },
  {
    method: 'GET',
    path: /^\/controls\/([^/]+)\/versions\/([^/]+)$/,
    handle: ({ params: [id, version] }) => {
      const c = MOCK_CONTROLS.find((x) => x.control_id === id);
      return c?.versions.includes(version) ? versionDefinition(id, version) : fail(404, `Version '${version}' not found`);
    },
  },
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/versions$/,
    handle: ({ params: [id], body }) => {
      const c = MOCK_CONTROLS.find((x) => x.control_id === id);
      if (!c) return fail(404, `Control '${id}' not found`);
      if (!body?.definition) return fail(422, 'definition is required');
      const version = `v${String(c.versions.length + 1).padStart(3, '0')}`;
      c.versions.push(version);
      if (body.make_champion) c.champion = version;
      return reply(201, { control_id: id, version, is_champion: !!body.make_champion });
    },
  },
  {
    method: 'POST',
    path: /^\/inputs$/,
    handle: ({ body }) => {
      const file = body instanceof FormData ? body.get('file') : null;
      if (!(file instanceof File)) return fail(422, 'file is required');
      const entry = { ref: hex64(file.name), name: file.name, size: file.size, modified_at: iso() };
      inputs.splice(0, inputs.length, entry, ...inputs.filter((i) => i.name !== file.name));
      return reply(201, { name: entry.name, size: entry.size, modified_at: entry.modified_at });
    },
  },
];
