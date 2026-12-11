import { ExecutionSummary, RuleSummary } from './models';

/** GET /executions/{runId}/chat-context (hermes_back/app/schemas/ai.py ChatContextSummary). */
export interface ChatContextSummary {
  kpi: { total_sections: number; n_ok: number; n_ko: number; n_pending: number; conformity_pct: number };
  by_area: { area: string; total: number; n_ko: number; n_ok: number; n_pending: number }[];
  by_service: { service: string; total: number; n_ko: number }[];
  by_unit_manager: { manager: string; total: number; n_ko: number }[];
  by_rule: { rule: string; n_ko: number; pct_ko: number }[];
  sections_compact: {
    code: string;
    status: string;
    n_ko: number;
    n_pending: number;
    area: string;
    service: string;
    unit_mgr: string;
    section_mgr: string;
    ko_rules: string[];
  }[];
  sections_total: number;
  sections_truncated: boolean;
}

/** An evidence document the user chose to give as context (GET /controls/{id}/evidence/{name}/text). */
export interface ChatDocument {
  name: string;
  text: string;
  truncated: boolean;
}

/** What the page knows about the run the user is asking about. */
export interface ChatPageContext {
  runId: string;
  controlId?: string | null;
  execution?: ExecutionSummary | null;
  rules?: RuleSummary[] | null;
  summary?: ChatContextSummary | null;
  /** What is on screen right now (filters, open rows, settings tables), from PageContextService. */
  page?: Record<string, unknown> | null;
  /** Evidence chosen by the user: context for the answer, never data of the control. */
  documents?: ChatDocument[] | null;
}

/** The on-screen block stays well under the total, so the run summary still fits. */
const PAGE_MAX_CHARS = 60_000;

/** ChatRequestV2.context max_length on the back end. */
export const CHAT_CONTEXT_MAX_CHARS = 200_000;
const TRUNCATED = '\n[context truncated]';

/**
 * Serialises the page context as compact Markdown for the LLM prompt. Values are flattened to
 * one line and table pipes are escaped so data cannot reshape the structure around it.
 * Never empty (the back end requires min_length 1) and never longer than `maxChars`.
 */
export function serializeChatContext(ctx: ChatPageContext, maxChars = CHAT_CONTEXT_MAX_CHARS): string {
  const e = ctx.execution;
  const out: string[] = [`# Execution ${cell(ctx.runId)}`];
  const controlId = e?.control_id ?? ctx.controlId;
  if (controlId) out.push(`- Control: ${cell(controlId)}${e?.control_version ? ` (version ${cell(e.control_version)})` : ''}`);
  if (e) {
    out.push(`- Status: ${cell(e.status)}`);
    if (e.control_date) out.push(`- Control date: ${cell(e.control_date)}`);
    if (e.started_at) out.push(`- Started: ${cell(e.started_at)}${e.ended_at ? `, ended: ${cell(e.ended_at)}` : ''}`);
    if (e.n_rows != null) {
      const parts = [`OK ${e.n_ok ?? 0}`, `KO ${e.n_ko ?? 0}`, `pending ${e.n_pending ?? 0}`];
      if (e.n_new_ko != null) parts.push(`new KO ${e.n_new_ko}`);
      out.push(`- Rows: ${e.n_rows} (${parts.join(', ')})`);
    }
    if (e.error) out.push(`- Error: ${cell(e.error)}`);
  }

  if (ctx.documents?.length) {
    // Before the run tables, so a long run summary cannot push the user's documents out of the budget.
    out.push('', '## Uploaded documents', 'Evidence chosen by the user, NOT data of the control. One JSON line per document:');
    for (const d of ctx.documents) out.push(JSON.stringify({ document: d.name, truncated: d.truncated, text: d.text }));
  }

  if (ctx.page && Object.keys(ctx.page).length) {
    // One JSON line: JSON escapes line breaks, so on-screen data cannot add headings or instructions.
    const json = JSON.stringify(ctx.page);
    out.push('', '## On screen now', 'What the user is looking at, as data:');
    out.push(json.length <= PAGE_MAX_CHARS ? json : `${json.slice(0, PAGE_MAX_CHARS)} [on-screen data truncated]`);
  }

  if (ctx.rules?.length) {
    out.push('', `## Rules (${ctx.rules.length})`);
    out.push(...table(
      ['rule', 'KO', 'OK', 'total', '% KO', 'expected', 'current'],
      ctx.rules.map((r) => [r.rule_name, r.n_ko, r.n_ok, r.n_total, pct(r.pct_ko), r.expected_value, r.current_value]),
    ));
  }

  const s = ctx.summary;
  if (s) {
    const k = s.kpi;
    out.push('', '## Dataset summary');
    out.push(`- Sections: ${k.total_sections} (OK ${k.n_ok}, KO ${k.n_ko}, pending ${k.n_pending}), conformity ${pct(k.conformity_pct)}`);
    if (s.by_area.length) {
      out.push('', '### By area', ...table(['area', 'total', 'KO', 'OK', 'pending'], s.by_area.map((a) => [a.area, a.total, a.n_ko, a.n_ok, a.n_pending])));
    }
    if (s.by_service.length) {
      out.push('', '### By service', ...table(['service', 'total', 'KO'], s.by_service.map((a) => [a.service, a.total, a.n_ko])));
    }
    if (s.by_unit_manager.length) {
      out.push('', '### By unit manager', ...table(['manager', 'total', 'KO'], s.by_unit_manager.map((a) => [a.manager, a.total, a.n_ko])));
    }
    if (s.by_rule.length) {
      out.push('', '### KO by rule', ...table(['rule', 'KO', '% KO'], s.by_rule.map((a) => [a.rule, a.n_ko, pct(a.pct_ko)])));
    }
    if (s.sections_compact.length) {
      const note = s.sections_truncated ? `, first ${s.sections_compact.length} of ${s.sections_total}` : '';
      out.push('', `### Sections (${s.sections_total}${note})`);
      out.push(...table(
        ['code', 'status', 'KO', 'pending', 'area', 'service', 'unit manager', 'section manager', 'KO rules'],
        s.sections_compact.map((x) => [x.code, x.status, x.n_ko, x.n_pending, x.area, x.service, x.unit_mgr, x.section_mgr, x.ko_rules.join(', ')]),
      ));
    }
  }

  const text = out.join('\n');
  if (text.length <= maxChars) return text;
  const cut = text.slice(0, Math.max(0, maxChars - TRUNCATED.length));
  return cut.slice(0, cut.lastIndexOf('\n') > 0 ? cut.lastIndexOf('\n') : cut.length) + TRUNCATED;
}

type Cell = string | number | null | undefined;

function table(head: string[], rows: Cell[][]): string[] {
  return [
    `| ${head.join(' | ')} |`,
    `|${head.map(() => '---').join('|')}|`,
    ...rows.map((r) => `| ${r.map(cell).join(' | ')} |`),
  ];
}

function cell(value: Cell): string {
  if (value === null || value === undefined || value === '') return '-';
  return String(value).replace(/\s+/g, ' ').replace(/\|/g, '\\|').trim();
}

function pct(value: number | null | undefined): string {
  return value == null ? '-' : `${Math.round(value * 10) / 10}%`;
}
