import {
  canDecide,
  effectiveCategories,
} from '../../features/executions/categorization-evaluations/categorization-evaluation-logic';
import type {
  AnalysisState,
  BulkJob,
  CccChanges,
  DatrChanges,
  EvaluationOrigin,
  EvaluationRow,
  EvaluationStatus,
  ExportJob,
  ImportChange,
  ImportError,
  TaxonomyMacro,
  WorkflowDecision,
} from '../../features/executions/categorization-evaluations/evaluation.model';
import { MOCK_EXECUTIONS, MOCK_PEOPLE, MOCK_USER } from './fixtures';
import { MockContext, MockReply, MockRoute, fail, reply } from './mock-types';

export const ME_CONTROL = 'manual_entries_categorization';

// ---------- Deterministic helpers (shared with mock-audit) ----------
export function hashString(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

/** mulberry32: same seed, same sequence, so mock data survives reloads. */
export function rng(seed: string): () => number {
  let a = hashString(seed);
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function hexId(seed: string, length: number): string {
  const r = rng(seed);
  return Array.from({ length }, () => Math.floor(r() * 16).toString(16)).join('');
}

/** Manual-entry categories (macro → submacros); the last entry is the "Others" bucket. */
export const ME_TAXONOMY: TaxonomyMacro[] = [
  { macro: 'Accruals', submacros: ['Accrued expenses', 'Accrued income', 'Reversal of accruals'] },
  { macro: 'Provisions', submacros: ['Litigation provision', 'Restructuring provision', 'Credit loss provision'] },
  { macro: 'Reclassifications', submacros: ['Account reclassification', 'Section reclassification', 'Entity reclassification'] },
  { macro: 'Intercompany', submacros: ['Recharges', 'Netting', 'Elimination'] },
  { macro: 'FX & Revaluation', submacros: ['FX revaluation', 'Hedge adjustment'] },
  { macro: 'Payroll', submacros: ['Bonus accrual', 'Social charges', 'Payroll correction'] },
  { macro: 'Others', submacros: ['Others'] },
];

const COMMENTS = [{ code: 'book_1_vs_book_2', label: 'book 1 vs book 2' }];
const ACCOUNTS: [string, string, number][] = [
  ['448610', 'Charges à payer', 0],
  ['448700', 'Produits à recevoir', 0],
  ['151100', 'Provisions pour litiges', 1],
  ['471000', 'Comptes d’attente', 2],
  ['455100', 'Comptes courants groupe', 3],
  ['666000', 'Pertes de change', 4],
  ['641100', 'Salaires et appointements', 5],
  ['658000', 'Charges diverses de gestion', 6],
];
const LABELS = [
  'Accrual legal fees Q4',
  'Reversal accrual audit fees',
  'Provision litige client Dupont SA',
  'Reclass section 1042 → 1077',
  'Recharge IT services intragroupe',
  'FX revaluation USD nostro',
  'Bonus accrual front office',
  'Ajustement manuel divers',
];
const ME = MOCK_USER.email ?? 'camille.durand@hermes.local';
const ME_NAME = MOCK_USER.name ?? 'Camille Durand';
/** shortcut: big runs are capped to keep the mock light; raise if a screen needs the full count. */
const MAX_ROWS = 1500;

const nameOf = (email: string | null) =>
  email
    ? email
        .split('@')[0]
        .split('.')
        .map((p) => p.charAt(0).toUpperCase() + p.slice(1))
        .join(' ')
    : null;
const now = () => new Date().toISOString();

// ---------- Per-run store ----------
interface MockJob {
  job: BulkJob | ExportJob;
  startedAt: number;
  rate: number;
  finish: () => void;
  done: boolean;
  /** Full export only: the rows matched when the job started. */
  rows?: EvaluationRow[];
}

interface Preview {
  id: string;
  filename: string;
  changes: ImportChange[];
  errors: ImportError[];
  total: number;
}

interface RunStore {
  rows: EvaluationRow[];
  analysis: AnalysisState;
  jobs: Map<string, MockJob>;
  previews: Map<string, Preview>;
  /** Rows another user saves right before you: their first PATCH answers 409. */
  concurrent: Set<string>;
}

const stores = new Map<string, RunStore>();

function storeFor(runId: string): RunStore | MockReply {
  const run = MOCK_EXECUTIONS.find((e) => e.run_id === runId);
  if (!run) return fail(404, 'Run introuvable');
  if (run.control_id !== ME_CONTROL)
    return fail(404, 'Categorization evaluations exist only for manual_entries_categorization runs');
  if (run.status !== 'succeeded') return fail(409, 'Categorization evaluations require a succeeded run');
  let s = stores.get(runId);
  if (!s) {
    const rows = buildRows(runId, Math.min(run.n_rows ?? 0, MAX_ROWS));
    s = {
      rows,
      analysis: {
        run_id: runId,
        status: 'ouverte',
        closed_by: null,
        closed_by_name: null,
        closed_at: null,
        reopened_by: null,
        reopened_by_name: null,
        reopened_at: null,
        reopen_reason: null,
      },
      jobs: new Map(),
      previews: new Map(),
      concurrent: new Set(rows.filter((_, i) => i % 37 === 5).map((r) => r.row_uid)),
    };
    stores.set(runId, s);
  }
  return s;
}

function derive(row: EvaluationRow): EvaluationRow {
  const [macro, submacro] = effectiveCategories(row, row.initial_macro, row.initial_submacro);
  row.effective_macro = macro;
  row.effective_submacro = submacro;
  row.categories_modified = macro !== row.initial_macro || submacro !== row.initial_submacro;
  return row;
}

function buildRows(runId: string, count: number): EvaluationRow[] {
  const rand = rng(`${runId}:evaluations`);
  const pick = <T>(list: T[]) => list[Math.floor(rand() * list.length)];
  const day = (d: number) => `2026-11-${String(d).padStart(2, '0')}`;
  return Array.from({ length: count }, (_, i) => {
    const [account, accountLabel, taxIndex] = pick(ACCOUNTS);
    const tax = ME_TAXONOMY[taxIndex];
    const r = rand();
    const origin: EvaluationOrigin =
      r < 0.48 ? 'RULE' : r < 0.62 ? 'Q1' : r < 0.82 ? 'AI' : r < 0.88 ? 'ML' : r < 0.94 ? 'PREEXISTING' : 'NONE';
    const operator = MOCK_PEOPLE[Math.floor(rand() * MOCK_PEOPLE.length)];
    const row: EvaluationRow = {
      run_id: runId,
      row_uid: hexId(`${runId}:row:${i}`, 16),
      document_nb: `OD2611${String(100000 + i)}`,
      posting_date: day(1 + Math.floor(rand() * 28)),
      account,
      account_label: accountLabel,
      section: `SEC-${1000 + Math.floor(rand() * 90)}`,
      entity: pick(['FR01', 'FR01', 'LU02', 'UK03']),
      amount: Math.round((rand() - 0.3) * 4_000_000) / 100,
      currency: pick(['EUR', 'EUR', 'EUR', 'USD', 'GBP']),
      label: LABELS[taxIndex] ?? pick(LABELS),
      operator_id: operator,
      initial_macro: origin === 'NONE' ? null : tax.macro,
      initial_submacro: origin === 'NONE' || (origin === 'AI' && rand() < 0.15) ? null : pick(tax.submacros),
      origin,
      status: 'new',
      business_macro: null,
      business_submacro: null,
      reason: null,
      comment_code: null,
      datr_macro: null,
      datr_submacro: null,
      datr_reason: null,
      datr_comment_code: null,
      datr_author: null,
      datr_updated_at: null,
      ticket_link: null,
      final_macro: null,
      final_submacro: null,
      final_comment: null,
      validated_by: null,
      validated_at: null,
      version: 0,
      author: null,
      updated_at: null,
      effective_macro: null,
      effective_submacro: null,
      categories_modified: false,
      workflow_state: 'a_traiter',
      decision: null,
      proposed_by: null,
      proposed_by_name: null,
      decided_by_name: null,
      decided_at: null,
    };
    const s = rand();
    const proposer = MOCK_PEOPLE[1 + (i % 3)];
    const stamp = `2026-12-0${1 + (i % 8)}T${String(8 + (i % 10)).padStart(2, '0')}:${String(i % 60).padStart(2, '0')}:00`;
    if (s >= 0.62 && s < 0.8) {
      const other = ME_TAXONOMY[(taxIndex + 1 + (i % 4)) % (ME_TAXONOMY.length - 1)];
      Object.assign(row, {
        status: 'to_follow',
        business_macro: other.macro,
        business_submacro: other.submacros[i % other.submacros.length],
        reason: pick(['Wrong macro: intercompany recharge', 'Provision, not accrual', 'Same entry as last quarter, see ticket']),
        comment_code: i % 5 === 0 ? 'book_1_vs_book_2' : null,
        ticket_link: i % 4 === 0 ? `JIRA-FIN-${4000 + i}` : null,
        version: 1,
        author: nameOf(proposer),
        updated_at: stamp,
        workflow_state: 'proposee_ccc',
        proposed_by: proposer,
        proposed_by_name: nameOf(proposer),
      });
    } else if (s >= 0.8 && s < 0.92 && row.initial_macro && row.initial_submacro) {
      Object.assign(row, {
        status: 'accepted',
        final_macro: row.initial_macro,
        final_submacro: row.initial_submacro,
        datr_macro: row.initial_macro,
        datr_submacro: row.initial_submacro,
        datr_author: nameOf(MOCK_PEOPLE[3]),
        datr_updated_at: stamp,
        validated_by: nameOf(MOCK_PEOPLE[3]),
        validated_at: stamp,
        version: 1,
        author: nameOf(MOCK_PEOPLE[3]),
        updated_at: stamp,
        workflow_state: 'validee',
        decision: 'app',
        decided_by_name: nameOf(MOCK_PEOPLE[3]),
        decided_at: stamp,
      });
    } else if (s >= 0.92) {
      const other = ME_TAXONOMY[(taxIndex + 2) % (ME_TAXONOMY.length - 1)];
      Object.assign(row, {
        datr_macro: other.macro,
        datr_submacro: other.submacros[0],
        datr_reason: 'To be confirmed with the booking team',
        datr_author: nameOf(MOCK_PEOPLE[3]),
        datr_updated_at: stamp,
        version: 1,
        author: nameOf(MOCK_PEOPLE[3]),
        updated_at: stamp,
      });
    }
    return derive(row);
  });
}

// ---------- Business rules (server side of the mock) ----------
class Invalid extends Error {}

function norm(value: unknown, field: string, max: number, blankAsNone = false): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value !== 'string') throw new Invalid(`${field} must be a string or null`);
  const v = value.trim();
  if (!v) {
    if (blankAsNone) return null;
    throw new Invalid(`${field} must not be blank`);
  }
  if (v.length > max) throw new Invalid(`${field} must not exceed ${max} characters`);
  return v;
}

function ticket(value: unknown): string | null {
  const link = norm(value, 'ticket_link', 2000, true);
  if (link && [...link].some((c) => c.charCodeAt(0) < 32 || c.charCodeAt(0) === 127))
    throw new Invalid('ticket_link must be plain text');
  return link;
}

function checkComment(code: unknown): void {
  if (code !== null && code !== undefined && !COMMENTS.some((c) => c.code === code)) throw new Invalid('Unknown comment_code');
}

/** merge_ccc + mark_proposed. */
function applyCcc(row: EvaluationRow, patch: CccChanges & { status?: string }): void {
  if (row.status === 'accepted') throw new Invalid('An accepted evaluation is frozen');
  if (patch.status !== undefined && patch.status !== 'to_follow') throw new Invalid('CC&C cannot set a status');
  const [previousMacro] = effectiveCategories(row, row.initial_macro, row.initial_submacro);
  const next = { ...row };
  if ('business_macro' in patch) next.business_macro = norm(patch.business_macro, 'business_macro', 200);
  if ('business_submacro' in patch) next.business_submacro = norm(patch.business_submacro, 'business_submacro', 200);
  if ('reason' in patch) next.reason = norm(patch.reason, 'reason', 2000, true);
  if ('comment_code' in patch) {
    checkComment(patch.comment_code);
    next.comment_code = patch.comment_code ?? null;
  }
  if ('ticket_link' in patch) next.ticket_link = ticket(patch.ticket_link);
  next.status = 'to_follow';
  const [macro, submacro] = effectiveCategories(next, row.initial_macro, row.initial_submacro);
  if (macro !== previousMacro && !('business_submacro' in patch))
    throw new Invalid('Changing the effective macro requires an explicit business_submacro');
  if (macro === null && submacro !== null) throw new Invalid('An effective submacro requires an effective macro');
  Object.assign(row, next, {
    workflow_state: 'proposee_ccc',
    decision: null,
    decided_by_name: null,
    decided_at: null,
    proposed_by: ME,
    proposed_by_name: ME_NAME,
  });
}

/** merge_datr (+ mark_validated when accepting). */
function applyDatr(row: EvaluationRow, patch: DatrChanges): void {
  if (row.status === 'accepted') throw new Invalid('An accepted evaluation is frozen');
  const status: EvaluationStatus = patch.status ?? row.status;
  if (!['new', 'accepted', 'to_follow'].includes(status)) throw new Invalid('status must be new or accepted');
  if (status === 'to_follow' && row.status !== 'to_follow') throw new Invalid('DATR cannot set to_follow');
  if ('comment_code' in patch) checkComment(patch.comment_code);
  const [refMacro, refSubmacro] = effectiveCategories(row, row.initial_macro, row.initial_submacro);
  const macro = 'macro' in patch ? norm(patch.macro, 'macro', 200) : refMacro;
  const submacro = 'submacro' in patch ? norm(patch.submacro, 'submacro', 200) : refSubmacro;
  if ('macro' in patch && !('submacro' in patch) && macro !== refMacro)
    throw new Invalid('Changing the macro requires an explicit submacro');
  if (macro === null && submacro !== null) throw new Invalid('A submacro requires a macro');
  const reason = 'reason' in patch ? norm(patch.reason, 'reason', 2000, true) : row.datr_reason;
  const link = 'ticket_link' in patch ? ticket(patch.ticket_link) : row.ticket_link;
  const stamp = now();
  if (status === 'accepted') {
    if (macro === null || submacro === null) throw new Invalid('accepted requires a macro and a submacro');
    Object.assign(row, {
      final_macro: macro,
      final_submacro: submacro,
      final_comment: reason,
      validated_by: ME_NAME,
      validated_at: stamp,
      workflow_state: 'validee',
      decision: 'app',
      decided_by_name: ME_NAME,
      decided_at: stamp,
    });
  }
  Object.assign(row, {
    status,
    ticket_link: link,
    datr_macro: macro,
    datr_submacro: submacro,
    datr_reason: reason,
    datr_comment_code: 'comment_code' in patch ? (patch.comment_code ?? null) : row.datr_comment_code,
    datr_author: ME_NAME,
    datr_updated_at: stamp,
  });
}

function applyDecision(row: EvaluationRow, decision: WorkflowDecision, reason: string | null): void {
  const stamp = now();
  if (decision === 'return') {
    Object.assign(row, { workflow_state: 'a_traiter', decision: null, decided_by_name: null, decided_at: null });
  } else {
    const [macro, submacro] =
      decision === 'ccc'
        ? effectiveCategories(row, row.initial_macro, row.initial_submacro)
        : [row.initial_macro, row.initial_submacro];
    Object.assign(row, {
      status: 'accepted',
      final_macro: macro,
      final_submacro: submacro,
      final_comment: reason,
      validated_by: ME_NAME,
      validated_at: stamp,
      workflow_state: 'validee',
      decision,
      decided_by_name: ME_NAME,
      decided_at: stamp,
    });
  }
  bump(row);
}

function bump(row: EvaluationRow, author = ME_NAME): void {
  row.version += 1;
  row.author = author;
  row.updated_at = now();
  derive(row);
}

const ACTOR = { isCcc: true, isDatr: true, id: ME };
const closed = (s: RunStore) => s.analysis.status === 'cloturee';
const CLOSED = () => fail(409, 'categorization_analysis.closed');

// ---------- Filters ----------
function filterRows(s: RunStore, q: { get(k: string): string | null; getAll(k: string): string[] | null }): EvaluationRow[] {
  const status = q.get('status');
  const modified = q.get('categories_modified');
  const origins = q.getAll('origins') ?? [];
  const operator = q.get('operator_id');
  const mine = q.get('my_lines') === 'true';
  return s.rows.filter(
    (r) =>
      (!status || r.status === status) &&
      (modified === null || String(r.categories_modified) === modified) &&
      (!origins.length || (r.origin !== null && origins.includes(r.origin))) &&
      (!mine || r.operator_id === ME) &&
      (mine || !operator || r.operator_id === operator),
  );
}

/** Filters sent in a JSON body (bulk-by-filter) use the same semantics as the query string. */
function bodyFilters(f: Record<string, unknown> | undefined) {
  return {
    get: (k: string) => {
      const v = f?.[k];
      if (k === 'my_lines') return v ? 'true' : null;
      return v === null || v === undefined || v === '' ? null : String(v);
    },
    getAll: (k: string) => (Array.isArray(f?.[k]) ? (f[k] as string[]) : []),
  };
}

const page = (q: MockContext['query']) => ({
  limit: Math.min(500, Math.max(1, Number(q.get('limit') ?? 100))),
  offset: Math.max(0, Number(q.get('offset') ?? 0)),
});

// ---------- Jobs ----------
function progress(j: MockJob): BulkJob | ExportJob {
  if (j.done) return j.job;
  const elapsed = (Date.now() - j.startedAt) / 1000;
  if (elapsed < 0.6) return { ...j.job, status: 'queued' };
  const processed = Math.min(j.job.total, Math.floor((elapsed - 0.6) * j.rate));
  j.job = { ...j.job, status: 'running', processed, started_at: j.job.started_at ?? now(), updated_at: now() };
  if (processed >= j.job.total) {
    j.finish();
    j.done = true;
    j.job = { ...j.job, status: 'succeeded', processed: j.job.total, ended_at: now(), updated_at: now() };
  }
  return j.job;
}

function activeBulkJob(s: RunStore): BulkJob | null {
  for (const j of s.jobs.values()) {
    if ('action' in j.job && !j.done) {
      const p = progress(j);
      if (p.status === 'queued' || p.status === 'running') return p as BulkJob;
    }
  }
  return null;
}

function startJob(s: RunStore, runId: string, action: 'ccc' | 'decision' | null, total: number, skipped: number, finish: () => void) {
  const id = hexId(`${runId}:job:${Date.now()}:${s.jobs.size}`, 32);
  const base = {
    job_id: id,
    run_id: runId,
    status: 'queued' as const,
    total,
    processed: 0,
    error_code: null,
    author: ME,
    created_at: now(),
    started_at: null,
    updated_at: now(),
    ended_at: null,
  };
  const job: BulkJob | ExportJob = action ? { ...base, action, skipped, error_detail: null } : base;
  s.jobs.set(id, { job, startedAt: Date.now(), rate: Math.max(120, total / 5), finish, done: false });
  return reply(202, job);
}

// ---------- Export ----------
const XLSX_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
/** shortcut: the mock "workbook" is tab-separated text; the real server streams a true .xlsx. */
function exportBlob(rows: EvaluationRow[]): Blob {
  const cols: (keyof EvaluationRow)[] = [
    'row_uid', 'document_nb', 'posting_date', 'account', 'amount', 'currency', 'label', 'operator_id', 'initial_macro',
    'initial_submacro', 'business_macro', 'business_submacro', 'status', 'reason', 'comment_code', 'ticket_link',
    'workflow_state', 'version',
  ];
  const lines = [cols.join('\t'), ...rows.map((r) => cols.map((c) => String(r[c] ?? '')).join('\t'))];
  return new Blob([lines.join('\n')], { type: XLSX_TYPE });
}

// ---------- Routes ----------
const BASE = String.raw`^\/executions\/([^/]+)\/categorization-evaluations`;
const route = (suffix: string) => new RegExp(`${BASE}${suffix}$`);

function withStore(handler: (s: RunStore, ctx: MockContext) => unknown) {
  return (ctx: MockContext) => {
    const s = storeFor(ctx.params[0]);
    if (s instanceof MockReply) return s;
    try {
      return handler(s, ctx);
    } catch (e) {
      if (e instanceof Invalid) return fail(422, e.message);
      throw e;
    }
  };
}

const findRow = (s: RunStore, uid: string) => s.rows.find((r) => r.row_uid === uid);

/** Mock routes owned by the evaluations area. Shared data: ./fixtures.ts (read-only import). */
export const evaluationsMocks: MockRoute[] = [
  {
    method: 'GET',
    path: route(''),
    handle: withStore((s, { query }) => {
      const rows = filterRows(s, query);
      const { limit, offset } = page(query);
      return { run_id: s.analysis.run_id, total: rows.length, limit, offset, items: rows.slice(offset, offset + limit) };
    }),
  },
  {
    method: 'GET',
    path: route(String.raw`\/summary`),
    handle: withStore((s) => {
      const count = <K extends string>(keys: K[], get: (r: EvaluationRow) => K) =>
        Object.fromEntries(keys.map((k) => [k, s.rows.filter((r) => get(r) === k).length])) as Record<K, number>;
      return {
        run_id: s.analysis.run_id,
        total: s.rows.length,
        evaluated: s.rows.filter((r) => r.version > 0).length,
        categories_modified: s.rows.filter((r) => r.categories_modified).length,
        by_status: count(['new', 'accepted', 'rejected', 'to_follow'], (r) => r.status),
        by_workflow: count(['a_traiter', 'proposee_ccc', 'validee'], (r) => r.workflow_state),
      };
    }),
  },
  {
    method: 'GET',
    path: route(String.raw`\/export`),
    handle: withStore((s, { query }) => exportBlob(filterRows(s, query))),
  },
  {
    method: 'POST',
    path: route(String.raw`\/full-export`),
    handle: withStore((s, { query, params }) => {
      const rows = filterRows(s, query).map((r) => structuredClone(r));
      const started = startJob(s, params[0], null, rows.length, 0, () => undefined);
      s.jobs.get((started.body as ExportJob).job_id)!.rows = rows;
      return started;
    }),
  },
  {
    method: 'GET',
    path: route(String.raw`\/full-export\/([^/]+)\/file`),
    handle: withStore((s, { params }) => {
      const j = s.jobs.get(params[1]);
      if (!j || 'action' in j.job) return fail(404, 'export job not found');
      if (progress(j).status !== 'succeeded') return fail(409, 'export not finished');
      return exportBlob(j.rows ?? []);
    }),
  },
  {
    method: 'GET',
    path: route(String.raw`\/full-export\/([^/]+)`),
    handle: withStore((s, { params }) => {
      const j = s.jobs.get(params[1]);
      return j && !('action' in j.job) ? progress(j) : fail(404, 'export job not found');
    }),
  },
  {
    method: 'POST',
    path: route(String.raw`\/import\/preview`),
    handle: withStore((s, { body, params }) => {
      const file = body instanceof FormData ? body.get('file') : null;
      if (!(file instanceof File)) return fail(422, 'file is required');
      if (!/\.xlsx$/i.test(file.name)) return fail(422, 'Only .xlsx workbooks are accepted');
      if (closed(s)) return CLOSED();
      const editable = s.rows.filter((r) => r.status !== 'accepted');
      const changes: ImportChange[] = editable.slice(3, 15).flatMap((r, i) => {
        const other = ME_TAXONOMY[(i + 2) % (ME_TAXONOMY.length - 1)];
        return i % 3 === 2
          ? [{ row_uid: r.row_uid, field: 'reason', before: r.reason, after: 'Confirmed with the booking team' }]
          : [
              { row_uid: r.row_uid, field: 'business_macro', before: r.business_macro, after: other.macro },
              { row_uid: r.row_uid, field: 'business_submacro', before: r.business_submacro, after: other.submacros[0] },
            ];
      });
      // Name the file "...error..." to preview a workbook with rejected lines.
      const errors: ImportError[] = /error/i.test(file.name)
        ? [
            { row: 18, row_uid: editable[20]?.row_uid ?? null, field: 'business_submacro', message: 'Submacro “Netting” does not belong to macro “Payroll”' },
            { row: 42, row_uid: null, field: 'row_uid', message: 'Unknown row identifier' },
          ]
        : [];
      const id = hexId(`${params[0]}:preview:${Date.now()}`, 24);
      const changed = new Set(changes.map((c) => c.row_uid)).size;
      s.previews.set(id, { id, filename: file.name, changes, errors, total: s.rows.length });
      return {
        preview_id: id,
        filename: file.name,
        total_rows: s.rows.length,
        changed_rows: changed,
        unchanged_rows: s.rows.length - changed - errors.length,
        errors,
        changes,
        expires_at: new Date(Date.now() + 30 * 60_000).toISOString(),
      };
    }),
  },
  {
    method: 'POST',
    path: route(String.raw`\/import\/([^/]+)\/commit`),
    handle: withStore((s, { params }) => {
      const p = s.previews.get(params[1]);
      if (!p) return fail(404, 'Import preview expired or unknown');
      if (closed(s)) return CLOSED();
      if (p.errors.length) return fail(422, 'The workbook contains rejected lines; fix them and preview again');
      const byRow = new Map<string, CccChanges>();
      for (const c of p.changes) byRow.set(c.row_uid, { ...byRow.get(c.row_uid), [c.field]: c.after });
      for (const [uid, changes] of byRow) {
        const r = findRow(s, uid);
        if (r && r.status !== 'accepted') {
          applyCcc(r, changes);
          bump(r);
        }
      }
      s.previews.delete(p.id);
      return { import_id: p.id, updated: byRow.size };
    }),
  },
  {
    method: 'GET',
    path: route(String.raw`\/operators`),
    handle: withStore((s) => {
      const counts = new Map<string, number>();
      for (const r of s.rows) if (r.operator_id) counts.set(r.operator_id, (counts.get(r.operator_id) ?? 0) + 1);
      return {
        items: [...counts].map(([id, count]) => ({ id, label: nameOf(id) ?? id, count })).sort((a, b) => a.label.localeCompare(b.label)),
        current_operator_id: counts.has(ME) ? ME : null,
      };
    }),
  },
  {
    method: 'POST',
    path: route(String.raw`\/bulk`),
    handle: withStore((s, { body }) => {
      if (closed(s)) return CLOSED();
      const targets: { row_uid: string; expected_version: number }[] = body?.targets ?? [];
      if (targets.length < 1 || targets.length > 100 || new Set(targets.map((t) => t.row_uid)).size !== targets.length)
        return fail(422, 'bulk targets must contain 1 to 100 distinct occurrences');
      const rows = targets.map((t) => findRow(s, t.row_uid));
      const conflicts = targets.filter((t, i) => !rows[i] || rows[i]!.version !== t.expected_version).map((t) => t.row_uid);
      if (conflicts.length) return fail(409, { code: 'categorization_evaluation.version_conflict', row_uids: conflicts });
      const frozen = rows.filter((r) => r!.status === 'accepted').map((r) => r!.row_uid);
      if (frozen.length) return fail(422, { message: 'An accepted evaluation is frozen', row_uids: frozen });
      // Validate everything before writing anything: the server update is atomic.
      for (const r of rows) applyCcc(structuredClone(r!), body.changes ?? {});
      for (const r of rows) {
        applyCcc(r!, body.changes ?? {});
        bump(r!);
      }
      return { updated: rows.length, items: rows };
    }),
  },
  {
    method: 'GET',
    path: route(String.raw`\/processed-rows`),
    handle: withStore((s, { query }) => {
      let rows = filterRows(s, query);
      const raw = query.get('column_filters');
      if (raw) {
        let cf: Record<string, unknown>;
        try {
          cf = JSON.parse(raw);
        } catch {
          return fail(422, 'column_filters must be a JSON object');
        }
        const flat = (r: EvaluationRow) => processedRow(r) as Record<string, unknown>;
        rows = rows.filter((r) =>
          Object.entries(cf).every(([col, v]) => String(flat(r)[col] ?? '').toLowerCase().includes(String(v).toLowerCase())),
        );
      }
      const { limit, offset } = page(query);
      return {
        run_id: s.analysis.run_id,
        columns: PROCESSED_COLUMNS,
        total: rows.length,
        limit,
        offset,
        rows: rows.slice(offset, offset + limit).map(processedRow),
      };
    }),
  },
  { method: 'GET', path: route(String.raw`\/comments`), handle: withStore(() => COMMENTS) },
  { method: 'GET', path: route(String.raw`\/taxonomy`), handle: withStore(() => ME_TAXONOMY) },
  { method: 'GET', path: route(String.raw`\/analysis`), handle: withStore((s) => s.analysis) },
  {
    method: 'POST',
    path: route(String.raw`\/close`),
    handle: withStore((s) => {
      Object.assign(s.analysis, { status: 'cloturee', closed_by: ME, closed_by_name: ME_NAME, closed_at: now() });
      return s.analysis;
    }),
  },
  {
    method: 'POST',
    path: route(String.raw`\/reopen`),
    handle: withStore((s, { body }) => {
      const reason = norm(body?.reason, 'reason', 2000);
      if (!reason) return fail(422, 'A non-blank reason is required');
      if (!closed(s)) return fail(409, 'categorization_analysis.not_closed');
      Object.assign(s.analysis, { status: 'ouverte', reopened_by: ME, reopened_by_name: ME_NAME, reopened_at: now(), reopen_reason: reason });
      return s.analysis;
    }),
  },
  {
    method: 'POST',
    path: route(String.raw`\/decisions\/bulk-by-filter`),
    handle: withStore((s, { body, params }) => {
      if (closed(s)) return CLOSED();
      const active = activeBulkJob(s);
      if (active) return fail(409, { code: 'categorization_bulk_job_active', job: active });
      const rows = filterRows(s, bodyFilters(body?.filters));
      if (body?.expected_total !== rows.length) return fail(409, { code: 'categorization_bulk.total_changed', total: rows.length });
      const decision = body?.decision as WorkflowDecision;
      if (!['ccc', 'app', 'return'].includes(decision)) return fail(422, 'unknown decision');
      const eligible = rows.filter((r) => canDecide(r, decision, ACTOR));
      return startJob(s, params[0], 'decision', eligible.length, rows.length - eligible.length, () =>
        eligible.forEach((r) => canDecide(r, decision, ACTOR) && applyDecision(r, decision, body?.reason ?? null)),
      );
    }),
  },
  {
    method: 'POST',
    path: route(String.raw`\/decisions\/bulk`),
    handle: withStore((s, { body }) => {
      if (closed(s)) return CLOSED();
      const uids: string[] = body?.row_uids ?? [];
      const decision = body?.decision as WorkflowDecision;
      if (!['ccc', 'app', 'return'].includes(decision)) return fail(422, 'unknown decision');
      if (!uids.length || uids.length > 100) return fail(422, 'row_uids must contain 1 to 100 occurrences');
      const rows = uids.map((u) => findRow(s, u));
      const blocked = uids.filter((u, i) => !rows[i] || !canDecide(rows[i]!, decision, ACTOR));
      if (blocked.length) return fail(409, { code: 'categorization_workflow.conflict', row_uids: blocked });
      rows.forEach((r) => applyDecision(r!, decision, body?.reason ?? null));
      return { decided: uids };
    }),
  },
  {
    method: 'POST',
    path: route(String.raw`\/bulk-by-filter`),
    handle: withStore((s, { body, params }) => {
      if (closed(s)) return CLOSED();
      const active = activeBulkJob(s);
      if (active) return fail(409, { code: 'categorization_bulk_job_active', job: active });
      const rows = filterRows(s, bodyFilters(body?.filters));
      if (body?.expected_total !== rows.length) return fail(409, { code: 'categorization_bulk.total_changed', total: rows.length });
      const eligible = rows.filter((r) => r.status !== 'accepted');
      if (eligible[0]) applyCcc(structuredClone(eligible[0]), body?.changes ?? {});
      return startJob(s, params[0], 'ccc', eligible.length, rows.length - eligible.length, () =>
        eligible.forEach((r) => {
          if (r.status === 'accepted') return;
          applyCcc(r, body?.changes ?? {});
          bump(r);
        }),
      );
    }),
  },
  {
    method: 'GET',
    path: route(String.raw`\/bulk-jobs\/([^/]+)`),
    handle: withStore((s, { params }) => {
      const j = s.jobs.get(params[1]);
      return j && 'action' in j.job ? progress(j) : fail(404, 'bulk job not found');
    }),
  },
  {
    method: 'GET',
    path: route(String.raw`\/([^/]+)\/application-proposal`),
    handle: withStore((s, { params }) => {
      const r = findRow(s, params[1]);
      return r ? proposal(r) : fail(404, 'row not found');
    }),
  },
  {
    method: 'GET',
    path: route(String.raw`\/([^/]+)`),
    handle: withStore((s, { params }) => findRow(s, params[1]) ?? fail(404, 'row not found')),
  },
  {
    method: 'PATCH',
    path: route(String.raw`\/([^/]+)`),
    handle: withStore((s, { params, body }) => {
      const r = findRow(s, params[1]);
      if (!r) return fail(404, 'row not found');
      if (closed(s)) return CLOSED();
      if (s.concurrent.delete(r.row_uid) && r.status !== 'accepted') {
        // Simulated colleague saving first: next PATCH with the old version gets a 409.
        const other = ME_TAXONOMY[(ME_TAXONOMY.findIndex((t) => t.macro === r.effective_macro) + 1) % (ME_TAXONOMY.length - 1)];
        Object.assign(r, {
          status: 'to_follow',
          business_macro: other.macro,
          business_submacro: other.submacros[0],
          reason: 'Updated by a colleague in the meantime',
          workflow_state: 'proposee_ccc',
          proposed_by: MOCK_PEOPLE[1],
          proposed_by_name: nameOf(MOCK_PEOPLE[1]),
        });
        bump(r, nameOf(MOCK_PEOPLE[1]) ?? 'Léa Bernard');
      }
      if (body?.expected_version !== r.version)
        return fail(409, { code: 'categorization_evaluation.version_conflict', current_version: r.version });
      const changes = { ...body };
      delete changes.profile;
      delete changes.expected_version;
      if (body.profile === 'ccc') applyCcc(r, changes);
      else if (body.profile === 'datr') applyDatr(r, changes);
      else return fail(422, 'profile must be ccc or datr');
      bump(r);
      return r;
    }),
  },
];

const SOURCE: Record<EvaluationOrigin, string> = {
  RULE: 'RULES',
  Q1: 'Q1',
  AI: 'AI_FALLBACK',
  ML: 'ML',
  PREEXISTING: 'PREEXISTING',
  NONE: 'AI_UNRESOLVED',
};

function proposal(r: EvaluationRow) {
  const origin = r.origin ?? 'NONE';
  const rand = rng(r.row_uid);
  const complete = r.initial_macro !== null && r.initial_submacro !== null;
  const confidence = !complete ? 'low' : origin === 'RULE' || origin === 'Q1' ? 'high' : rand() < 0.6 ? 'medium' : 'low';
  const rationale: Record<EvaluationOrigin, string> = {
    RULE: `Account ${r.account} matches the mapping rule; label “${r.label}” is consistent with ${r.initial_macro}.`,
    Q1: 'Qualified, unambiguous Q-1 history reused after rules, without AI reevaluation.',
    AI: `The AI read the entry label “${r.label}” and the account ${r.account} (${r.account_label}) and proposed this pair.`,
    ML: 'Frozen ML model prediction above the configured threshold, without an AI call.',
    PREEXISTING: 'Pre-existing categories kept without AI reevaluation.',
    NONE: 'No complete categorization obtained: no rule matched and the AI proposal was rejected.',
  };
  return {
    row_uid: r.row_uid,
    macro: r.initial_macro,
    submacro: r.initial_submacro,
    origin,
    source: SOURCE[origin],
    confidence,
    rule_id: origin === 'RULE' ? 101 + (hashString(r.row_uid) % 8) : null,
    rationale: rationale[origin],
    confidence_detail: `Confidence ${confidence}: ${complete ? 'complete pair' : 'missing component'}.`,
  };
}

const PROCESSED_COLUMNS = [
  'Document_Nb', 'Posting_Date', 'PCI', 'Account_Label', 'Section', 'Accounting_Entity', 'Net_Amount_Base_Ccy',
  'Accounting_Ccy', 'Description', 'Operator', 'macro_category', 'submacro_category', 'categorization_source',
  '_control_status', 'evaluation_status', 'workflow_state', 'effective_macro', 'effective_submacro',
];

function processedRow(r: EvaluationRow) {
  return {
    row_uid: r.row_uid,
    Document_Nb: r.document_nb,
    Posting_Date: r.posting_date,
    PCI: r.account,
    Account_Label: r.account_label,
    Section: r.section,
    Accounting_Entity: r.entity,
    Net_Amount_Base_Ccy: r.amount,
    Accounting_Ccy: r.currency,
    Description: r.label,
    Operator: r.operator_id,
    macro_category: r.initial_macro ?? 'Missing',
    submacro_category: r.initial_submacro ?? 'Missing',
    categorization_source: SOURCE[r.origin ?? 'NONE'],
    _control_status: r.initial_macro && r.initial_submacro ? (r.initial_macro === 'Others' ? 'pending' : 'ok') : 'ko',
    evaluation_status: r.status,
    workflow_state: r.workflow_state,
    effective_macro: r.effective_macro,
    effective_submacro: r.effective_submacro,
    categories_modified: r.categories_modified,
    version: r.version,
  };
}
