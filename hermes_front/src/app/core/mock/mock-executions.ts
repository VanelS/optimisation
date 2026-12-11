import { environment } from '../../environments/environment';
import { humanize } from '../format';
import {
  ArtifactEntry,
  Disposition,
  ExecutionDetail,
  ExecutionSummary,
  JudgedRow,
  RerunContext,
  RerunRequest,
  RerunSourceContext,
  RowDisposition,
  RuleSummary,
  SectionSummary,
  StepProgress,
} from '../models';
import { MOCK_CONTROLS, MOCK_EXECUTIONS, MOCK_USER } from './fixtures';
import { MockRoute, fail, reply } from './mock-types';

/*
 * Executions area: run detail with live progress, rows, summaries, dossiers, dispositions,
 * rerun. Rows are computed from the run counters (no materialized arrays), so even the
 * 218 k-row runs page instantly. /categorization-evaluations/* belongs to mock-evaluations.ts.
 */

const TERMINAL = new Set(['succeeded', 'failed']);
const NODES = ['data_ingestion', 'data_transformation', 'process_control', 'action'] as const;
const NODE_END = [0.15, 0.6, 0.85, 1]; // cumulative share of the run duration per node
const CATEGORIZATION = 'manual_entries_categorization';
const MAPPING_SOURCE = 'mapping_categorization';

const SS_RULES = [
  'books_incoherent',
  'service_incorrect_desactivated',
  'service_incorrect',
  'unit_mgr_not_fdi',
  'unit_mgr_on_hp',
  'unit_mgr_missing',
  'section_mgr_not_fdi',
  'section_mgr_on_hp',
  'section_mgr_missing',
  'unit_mgr_not_authorized_paris',
  'mgr_hierarchy_inconsistent',
  'financing_tick_inconsistent',
  'out_of_scope_missing_comment',
  'out_of_scope_empty_comment',
  'ashp_missing_comment',
  'ashp_empty_comment',
  'section_type_non_pilotable_in_scope',
  'entity_prefix_nx_not_emea',
  'financing_tick_ko_action_required',
  'desactivated_section_active_service',
  'followed_madonne_without_section_mgr',
  'followed_madonne_without_unit_mgr',
  'active_section_no_service',
  'no_bu5_no_bu3_active_section',
];
const ME_RULES = ['uncategorized_entry', 'low_confidence_ai', 'macro_mismatch_history', 'missing_justification'];
const OD_RULES = ['account_not_mapped', 'fx_rate_missing', 'section_excluded', 'user_unknown', 'entity_out_of_scope'];
const GENERIC_RULES = ['check_amount', 'check_counterparty'];

const DETAILS: Record<string, (i: number) => string> = {
  books_incoherent: (i) => `Book BK${7300 + (i % 90)} linked to 2 sections`,
  service_incorrect: (i) => `Expected HP, found ${['CMF', 'CMFR', 'PnL-BS-EQD'][i % 3]}`,
  service_incorrect_desactivated: () => 'Deactivated section still mapped to an active service',
  unit_mgr_missing: () => 'Unit manager is empty',
  section_mgr_missing: () => 'Section manager is empty',
  unit_mgr_not_fdi: (i) => `Unit manager ${['J. Moreau', 'S. Klein', 'A. Rossi'][i % 3]} is not in the FDI directory`,
  section_mgr_not_fdi: (i) => `Section manager ${['P. Laurent', 'M. Chen'][i % 2]} is not in the FDI directory`,
  unit_mgr_on_hp: () => 'Unit manager assigned to an HP section',
  section_mgr_on_hp: () => 'Section manager assigned to an HP section',
  financing_tick_inconsistent: () => 'Financing tick = Y on a non-financing section',
  out_of_scope_missing_comment: () => 'Out of scope without a comment',
  entity_prefix_nx_not_emea: (i) => `Entity NX${10 + (i % 40)} outside EMEA`,
  uncategorized_entry: () => 'No rule, history or AI proposal reached the threshold',
  low_confidence_ai: (i) => `AI confidence 0.${41 + (i % 30)} below threshold 0.75`,
  macro_mismatch_history: () => 'Macro differs from the Q1 history of the same account',
  missing_justification: () => 'Manual entry without justification',
  account_not_mapped: (i) => `Account ${6061000 + (i % 37) * 100} has no PCI mapping`,
  fx_rate_missing: (i) => `No ${['USD', 'GBP', 'HKD', 'CHF'][i % 4]} rate for the closing date`,
  section_excluded: () => 'Section is in the excluded list',
  user_unknown: () => 'Entry author not found in the directory',
};
const EXPECTED: Record<string, string> = {
  service_incorrect: 'service_actual = service_expected',
  unit_mgr_missing: 'unit_mgr_actual is not empty',
  section_mgr_missing: 'section_mgr_actual is not empty',
  financing_tick_inconsistent: 'financing_tick matches section type',
  low_confidence_ai: 'confidence ≥ 0.75',
  account_not_mapped: 'account in mapping_pci',
};
const SECTION_NAMES = [
  'Equity Derivatives Paris',
  'Fixed Income London',
  'FX Spot Hong Kong',
  'Structured Credit New York',
  'Prime Services Paris',
  'Securities Lending Madrid',
  'Commodities Geneva',
  'Rates Trading Frankfurt',
];
const MANAGERS = ['H. Tanaka', 'C. Dubois', 'R. Okafor', 'L. Schmidt', 'E. Martin', 'N. Haddad', 'T. Walker'];
const pad = (n: number, w = 5) => String(n).padStart(w, '0');

const rulesOf = (controlId: string): string[] =>
  controlId === 'section_setting'
    ? SS_RULES
    : controlId.includes('manual_entries')
      ? ME_RULES
      : controlId === 'od_data_generation'
        ? OD_RULES
        : GENERIC_RULES;

const detailFor = (rule: string, i: number): string => DETAILS[rule]?.(i) ?? humanize(rule);

function identityOf(controlId: string, sec: number): { cols: string[]; values: Record<string, unknown>; source: JudgedRow['source'] } {
  if (controlId === 'section_setting')
    return {
      cols: ['section_code', 'section_label'],
      values: { section_code: `SEC${4100 + sec}`, section_label: `${SECTION_NAMES[sec % SECTION_NAMES.length]} ${Math.floor(sec / 8) + 1}` },
      source: { name: 'setting', sheet: 'Sections', row: sec + 2 },
    };
  if (controlId.includes('manual_entries'))
    return {
      cols: ['entry_id', 'account'],
      values: { entry_id: `OD-2026-${pad(10000 + sec)}`, account: String(6061000 + (sec % 37) * 100) },
      source: { name: 'synthese_od', sheet: 'OD', row: sec + 2 },
    };
  if (controlId === 'od_data_generation')
    return {
      cols: ['entry_id', 'entity'],
      values: { entry_id: `ODG-${pad(sec + 1, 6)}`, entity: ['NXFR', 'NXUK', 'NXHK', 'NXUS'][sec % 4] },
      source: { name: 'entries_od', sheet: null, row: sec + 2 },
    };
  return { cols: ['row_id'], values: { row_id: sec + 1 }, source: { name: 'input', sheet: null, row: sec + 2 } };
}

const findRun = (id: string) => MOCK_EXECUTIONS.find((e) => e.run_id === id);
const notFound = (id: string) => fail(404, `Execution '${id}' not found`);

// ---------------------------------------------------------------- live progress

interface Sim {
  t0: number;
  durationMs: number;
  final: Partial<ExecutionSummary>;
}
const SIMS = new Map<string, Sim>();
let ticker: ReturnType<typeof setInterval> | undefined;

const fraction = (sim: Sim) => Math.min(1, Math.max(0, (Date.now() - sim.t0) / sim.durationMs));
const nodeIndex = (f: number) => Math.max(0, NODE_END.findIndex((end) => f < end));

/** Runs a simulated execution to completion; mutates its MOCK_EXECUTIONS entry so lists see it. */
export function simulate(runId: string, durationMs: number, final: Partial<ExecutionSummary>): void {
  SIMS.set(runId, { t0: Date.now(), durationMs, final });
  tick();
  ticker ??= setInterval(tick, 1000);
}

function tick(): void {
  for (const [id, sim] of SIMS) {
    const run = findRun(id);
    if (!run) {
      SIMS.delete(id);
      continue;
    }
    const f = fraction(sim);
    run.duration_s = Math.round((f * sim.durationMs) / 1000);
    if (f >= 1) {
      const ended = new Date(Date.parse(run.started_at ?? new Date().toISOString()) + sim.durationMs);
      Object.assign(run, sim.final, { status: 'succeeded', current_node: 'action', ended_at: ended.toISOString() });
      const control = MOCK_CONTROLS.find((c) => c.control_id === run.control_id);
      if (control?.last_execution?.run_id === id) control.last_execution = { ...control.last_execution, status: 'succeeded' };
      SIMS.delete(id);
    } else {
      run.status = 'running';
      run.current_node = NODES[nodeIndex(f)];
    }
  }
  if (!SIMS.size && ticker) {
    clearInterval(ticker);
    ticker = undefined;
  }
}

export function finalCounts(n_ok: number, n_ko: number, n_pending: number, n_new_ko: number): Partial<ExecutionSummary> {
  return {
    n_ok,
    n_ko,
    n_pending,
    n_new_ko,
    n_rows: n_ok + n_ko + n_pending,
    status_counts: { ok: n_ok, ko: n_ko, pending: n_pending },
    excel_available: true,
    audit_available: true,
    send_status: 'skipped · simulated',
    error: null,
  };
}

if (environment.mock) {
  simulate('01M9EXCAT001', 20000, finalCounts(1712, 43588, 45, 1204));
  // One failure caused by the mapping file, to exercise the "fix the mapping" path.
  const mappingFailure = MOCK_EXECUTIONS.find(
    (e) => e.control_id === CATEGORIZATION && e.started_at === '2026-12-08T10:28:00',
  );
  if (mappingFailure)
    mappingFailure.error =
      'Contradictory mapping in mapping_categorization: account 6061000 maps to both "Overheads / IT services" and "Overheads / Facilities" (rows 412 and 977).';
}

function stepsFor(run: ExecutionSummary, f: number, failedNode: number | null): StepProgress[] {
  const started = Date.parse(run.started_at ?? '') || Date.now();
  const total = (run.n_rows ?? 0) || 45000;
  const sources = Object.keys(run.sources).length || 2;
  const spec: { key: string; label: string; total: number; unit: string }[] = [
    { key: 'data_ingestion', label: 'Read input files', total: sources, unit: 'files' },
    {
      key: 'data_transformation',
      label: run.control_id === CATEGORIZATION ? 'Categorize entries (rules, Q1, AI)' : 'Transform and enrich',
      total,
      unit: 'rows',
    },
    { key: 'process_control', label: 'Apply control rules', total: rulesOf(run.control_id).length, unit: 'rules' },
    { key: 'action', label: 'Build report', total: 1, unit: 'report' },
  ];
  return spec.map((s, i) => {
    const start = i === 0 ? 0 : NODE_END[i - 1];
    const end = NODE_END[i];
    const share = Math.min(1, Math.max(0, (f - start) / (end - start)));
    const status =
      failedNode !== null
        ? i < failedNode
          ? 'done'
          : i === failedNode
            ? 'failed'
            : 'pending'
        : f >= end
          ? 'done'
          : f >= start
            ? 'running'
            : 'pending';
    const at = (x: number) => new Date(started + x * ((run.duration_s ?? 20) * 1000)).toISOString();
    return {
      step_key: s.key,
      parent_key: null,
      ordinal: i + 1,
      label: s.label,
      status,
      done: status === 'done' ? s.total : status === 'pending' ? 0 : Math.round(s.total * share),
      total: s.total,
      unit: s.unit,
      started_at: status === 'pending' ? null : at(start),
      updated_at: status === 'pending' ? null : at(Math.min(f, end)),
      ended_at: status === 'done' ? at(end) : null,
      message: status === 'failed' ? (run.error ?? null) : null,
    };
  });
}

function detailOf(run: ExecutionSummary): ExecutionDetail {
  const sim = SIMS.get(run.run_id);
  const failedNode = run.status === 'failed' ? ((run.duration_s ?? 0) < 2 ? 0 : 1) : null;
  const f = sim ? fraction(sim) : run.status === 'succeeded' ? 1 : failedNode !== null ? NODE_END[failedNode] - 0.05 : 0;
  const terminal = TERMINAL.has(run.status);
  return {
    ...run,
    current_node: failedNode !== null ? NODES[failedNode] : sim ? NODES[nodeIndex(f)] : (run.current_node ?? null),
    mlflow_trace_url: null,
    is_terminal: terminal,
    sends:
      run.status === 'succeeded'
        ? [{ send_id: `SND-${run.run_id}`, status: 'skipped', sent_at: run.ended_at ?? null, recipient: null }]
        : [],
    steps: stepsFor(run, f, failedNode),
    last_heartbeat_at: terminal ? (run.ended_at ?? null) : new Date().toISOString(),
    is_stalled: false,
    eta_s: sim ? Math.max(1, Math.round(((1 - f) * sim.durationMs) / 1000)) : null,
  };
}

// ---------------------------------------------------------------- rows

const DISPOSITIONS = new Map<string, RowDisposition>(); // `${control}|${identity_key}|${rule}`
const countFor = (n: number, ri: number, r: number) => (n > ri ? Math.floor((n - 1 - ri) / r) + 1 : 0);

function blocksOf(run: ExecutionSummary): { status: string; n: number }[] {
  return [
    { status: 'ko', n: run.n_ko ?? 0 },
    { status: 'pending', n: run.n_pending ?? 0 },
    { status: 'ok', n: run.n_ok ?? 0 },
  ];
}

function makeRow(run: ExecutionSummary, status: string, j: number): JudgedRow {
  const rules = rulesOf(run.control_id);
  const rule = rules[j % rules.length];
  const sec = Math.floor(j / rules.length);
  const { cols, values, source } = identityOf(run.control_id, sec);
  const identity_key = cols.map((c) => String(values[c])).join('|');
  const seeded: RowDisposition | null =
    status === 'ko' && sec % 11 === 3
      ? { judgment: 'accepted', author: 'lea.bernard@hermes.local', date: '2026-11-20' }
      : status === 'pending' && sec % 13 === 5
        ? { judgment: 'to_follow', author: 'marc.petit@hermes.local', date: '2026-11-28' }
        : null;
  return {
    identity_key,
    identity: values,
    source,
    control_status: status,
    control_rule: rule,
    control_detail: status === 'ok' ? null : detailFor(rule, sec),
    disposition: DISPOSITIONS.get(`${run.control_id}|${identity_key}|${rule}`) ?? seeded,
  };
}

/** Rows are ordered KO, then pending, then OK; inside a block, row j has rule j % R. */
function pageRows(run: ExecutionSummary, status: string | null, ruleName: string | null, offset: number, limit: number) {
  const rules = rulesOf(run.control_id);
  const ri = ruleName ? rules.indexOf(ruleName) : -1;
  if (ruleName && ri < 0) return { total: 0, rows: [] as JudgedRow[] };
  const rows: JudgedRow[] = [];
  let total = 0;
  for (const b of blocksOf(run).filter((x) => !status || x.status === status)) {
    const count = ri < 0 ? b.n : countFor(b.n, ri, rules.length);
    for (let k = Math.max(0, offset - total); k < count && rows.length < limit; k++)
      rows.push(makeRow(run, b.status, ri < 0 ? k : ri + k * rules.length));
    total += count;
  }
  return { total, rows };
}

function rulesSummary(run: ExecutionSummary): RuleSummary[] {
  const rules = rulesOf(run.control_id);
  return rules.map((rule, ri) => {
    const n_ko = countFor(run.n_ko ?? 0, ri, rules.length) + countFor(run.n_pending ?? 0, ri, rules.length);
    const n_ok = countFor(run.n_ok ?? 0, ri, rules.length);
    const n_total = n_ok + n_ko;
    return {
      rule_name: rule,
      n_ok,
      n_ko,
      n_total,
      pct_ko: n_total ? Math.round((n_ko / n_total) * 1000) / 10 : 0,
      expected_value: EXPECTED[rule] ?? null,
      current_value: n_ko ? detailFor(rule, ri) : null,
    };
  });
}

function sectionsSummary(run: ExecutionSummary): SectionSummary[] {
  if (run.control_id !== 'section_setting') return [];
  const rules = SS_RULES;
  const ko = run.n_ko ?? 0;
  const pending = run.n_pending ?? 0;
  const count = Math.ceil(Math.max(ko, pending, run.n_ok ?? 0) / rules.length);
  const out: SectionSummary[] = [];
  for (let s = 0; s < count; s++) {
    const { cols, values } = identityOf(run.control_id, s);
    const ruleResults = rules.map((rule, ri) => {
      const j = s * rules.length + ri;
      const n = (j < ko ? 1 : 0) + (j < pending ? 1 : 0);
      return { rule_name: rule, status: n ? 'ko' : 'ok', n_ko: n, detail: n ? detailFor(rule, s) : null };
    });
    const expected = ['HP', 'CMF', 'CMFR', 'PnL-BS-EQD'][s % 4];
    out.push({
      identity: values,
      identity_key: cols.map((c) => String(values[c])).join('|'),
      rules: ruleResults,
      n_ko_total: ruleResults.reduce((sum, r) => sum + r.n_ko, 0),
      unit_manager: s % 9 === 4 ? null : MANAGERS[s % MANAGERS.length],
      section_manager: s % 7 === 2 ? null : MANAGERS[(s + 3) % MANAGERS.length],
      service_actual: s % 5 === 1 ? ['CMF', 'HP', 'CMFR'][s % 3] : expected,
      service_expected: expected,
      area: ['EMEA', 'AMER', 'APAC'][s % 3],
    });
  }
  return out.sort((a, b) => b.n_ko_total - a.n_ko_total || a.identity_key.localeCompare(b.identity_key));
}

// ---------------------------------------------------------------- dossier

function hash(text: string): number {
  let h = 2166136261;
  for (const ch of text) h = Math.imul(h ^ ch.charCodeAt(0), 16777619);
  return h >>> 0;
}
const hex = (seed: string, len: number) => {
  let out = '';
  for (let i = 0; out.length < len; i++) out += hash(`${seed}:${i}`).toString(16).padStart(8, '0');
  return out.slice(0, len);
};

const TAXONOMY = [
  ['Overheads', 'IT services'],
  ['Overheads', 'Facilities'],
  ['Personnel', 'Bonus accrual'],
  ['Revenue', 'Fee income'],
  ['Provisions', 'Litigation'],
];

function auditDetail(run: ExecutionSummary, identityKey: string, ruleName: string | null, offset: number, limit: number) {
  if (run.control_id !== CATEGORIZATION) return { trace_available: false, identity_key: identityKey, rule_name: ruleName };
  const h = hash(identityKey);
  const uid = `ru_${hex(identityKey, 12)}`;
  const [macro, sub] = TAXONOMY[h % TAXONOMY.length];
  const [, histSub] = TAXONOMY[(h + 1) % TAXONOMY.length];
  const aiConfidence = 0.55 + (h % 40) / 100;
  const ev = (id: string, stage: string, rank: number, type: string, strategy: string, dimension: string, statut: string, proposal: string | null, attributed: boolean, preuve: Record<string, unknown>) => ({
    evaluation_id: `${uid}-${id}`,
    row_uid: uid,
    etape_id: stage,
    etape_rang: rank,
    etape_type: type,
    strategie: strategy,
    strategie_version: '2026.11',
    rang: dimension === 'macro' ? 1 : 2,
    dimension,
    statut,
    champs_proposes: proposal ? [dimension] : [],
    champs_attribues: attributed ? [dimension] : [],
    macro_proposee: dimension === 'macro' ? proposal : null,
    sous_macro_proposee: dimension === 'sous_macro' ? proposal : null,
    raison: '',
    contexte_ref: null,
    attribution_effective: attributed,
    preuve,
  });
  const all = [
    ev('r1m', 'regles_1', 1, 'regles', 'rules_priority_1', 'macro', 'proposee', macro, true, {
      regle_id: `R1-${100 + (h % 60)}`,
      regle_version: 'v004',
      passe: 'rules_1',
      tests_executes_json: '[{"path":"account","operator":"starts_with","matched":true}]',
    }),
    ev('r1s', 'regles_1', 1, 'regles', 'rules_priority_1', 'sous_macro', 'sans_resultat', null, false, {
      regle_id: `R1-${100 + (h % 60)}`,
      passe: 'rules_1',
      tests_executes_json: '[{"path":"label","operator":"contains","matched":false}]',
    }),
    ev('q1s', 'historique_q1', 2, 'historique', 'q1_history', 'sous_macro', 'ambigu', histSub, false, {
      normalisation_version: 'n3',
      nombre_correspondances: 2 + (h % 4),
      resolution: 'ambigu',
      politique_selection: 'unique_only',
    }),
    ev('ias', 'arbitrage_ia', 3, 'ia', 'llm_arbitration', 'sous_macro', aiConfidence >= 0.75 ? 'acceptee' : 'rejetee', sub, aiConfidence >= 0.75, {
      fournisseur: 'internal-gateway',
      modele: 'hermes-cat-2',
      prompt_version: 'p7',
      tentative: 1,
      seuil: 0.75,
      confiance: Math.round(aiConfidence * 100) / 100,
      issue_technique: 'succes',
      decision: aiConfidence >= 0.75 ? 'acceptee' : 'rejetee',
    }),
  ];
  const subAttributed = aiConfidence >= 0.75;
  const ordinal = 400 + (h % 5000);
  return {
    trace_available: true,
    execution_id: run.run_id,
    identity_key: identityKey,
    rule_name: ruleName,
    ligne: {
      row_uid: uid,
      source: 'synthese_od',
      role: 'ecriture',
      fichier_capture_ref: `capture/${run.run_id}/synthese_od.xlsx`,
      feuille_reelle: 'OD',
      ordinal_enregistrement: ordinal,
      ligne_physique: ordinal + 1,
      type_coordonnee: 'excel_row',
      cle_metier_hash: hex(`${identityKey}:key`, 64),
      cle_metier_disponible: true,
      cle_metier_ambigue: false,
      admission: 'admise',
    },
    resultat: {
      row_uid: uid,
      statut: subAttributed ? 'categorise' : 'a_revoir',
      macro_automatique: macro,
      sous_macro_automatique: subAttributed ? sub : null,
      macro_evaluation_id: `${uid}-r1m`,
      sous_macro_evaluation_id: subAttributed ? `${uid}-ias` : null,
      macro_origine: 'RULE',
      sous_macro_origine: subAttributed ? 'AI' : null,
      macro_etape_id: 'regles_1',
      sous_macro_etape_id: subAttributed ? 'arbitrage_ia' : null,
    },
    preuves_finales: {
      macro: {
        execution_id: run.run_id,
        row_uid: uid,
        evaluation_id: `${uid}-r1m`,
        origine: 'RULE',
        etape_id: 'regles_1',
        provenance_ref: `prov/${hex(uid, 16)}`,
      },
      sous_macro: {
        execution_id: run.run_id,
        row_uid: uid,
        evaluation_id: subAttributed ? `${uid}-ias` : null,
        origine: subAttributed ? 'AI' : null,
        etape_id: subAttributed ? 'arbitrage_ia' : null,
      },
    },
    evaluations: { total: all.length, limit, offset, items: all.slice(offset, offset + limit) },
    liens: {
      total: 1,
      limit,
      offset: 0,
      items: [
        {
          lien_id: `${uid}-l1`,
          etape_id: 'historique_q1',
          dimension: 'sous_macro',
          row_uid_source: `ru_${hex(`${identityKey}:hist`, 12)}`,
          row_uid_cible: uid,
          role_ligne: 'beneficiaire',
        },
      ],
    },
  };
}

// ---------------------------------------------------------------- artifacts

function artifactsOf(run: ExecutionSummary): ArtifactEntry[] {
  if (!TERMINAL.has(run.status)) return [];
  const log = { name: 'run.log', path: 'run.log', size: 48_312 + (hash(run.run_id) % 9000), is_dir: false };
  if (run.status === 'failed')
    return [log, { name: 'diagnostics.json', path: 'diagnostics.json', size: 3_904, is_dir: false }];
  const rows = run.n_rows ?? 0;
  return [
    { name: `${run.control_id}_${run.control_version}_report.xlsx`, path: 'report.xlsx', size: 120_000 + rows * 42, is_dir: false },
    { name: 'processed.parquet', path: 'processed.parquet', size: 60_000 + rows * 31, is_dir: false },
    log,
    { name: 'audit', path: 'audit', size: null, is_dir: true },
  ];
}

// ---------------------------------------------------------------- rerun

const OPTIONAL_SOURCES = new Set(['excluded_sections', 'ematch_correction_details', 'mapping_app_description']);
const IDEMPOTENCY = new Map<string, string>(); // key → new run id

function rerunContext(run: ExecutionSummary): RerunContext {
  const control = MOCK_CONTROLS.find((c) => c.control_id === run.control_id);
  const names = control?.source_names ?? Object.keys(run.sources);
  const month = (run.control_date ?? run.started_at ?? '2026-12').slice(0, 7);
  const categorization = run.control_id === CATEGORIZATION;
  const sources: RerunSourceContext[] = names.map((name, i) => {
    const required = !OPTIONAL_SOURCES.has(name);
    const state: RerunSourceContext['state'] = categorization
      ? 'available'
      : name === 'excluded_sections'
        ? 'missing'
        : run.control_id === 'section_setting' && i === 1
          ? 'unverifiable'
          : run.control_id === 'section_setting' && i === 3
            ? 'changed'
            : 'available';
    const selected = state !== 'missing';
    return {
      source_name: name,
      required,
      mode: 'excel',
      sheet: null,
      required_sheets: [],
      physical_source: name,
      historical_selected: selected,
      filename: selected ? `${name}_${month}.${name === 'rpg_fdi' ? 'csv' : 'xlsx'}` : null,
      state,
      reason:
        state === 'changed'
          ? 'Physical input SHA-256 differs from historical fingerprints'
          : state === 'unverifiable'
            ? 'Historical SHA-256 is absent'
            : state === 'missing'
              ? 'No historical selection'
              : null,
    };
  });
  const ack = (code: string, message: string, source_name: string | null = null) => ({
    code,
    message,
    source_name,
    requires_acknowledgement: true,
  });
  const warnings = categorization
    ? [ack('full_execution', 'Full execution and configured actions will run again; LLM results are not deterministic.')]
    : [
        ack('full_execution', 'Full ingestion, reports and configured actions will run again.'),
        ack('dependencies', 'Active dispositions, engine and unpinned dependencies may have changed.'),
        ...sources
          .filter((s) => s.state === 'unverifiable')
          .map((s) => ack(`unverifiable:${s.source_name}`, 'Reuse has no historical fingerprint to verify.', s.source_name)),
      ];
  return {
    parent_run_id: run.run_id,
    control_id: run.control_id,
    control_version: run.control_version,
    control_date: run.control_date ?? null,
    context_token: hex(`ctx:${run.run_id}`, 64),
    sources,
    blockers: sources
      .filter((s) => (s.state === 'missing' || s.state === 'changed') && (s.required || s.historical_selected))
      .map((s) => ({
        code: 'source_choice_required',
        message: 'Replace this input, or explicitly remove it if optional.',
        source_name: s.source_name,
        requires_acknowledgement: false,
      })),
    warnings,
    execution_manifest: categorization ? { schema_version: 1, rules_source: 'mapping' } : null,
    rules_source: categorization ? 'mapping' : null,
    replay_available: categorization,
  };
}

function submitRerun(parentId: string, body: RerunRequest) {
  const parent = findRun(parentId);
  if (!parent) return fail(404, { code: 'RUN_NOT_FOUND', message: 'Origin execution not found' });
  if (!TERMINAL.has(parent.status))
    return fail(409, { code: 'ORIGIN_NOT_TERMINAL', message: 'Only succeeded or failed executions can be rerun' });
  const ctx = rerunContext(parent);
  const replayed = IDEMPOTENCY.get(body?.idempotency_key);
  if (replayed) {
    const run = findRun(replayed);
    return reply(202, { run_id: replayed, control_id: parent.control_id, control_version: parent.control_version, status: run?.status ?? 'queued', warnings: ctx.warnings });
  }
  if (body?.context_token !== ctx.context_token)
    return fail(409, { code: 'RERUN_CONTEXT_CHANGED', message: 'Origin inputs or historical version changed; refresh preparation' });
  const inline = (body.rules_source ?? ctx.rules_source) === 'inline';
  const expected = ctx.sources.filter((s) => !(inline && s.source_name === MAPPING_SOURCE));
  const given = body.sources ?? {};
  if (Object.keys(given).sort().join() !== expected.map((s) => s.source_name).sort().join())
    return fail(422, { code: 'INVALID_SOURCE_CHOICES', message: 'Provide exactly one explicit choice for each historical source' });
  const required = new Set(ctx.warnings.filter((w) => !w.source_name).map((w) => w.code));
  for (const s of expected) {
    const choice = given[s.source_name];
    if (choice.action === 'remove' && s.required)
      return fail(422, { code: 'REQUIRED_SOURCE', message: 'A required source cannot be removed', source_name: s.source_name });
    if (choice.action === 'reuse' && !(s.filename && (s.state === 'available' || s.state === 'unverifiable')))
      return fail(409, { code: 'SOURCE_NOT_REUSABLE', message: 'Refresh context and replace or remove this source', source_name: s.source_name });
    if (choice.action === 'replace' && !choice.filename)
      return fail(422, { code: 'INVALID_INPUT_REFERENCE', message: 'Replacement filename is required' });
    if (choice.action === 'reuse' && s.state === 'unverifiable') required.add(`unverifiable:${s.source_name}`);
  }
  const acked = new Set(body.acknowledged_warnings ?? []);
  const missing = [...required].filter((code) => !acked.has(code));
  if (missing.length)
    return fail(422, { code: 'WARNINGS_NOT_ACKNOWLEDGED', message: 'Acknowledge required warnings before confirming', warnings: missing });

  const runId = `01M9RR${hex(body.idempotency_key, 6).toUpperCase()}`;
  const ok = parent.n_ok ?? 1200;
  const ko = parent.n_ko ?? 340;
  const pending = parent.n_pending ?? 25;
  MOCK_EXECUTIONS.unshift({
    run_id: runId,
    control_id: parent.control_id,
    control_version: parent.control_version,
    control_date: body.control_date ?? parent.control_date ?? null,
    launched_by: MOCK_USER.email ?? null,
    launched_by_name: MOCK_USER.name ?? null,
    parent_run_id: parent.run_id,
    status: 'queued',
    current_node: null,
    sources: parent.sources,
    status_counts: {},
    n_rows: null,
    n_ok: null,
    n_ko: null,
    n_pending: null,
    n_new_ko: null,
    duration_s: 0,
    send_status: null,
    report_format: null,
    excel_available: false,
    started_at: new Date().toISOString(),
    ended_at: null,
    error: null,
    audit_available: false,
  });
  IDEMPOTENCY.set(body.idempotency_key, runId);
  simulate(runId, 12000, finalCounts(ok, ko, pending, Math.round(ko * 0.04)));
  return reply(202, { run_id: runId, control_id: parent.control_id, control_version: parent.control_version, status: 'queued', warnings: ctx.warnings });
}

// ---------------------------------------------------------------- uploads (shared with the launch drawer)

const CHUNKED = new Map<string, { filename: string; size: number }>();
const uploaded = (name: string, size: number) => reply(201, { name, size, modified_at: new Date().toISOString() });
const formFile = (body: unknown): File | null => (body instanceof FormData ? (body.get('file') as File | null) : null);

// ---------------------------------------------------------------- routes

export const executionsMocks: MockRoute[] = [
  {
    method: 'GET',
    path: /^\/executions\/([^/]+)$/,
    handle: ({ params: [id] }) => {
      const run = findRun(id);
      return run ? detailOf(run) : notFound(id);
    },
  },
  {
    method: 'DELETE',
    path: /^\/executions\/([^/]+)$/,
    handle: ({ params: [id] }) => {
      const index = MOCK_EXECUTIONS.findIndex((e) => e.run_id === id);
      if (index < 0) return notFound(id);
      const run = MOCK_EXECUTIONS[index];
      if (!TERMINAL.has(run.status))
        return fail(409, `Execution ${id} is ${run.status}; only succeeded or failed executions can be deleted`);
      MOCK_EXECUTIONS.splice(index, 1);
      SIMS.delete(id);
      return reply(204, null);
    },
  },
  {
    method: 'GET',
    path: /^\/executions\/([^/]+)\/rerun-context$/,
    handle: ({ params: [id] }) => {
      const run = findRun(id);
      if (!run) return fail(404, { code: 'RUN_NOT_FOUND', message: 'Origin execution not found' });
      if (!TERMINAL.has(run.status))
        return fail(409, { code: 'ORIGIN_NOT_TERMINAL', message: 'Only succeeded or failed executions can be rerun' });
      return rerunContext(run);
    },
  },
  {
    method: 'POST',
    path: /^\/executions\/([^/]+)\/rerun$/,
    handle: ({ params: [id], body }) => submitRerun(id, body as RerunRequest),
  },
  {
    method: 'GET',
    path: /^\/executions\/([^/]+)\/artifacts$/,
    handle: ({ params: [id] }) => {
      const run = findRun(id);
      return run ? artifactsOf(run) : notFound(id);
    },
  },
  {
    method: 'GET',
    path: /^\/executions\/([^/]+)\/rows$/,
    handle: ({ params: [id], query }) => {
      const run = findRun(id);
      if (!run) return notFound(id);
      if (run.status !== 'succeeded')
        return fail(404, 'aucune ligne jugée pour ce run : le nœud process_control n\'a pas abouti');
      const limit = Math.min(500, Math.max(1, Number(query.get('limit') ?? 100)));
      const offset = Math.max(0, Number(query.get('offset') ?? 0));
      const { total, rows } = pageRows(run, query.get('status'), query.get('rule_name'), offset, limit);
      return {
        run_id: run.run_id,
        control_id: run.control_id,
        control_version: run.control_version,
        identity_columns: identityOf(run.control_id, 0).cols,
        total,
        limit,
        offset,
        rows,
      };
    },
  },
  {
    method: 'GET',
    path: /^\/executions\/([^/]+)\/rows\/([^/]+)\/audit-detail$/,
    handle: ({ params: [id, key], query }) => {
      const run = findRun(id);
      if (!run) return notFound(id);
      const limit = Math.min(500, Math.max(1, Number(query.get('limit') ?? 50)));
      return auditDetail(run, key, query.get('rule_name'), Math.max(0, Number(query.get('evaluations_offset') ?? 0)), limit);
    },
  },
  {
    method: 'POST',
    path: /^\/executions\/([^/]+)\/rows\/([^/]+)\/disposition$/,
    handle: ({ params: [id, key], body }) => {
      const run = findRun(id);
      if (!run) return notFound(id);
      const b = (body ?? {}) as Partial<Disposition>;
      if (!b.rule_name || !['accepted', 'rejected', 'to_follow'].includes(String(b.judgment)) || !b.reason?.trim() || !b.author?.trim())
        return fail(422, 'rule_name, judgment, reason and author are required');
      const dkey = `${run.control_id}|${key}|${b.rule_name}`;
      if (DISPOSITIONS.has(dkey)) return fail(409, `An active disposition already exists for ${key} / ${b.rule_name}`);
      const now = new Date().toISOString();
      DISPOSITIONS.set(dkey, { judgment: String(b.judgment), author: b.author, date: now.slice(0, 10) });
      const created: Disposition = {
        disposition_id: `01M9DSP${hex(dkey, 7).toUpperCase()}`,
        control_id: run.control_id,
        identity_key: key,
        rule_name: b.rule_name,
        judgment: String(b.judgment),
        reason: b.reason,
        author: b.author,
        reason_category: b.reason_category ?? null,
        created_at: now,
        revoked_at: null,
        control_version_at_disposition: run.control_version,
        run_id_at_disposition: run.run_id,
        valid_from_period: (run.control_date ?? now).slice(0, 7),
        valid_until_period: null,
      };
      return reply(201, created);
    },
  },
  {
    method: 'GET',
    path: /^\/executions\/([^/]+)\/rules-summary$/,
    handle: ({ params: [id] }) => {
      const run = findRun(id);
      if (!run) return notFound(id);
      return run.status === 'succeeded' ? rulesSummary(run) : fail(404, 'aucune ligne jugée pour ce run');
    },
  },
  {
    method: 'GET',
    path: /^\/executions\/([^/]+)\/sections-summary$/,
    handle: ({ params: [id] }) => {
      const run = findRun(id);
      if (!run) return notFound(id);
      return run.status === 'succeeded' ? sectionsSummary(run) : [];
    },
  },

  // Inputs and source checks used by the rerun dialog (the launch drawer may answer first).
  {
    method: 'POST',
    path: /^\/inputs$/,
    handle: ({ body }) => {
      const file = formFile(body);
      return file ? uploaded(file.name, file.size) : fail(422, 'file is required');
    },
  },
  {
    method: 'POST',
    path: /^\/inputs\/upload\/init$/,
    handle: ({ body }) => {
      const upload_id = `up_${hex(`${body?.filename}:${Date.now()}`, 12)}`;
      CHUNKED.set(upload_id, { filename: String(body?.filename ?? 'upload.xlsx'), size: Number(body?.total_size ?? 0) });
      return { upload_id, chunk_size: 5 * 1024 * 1024 };
    },
  },
  {
    method: 'POST',
    path: /^\/inputs\/upload\/([^/]+)\/chunk$/,
    handle: ({ params: [id] }) => (CHUNKED.has(id) ? { received: true } : fail(404, 'unknown upload')),
  },
  {
    method: 'POST',
    path: /^\/inputs\/upload\/([^/]+)\/complete$/,
    handle: ({ params: [id] }) => {
      const up = CHUNKED.get(id);
      if (!up) return fail(404, 'unknown upload');
      CHUNKED.delete(id);
      return uploaded(up.filename, up.size);
    },
  },
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/validate-source$/,
    handle: ({ body }) => {
      const invalid = /invalid|wrong/i.test(String(body?.filename ?? ''));
      return {
        ok: !invalid,
        errors: invalid ? [`Sheet "Data" not found in ${body?.filename}`] : [],
        warnings: invalid ? [] : ['3 empty rows were ignored'],
        sheets_found: invalid ? ['Sheet1'] : ['Data'],
        sheets_required: ['Data'],
        size_mb: 1.8,
        n_rows: invalid ? null : 4211,
      };
    },
  },
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/dry-run$/,
    handle: ({ params: [id], body }) => ({
      control_id: id,
      version: body?.version ?? 'v001',
      n_rows_sampled: 200,
      columns: identityOf(id, 0).cols,
      missing_rule_columns: [],
      missing_identity_columns: [],
      ok: true,
    }),
  },
];
