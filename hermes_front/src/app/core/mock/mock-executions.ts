import { HttpParams } from '@angular/common/http';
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
import { MOCK_CONTROLS, MOCK_EXECUTIONS, MOCK_OD_RULES, MOCK_USER, mockChosenCampaign } from './fixtures';
import { MockReply, MockRoute, fail, reply } from './mock-types';

/*
 * Executions area: run detail with live progress, rows, summaries, dossiers, dispositions,
 * rerun. Rows are computed from the run counters (no materialized arrays), so even the
 * 218 k-row runs page instantly. /categorization-evaluations/* belongs to mock-evaluations.ts.
 */

// `halted`: a fused run stopped after its enrichment, waiting for the choice of its categorization steps
// (and, with coherence KO, for the decision to continue or rerun).
const TERMINAL = new Set(['succeeded', 'failed', 'halted']);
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
const OD_RULES = MOCK_OD_RULES.map((r) => r.name);
/** Written descriptions travel in the rules summary, as Rule.description does in the real back. */
const RULE_DESCRIPTIONS = new Map(MOCK_OD_RULES.map((r) => [r.name, r.description]));
/** Columns each rule tests, as the rules summary of the back gives them: the link to the origins of its anomalies. */
const RULE_COLUMNS = new Map(MOCK_OD_RULES.map((r) => [r.name, [...new Set([...(r.any_of ?? []), ...(r.all_of ?? [])].map((c) => c.column))]]));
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
  section_non_referencee: (i) => `Section SEC${4100 + (i % 60)}: Section_T_NT = ${['NT', 'Missing'][i % 2]}`,
  pci_manquant: (i) =>
    i % 3 === 0
      ? `Account ${6061000 + (i % 37) * 100}: PCI classification Missing`
      : `Account ${6061000 + (i % 37) * 100}: typology ${['TECHNICAL', 'DECLARATIVE'][i % 2]} instead of STANDARD`,
  type_entree_manquant: (i) => `No entry type for writing typology ${['AJ', 'RC', 'PR'][i % 3]}`,
  departement_manquant: (i) => `Operator u${String(20000 + (i % 400)).padStart(6, '0')} not found in the operator mapping`,
  bu_manquante: (i) => `No BU3 / BU5 for section SEC${4100 + (i % 60)}`,
  description_application_manquante: (i) => `No description for application APP-${['GL', 'TRD', 'PAY', 'REC'][i % 4]}`,
};
const EXPECTED: Record<string, string> = {
  service_incorrect: 'service_actual = service_expected',
  unit_mgr_missing: 'unit_mgr_actual is not empty',
  section_mgr_missing: 'section_mgr_actual is not empty',
  financing_tick_inconsistent: 'financing_tick matches section type',
  low_confidence_ai: 'confidence ≥ 0.75',
  section_non_referencee: 'Section_T_NT = T',
  pci_manquant: 'PCI classified, Account_Typology = STANDARD',
  departement_manquant: 'operator found in the mapping',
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

// ---------------------------------------------------------------- fused runs (enrichment then categorization)

const ENRICHMENT = 'od_data_generation';
type Fusion = {
  phase: string;
  enrichment_control_id: string;
  enrichment_version: string;
  gate?: { reason: string; ko: number; escalated: string[]; available: Record<string, boolean> };
  /** Written when the run is resumed: the chosen steps. A run that has them has gone through its gate. */
  steps?: { selection: Record<string, boolean> };
  accepted?: Record<string, unknown>;
};
/** The categorization steps, in their order; the first one is always played. */
const STEP_ORDER = ['rules_pass1', 'rules_pass2', 'q1', 'ml', 'ai', 'preexisting'];
/** A fused run that went through its gate: resumed with chosen steps (or, before the gate existed, accepted). */
const resumed = (fusion: Fusion | null): boolean => !!(fusion?.steps || fusion?.accepted);
const fusionOf = (run: ExecutionSummary): Fusion | null => (run.transform_metrics?.['fusion'] as Fusion | undefined) ?? null;
const enrichmentCounts = (run: ExecutionSummary): Record<string, number> =>
  ((run.transform_metrics?.['enrichment'] as { status_counts?: Record<string, number> } | undefined)?.status_counts ?? {});

/**
 * The run as the read routes see it for a phase (`fused_run.phase_view` of the back): by default the categorization
 * when the run has reached it, else the enrichment. The enrichment view carries the enrichment control and counts.
 */
function phaseView(run: ExecutionSummary, phase: string | null): ExecutionSummary | MockReply {
  const fusion = fusionOf(run);
  if (!fusion) return phase ? fail(404, "Ce run n'a pas de phase : ce n'est pas un run fusionné.") : run;
  const reached = fusion.phase === 'categorization';
  const wanted = phase ?? (reached ? 'categorization' : 'enrichment');
  if (wanted === 'categorization') return reached ? run : fail(404, "Ce run n'a pas atteint la catégorisation.");
  if (wanted !== 'enrichment') return fail(404, `Phase inconnue : '${phase}'.`);
  const { ok = 0, ko = 0, pending = 0 } = enrichmentCounts(run);
  const judged = ok + ko + pending > 0;
  return {
    ...run,
    control_id: fusion.enrichment_control_id,
    control_version: fusion.enrichment_version,
    // The enrichment has its judged rows as soon as it has finished, whatever became of the run.
    status: judged ? 'succeeded' : run.status,
    status_counts: { ok, ko, pending },
    n_rows: ok + ko + pending,
    n_ok: ok,
    n_ko: ko,
    n_pending: pending,
  };
}

/** The run of `id` for the phase asked in the query, or the 404 to answer. */
function readRun(id: string, phase: string | null): ExecutionSummary | MockReply {
  const run = findRun(id);
  return run ? phaseView(run, phase) : notFound(id);
}

const FUSED_STEPS: [string, string][] = [
  ['enrichment', 'Enrichissement'],
  ['enrichment/data_ingestion', 'Lecture des sources'],
  ['enrichment/data_transformation', 'Enrichissement des écritures'],
  ['enrichment/process_control', 'Contrôles de cohérence'],
  ['enrichment/action', "Fichiers d'enrichissement"],
  ['categorization', 'Catégorisation'],
  ['categorization/data_ingestion', 'Lecture de la synthèse'],
  ['categorization/data_transformation', 'Règles, Q-1, ML, IA'],
  ['categorization/process_control', 'Contrôle'],
  ['categorization/action', 'Restitution'],
];

/** Time a fused run of the demo waits at its gate before its categorization starts. */
const GATE_WAIT_MS = 5 * 60_000;

/** The ten planned steps of a fused run, from how far each phase has gone (0 to 1). */
function fusedSteps(run: ExecutionSummary, enrichment: number, categorization: number): StepProgress[] {
  const started = run.started_at ?? null;
  const steps: StepProgress[] = [];
  const nodeStatus = (f: number, i: number): string => {
    const start = i === 0 ? 0 : NODE_END[i - 1];
    return f >= NODE_END[i] ? 'done' : f > start || (f === start && f > 0) ? 'running' : 'pending';
  };
  FUSED_STEPS.forEach(([key, label], ordinal) => {
    const [phase, node] = key.split('/');
    const f = phase === 'enrichment' ? enrichment : categorization;
    const i = node ? NODES.indexOf(node as (typeof NODES)[number]) : -1;
    const status = node ? nodeStatus(f, i) : f >= 1 ? 'done' : f > 0 ? 'running' : 'pending';
    const rows = phase === 'enrichment' ? 4982 : 1728;
    const counted = node === 'data_transformation';
    steps.push({
      step_key: key,
      parent_key: node ? phase : null,
      ordinal,
      label,
      status,
      done: counted ? (status === 'done' ? rows : status === 'running' ? Math.round(rows * 0.4) : 0) : 0,
      total: counted ? rows : null,
      unit: counted ? 'lignes' : null,
      started_at: status === 'pending' ? null : started,
      updated_at: status === 'pending' ? null : started,
      ended_at: status === 'done' ? started : null,
      message: null,
    });
  });
  // Times of the pipeline nodes: each starts when the previous one ends, a share of the run's duration each; the
  // categorization starts after the wait at the gate. Enough for the page to say how long each phase took.
  const origin = Date.parse(started ?? '');
  if (!Number.isNaN(origin)) {
    const total = (run.duration_s ?? 420) * 1000;
    const shares: Record<string, number> = { data_ingestion: 0.1, data_transformation: 0.6, process_control: 0.2, action: 0.1 };
    const span = { enrichment: [0, total * 0.6], categorization: [total * 0.6 + GATE_WAIT_MS, total * 0.4] };
    for (const phase of ['enrichment', 'categorization'] as const) {
      let cursor = origin + span[phase][0];
      for (const step of steps.filter((s) => s.parent_key === phase)) {
        const end = cursor + span[phase][1] * shares[step.step_key.split('/')[1]];
        if (step.status !== 'pending') step.started_at = step.updated_at = new Date(cursor).toISOString();
        if (step.status === 'done') step.ended_at = new Date(end).toISOString();
        cursor = end;
      }
    }
  }
  const transformation = steps.find((s) => s.step_key === 'categorization/data_transformation')!;
  if (transformation.status !== 'pending')
    steps.push({
      ...transformation,
      step_key: 'categorization/data_transformation/rules_pass1',
      parent_key: 'categorization/data_transformation',
      ordinal: steps.length,
      label: 'Règles, passe 1',
    });
  return steps;
}

/**
 * POST /executions/{id}/continue: the categorization of a halted run starts, once, with the chosen steps
 * (`{ steps: { step: checked } }`; without a choice, pass 1 alone). As the back does: 422 for a choice that makes
 * no sense, 409 for a step this run cannot play; the KO are recorded as accepted only when there are some.
 */
function continueRun(id: string, body: unknown): MockReply | ExecutionSummary {
  const run = findRun(id);
  if (!run) return notFound(id);
  const fusion = fusionOf(run);
  if (!fusion || run.status !== 'halted') return fail(409, "Seul un run arrêté à l'enrichissement peut être repris.");
  const requested = ((body as { steps?: unknown } | null)?.steps ?? {}) as Record<string, unknown>;
  const unknown = Object.keys(requested).filter((step) => !STEP_ORDER.includes(step) || typeof requested[step] !== 'boolean');
  if (unknown.length) return fail(422, `Étape inconnue ou valeur invalide : ${unknown.join(', ')}.`);
  if (requested['rules_pass1'] === false) return fail(422, 'La passe 1 ne peut pas être décochée.');
  const selection = Object.fromEntries(STEP_ORDER.map((step) => [step, step === 'rules_pass1' || requested[step] === true]));
  const refused = STEP_ORDER.filter((step) => selection[step] && fusion.gate?.available[step] === false);
  if (refused.length) return fail(409, `Étape indisponible pour cette exécution : ${refused.join(', ')}.`);
  const who = { by: MOCK_USER.sub ?? null, by_name: MOCK_USER.name ?? null, at: new Date().toISOString() };
  const ko = enrichmentCounts(run)['ko'] ?? 0;
  run.transform_metrics = {
    ...run.transform_metrics,
    fusion: { ...fusion, steps: { selection, ...who }, ...(ko > 0 ? { accepted: { ...who, ko } } : {}) },
  };
  run.status = 'queued';
  run.ended_at = null;
  simulate(id, 14000, finalCounts(1493, 204, 31, 204));
  return run;
}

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
      const fusion = fusionOf(run);
      if (fusion && !resumed(fusion) && run.transform_metrics?.['halts']) {
        // A fused run stops after its enrichment: its steps are chosen there, its coherence KO accepted or fixed.
        const metrics = { ...run.transform_metrics };
        delete metrics['halts'];
        Object.assign(run, { status: 'halted', current_node: null, ended_at: ended.toISOString(), transform_metrics: metrics });
        const launched = MOCK_CONTROLS.find((c) => c.control_id === run.control_id);
        if (launched?.last_execution?.run_id === id) launched.last_execution = { ...launched.last_execution, status: 'halted' };
        SIMS.delete(id);
        continue;
      }
      if (fusion) run.transform_metrics = { ...run.transform_metrics, fusion: { ...fusion, phase: 'categorization' } };
      Object.assign(run, sim.final, { status: 'succeeded', current_node: 'action', ended_at: ended.toISOString() });
      if (fusion?.steps) {
        // With chosen steps the campaign summary says what the categorization filtered and what pass 2 proposed.
        const read = Object.values(enrichmentCounts(run)).reduce((sum, n) => sum + n, 0);
        const judged = (run.n_ok ?? 0) + (run.n_ko ?? 0) + (run.n_pending ?? 0);
        run.transform_metrics = { ...run.transform_metrics, campaign_summary: mockChosenCampaign(Math.max(read, judged), judged) };
      }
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

// ---------------------------------------------------------------- perimeter workbook

/** Categorization runs whose perimeter workbook could not be written, with the recorded cause. */
const PERIMETERS_FAILED = new Map<string, string>([
  ['01M9EXCAT005', 'OSError: [Errno 28] No space left on device'],
]);

function perimetersMetrics(run: ExecutionSummary): ExecutionDetail['transform_metrics'] {
  const cause = PERIMETERS_FAILED.get(run.run_id);
  return cause === undefined
    ? (run.transform_metrics ?? null)
    : { ...run.transform_metrics, perimeters_workbook: { status: 'failed', error: cause } };
}

function regeneratePerimeters(id: string): MockReply | { file: string } {
  const run = findRun(id);
  if (!run) return notFound(id);
  if (run.control_id !== CATEGORIZATION || run.status !== 'succeeded')
    return fail(409, 'seul un run de catégorisation réussi a un classeur des périmètres');
  if (!PERIMETERS_FAILED.has(id))
    return fail(409, 'le classeur des périmètres de ce run existe déjà');
  PERIMETERS_FAILED.delete(id);
  run.excel_available = true;
  return { file: `${run.control_id}_perimeters.xlsx` };
}

function detailOf(run: ExecutionSummary): ExecutionDetail {
  const sim = SIMS.get(run.run_id);
  const failedNode = run.status === 'failed' ? ((run.duration_s ?? 0) < 2 ? 0 : 1) : null;
  const f = sim ? fraction(sim) : run.status === 'succeeded' ? 1 : failedNode !== null ? NODE_END[failedNode] - 0.05 : 0;
  const terminal = TERMINAL.has(run.status);
  const fusion = fusionOf(run);
  // Fused run: how far each phase has gone. A resumed run only has its categorization left; a run that will halt
  // only runs its enrichment; any other simulated run spends half its time in each phase.
  let enriched = 0;
  let categorized = 0;
  if (run.status === 'succeeded') enriched = categorized = 1;
  else if (run.status === 'halted') enriched = 1;
  else if (sim && resumed(fusion)) [enriched, categorized] = [1, f];
  else if (sim && run.transform_metrics?.['halts']) enriched = f;
  else if (sim) [enriched, categorized] = [Math.min(1, f * 2), Math.max(0, f * 2 - 1)];
  const steps = fusion ? fusedSteps(run, enriched, categorized) : stepsFor(run, f, failedNode);
  return {
    ...run,
    current_node: failedNode !== null ? NODES[failedNode] : sim ? NODES[nodeIndex(f)] : (run.current_node ?? null),
    mlflow_trace_url: null,
    is_terminal: terminal,
    sends:
      run.status === 'succeeded'
        ? [{ send_id: `SND-${run.run_id}`, status: 'skipped', sent_at: run.ended_at ?? null, recipient: null }]
        : [],
    steps,
    last_heartbeat_at: terminal ? (run.ended_at ?? null) : new Date().toISOString(),
    is_stalled: false,
    eta_s: sim ? Math.max(1, Math.round(((1 - f) * sim.durationMs) / 1000)) : null,
    transform_metrics: perimetersMetrics(run),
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
      description: RULE_DESCRIPTIONS.get(rule) ?? null,
      columns: RULE_COLUMNS.get(rule) ?? [],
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
  // The OD generation writes its results as CSV only (no Excel workbook). The categorization writes a single
  // workbook, the perimeter one (its Global sheet holds every row): no separate workbook, no CC&C archive.
  const results =
    run.control_id === 'od_data_generation'
      ? [
          { name: 'full_data.csv', path: 'full_data.csv', size: 90_000 + rows * 64, is_dir: false },
          { name: 'synthese_od.csv', path: 'synthese_od.csv', size: 60_000 + rows * 48, is_dir: false },
          // Every value to fix, by source: written when the run has anomalies.
          ...((run.n_ko ?? 0) > 0 ? [{ name: 'anomaly_origins.csv', path: 'anomaly_origins.csv', size: 4_812, is_dir: false }] : []),
        ]
      : run.control_id === CATEGORIZATION
        ? PERIMETERS_FAILED.has(run.run_id)
          ? []
          : [{ name: `${run.control_id}_perimeters.xlsx`, path: 'perimeters.xlsx', size: 150_000 + rows * 64, is_dir: false }]
        : [{ name: `${run.control_id}_${run.control_version}_report.xlsx`, path: 'report.xlsx', size: 120_000 + rows * 42, is_dir: false }];
  return [
    ...results,
    { name: 'processed.parquet', path: 'processed.parquet', size: 60_000 + rows * 31, is_dir: false },
    log,
    { name: 'audit', path: 'audit', size: null, is_dir: true },
  ];
}

// ---------------------------------------------------------------- sources

/** A stable fake SHA-256: runs of the same month read the « same » file, and show the same fingerprint. */
const fakeSha = (text: string) =>
  Array.from({ length: 8 }, (_, i) => (hash(`${text}:${i}`) >>> 0).toString(16).padStart(8, '0')).join('');

function sourcesOf(run: ExecutionSummary) {
  if (!TERMINAL.has(run.status)) return [];
  return rerunContext(run)
    .sources.filter((s) => s.filename)
    .map((s) => ({
      name: s.source_name,
      filename: s.filename!,
      size_bytes: 40_000 + (hash(s.filename!) % 900_000),
      sha256: s.state === 'unverifiable' ? null : fakeSha(s.filename!),
      available: s.state === 'available' || s.state === 'unverifiable',
    }));
}

// ---------------------------------------------------------------- rerun

const OPTIONAL_SOURCES = new Set(['excluded_sections', 'ematch_correction_details', 'mapping_app_description']);
const IDEMPOTENCY = new Map<string, string>(); // key → new run id

function rerunContext(run: ExecutionSummary): RerunContext {
  const control = MOCK_CONTROLS.find((c) => c.control_id === run.control_id);
  const fused = !!fusionOf(run);
  // A plain categorization read the synthesis and the mapping; a fused run, the sources of its launch.
  const names =
    run.control_id === CATEGORIZATION && !fused
      ? ['synthese_od', MAPPING_SOURCE]
      : (control?.source_names ?? Object.keys(run.sources)).filter((name) => !fused || name !== MAPPING_SOURCE);
  const month = (run.control_date ?? run.started_at ?? '2026-12').slice(0, 7);
  // A fused run is rerun from the files of its launch, like any control: no replay of an archived capture.
  const categorization = run.control_id === CATEGORIZATION && !fused;
  const sources: RerunSourceContext[] = names.map((name, i) => {
    const required = !OPTIONAL_SOURCES.has(name) && !(fused && control?.optional_source_names?.includes(name));
    const state: RerunSourceContext['state'] = categorization || fused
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
    // A fused origin gives a fused run again; with other sources, the demo lets it go to the end.
    ...(fusionOf(parent)
      ? {
          transform_metrics: {
            fusion: { ...fusionOf(parent)!, phase: 'enrichment', accepted: undefined },
            enrichment: { ...(parent.transform_metrics?.['enrichment'] as object), status_counts: { ok: 4982, ko: 0, pending: 0 }, n_rows: 4982 },
          },
        }
      : {}),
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

// ---------------------------------------------------------------- rows explorer

/*
 * `/rows-explorer`: every column of a run's judged rows, filtered, sorted and exported like the back
 * does it (DuckDB over the parquet). A run's synthetic columns are built once and cached; the control
 * fields come from makeRow so dispositions recorded in this session show up at once.
 */
type Cell = string | number | boolean | null;
type ColumnKind = 'text' | 'number' | 'date' | 'bool' | 'status' | 'disposition';
interface MockColumn {
  name: string;
  group: string;
  kind: ColumnKind;
  default_visible: boolean;
}
interface MockFilter {
  column: string;
  op: string;
  values?: Cell[];
  value?: string;
  min?: string | number | null;
  max?: string | number | null;
}
interface ExplorerEntry {
  status: string;
  j: number;
  values: Record<string, Cell>;
}
interface ExplorerLine {
  row: JudgedRow;
  values: Record<string, Cell>;
}

const col = (name: string, group: string, kind: ColumnKind = 'text', visible = true): MockColumn => ({
  name,
  group,
  kind,
  default_visible: visible,
});
const CONTROL_COLUMNS: MockColumn[] = [
  col('control_status', 'control', 'status'),
  col('control_rule', 'control'),
  col('control_detail', 'control'),
  col('disposition', 'control', 'disposition'),
];
const SOURCE_COLUMNS: MockColumn[] = [
  col('_source_name', 'source', 'text', false),
  col('_source_sheet', 'source', 'text', false),
  col('_source_row', 'source', 'number', false),
  col('identity_key', 'source', 'text', false),
];
const ME_COLUMNS: MockColumn[] = [
  ...CONTROL_COLUMNS,
  col('macro_category', 'categorization'),
  col('submacro_category', 'categorization'),
  col('categorization_source', 'categorization'),
  col('categorization_confidence', 'categorization', 'number'),
  col('categorization_rationale', 'categorization'),
  col('categorization_review_required', 'categorization', 'bool'),
  col('entry_id', 'entry'),
  col('Document_Nb', 'entry'),
  col('Entity', 'entry'),
  col('Amount BaseCcy M€', 'entry', 'number'),
  col('Base_Ccy', 'entry'),
  col('account', 'entry'),
  col('PCI_Description', 'entry'),
  col('Accounting_Event_Code', 'entry'),
  col('Accounting_Entry_Comment', 'entry'),
  col('Accounting_Date', 'entry', 'date'),
  col('Accounting_Application', 'context'),
  col('Desk', 'context'),
  col('Section', 'context'),
  col('Department', 'context'),
  col('Activity', 'context'),
  col('Account_Typology', 'context'),
  col('Perimeter', 'context'),
  col('Isin', 'other'),
  col('Link_Ref', 'other'),
  col('Closing_Month', 'other'),
  col('rule_macro', 'pipeline', 'text', false),
  col('rule_submacro', 'pipeline', 'text', false),
  col('ai_macro', 'pipeline', 'text', false),
  col('ai_confidence', 'pipeline', 'number', false),
  col('preexisting_macro', 'pipeline', 'text', false),
  col('workflow_status', 'pipeline', 'text', false),
  col('Department_Letter', 'departments', 'text', false),
  col('Department_Code', 'departments', 'text', false),
  col('Department_Label', 'departments', 'text', false),
  col('Department_Group', 'departments', 'text', false),
  ...SOURCE_COLUMNS,
];
const ENTITIES = ['PA01', 'PA02', 'NX03', 'NX05', 'HK01', 'US02'];
const EVENTS = ['RPRISA', 'ORDSOU', 'ACCRUE', 'FXREVL', 'PROVIS', 'RECLAS'];
const COMMENTS = [
  'Frais de courtage T4',
  'Ajustement de valorisation fin de mois',
  'Reprise de provision',
  "Reclassement compte d'attente",
  'Écart de change fin de mois',
  'Refacturation intragroupe',
  null,
];
const DESKS = ['Equity Derivatives', 'Fixed Income', 'Treasury', 'Corporate Center', 'Structured Products'];
const DEPARTMENTS = ['Finance', 'Operations', 'Risk', 'Treasury'];
const SOURCES = ['RULE', 'RULE', 'ML', 'HISTORY', 'MANUAL'];
const EXPLORER_CACHE = new Map<string, ExplorerEntry[]>();

function explorerColumns(controlId: string): MockColumn[] {
  if (controlId.includes('manual_entries')) return ME_COLUMNS;
  const identity = identityOf(controlId, 0).cols.map((c) => col(c, 'entry'));
  return [...CONTROL_COLUMNS, ...identity, ...SOURCE_COLUMNS];
}

function manualEntryValues(sec: number, identity: Record<string, unknown>): Record<string, Cell> {
  const h = hash(`me:${sec}`);
  const r = (k: number) => hash(`me:${sec}:${k}`);
  const [macro, sub] = TAXONOMY[hash(String(identity['entry_id'])) % TAXONOMY.length];
  const source = SOURCES[h % SOURCES.length];
  const confidence = source === 'MANUAL' ? null : Math.round((0.38 + (r(1) % 61) / 100) * 100) / 100;
  const amount = Math.round(((r(2) % 200000) / 1000 - 40) * 1000) / 1000;
  const dept = DEPARTMENTS[r(3) % DEPARTMENTS.length];
  const day = new Date(Date.UTC(2026, 9, 1 + (r(4) % 75)));
  return {
    macro_category: sec % 17 === 4 ? null : macro,
    submacro_category: sec % 17 === 4 || sec % 9 === 2 ? null : sub,
    categorization_source: sec % 17 === 4 ? null : source,
    categorization_confidence: confidence,
    categorization_rationale:
      source === 'RULE'
        ? `Règle R1-${100 + (h % 60)} : compte ${String(identity['account']).slice(0, 4)}* et event code`
        : source === 'ML'
          ? 'Modèle : libellé et compte proches de 214 écritures déjà classées'
          : source === 'HISTORY'
            ? 'Même clé classée ainsi au trimestre précédent'
            : 'Saisie par le contrôleur',
    categorization_review_required: confidence !== null && confidence < 0.5,
    entry_id: String(identity['entry_id']),
    Document_Nb: `DOC${pad(400000 + sec, 7)}`,
    Entity: ENTITIES[r(5) % ENTITIES.length],
    'Amount BaseCcy M€': amount,
    Base_Ccy: r(6) % 5 === 0 ? 'USD' : 'EUR',
    account: String(identity['account']),
    PCI_Description: ['Honoraires', 'Commissions versées', 'Charges à payer', 'Provisions pour risques', 'Écarts de conversion'][r(7) % 5],
    Accounting_Event_Code: EVENTS[r(8) % EVENTS.length],
    Accounting_Entry_Comment: COMMENTS[r(9) % COMMENTS.length],
    Accounting_Date: day.toISOString().slice(0, 10),
    Accounting_Application: ['GL-Core', 'OD-Manager', 'Recon+'][r(10) % 3],
    Desk: DESKS[r(11) % DESKS.length],
    Section: `S${4100 + (r(12) % 40)}`,
    Department: dept,
    Activity: ['Markets', 'Financing', 'Support'][r(13) % 3],
    Account_Typology: r(14) % 11 === 0 ? 'Missing' : ['PNL', 'CRS', 'BS'][r(14) % 3],
    Perimeter: r(15) % 7 === 0 ? 'Hors périmètre' : 'Périmètre',
    Isin: r(16) % 4 === 0 ? `FR00${pad(r(16) % 100000000, 8)}` : null,
    Link_Ref: r(17) % 3 === 0 ? `LNK-${pad(r(17) % 100000, 6)}` : null,
    Closing_Month: '2026-12',
    rule_macro: source === 'RULE' ? macro : null,
    rule_submacro: source === 'RULE' ? sub : null,
    ai_macro: source === 'ML' ? macro : null,
    ai_confidence: source === 'ML' ? confidence : null,
    preexisting_macro: source === 'HISTORY' ? macro : null,
    workflow_status: ['À analyser', 'CCC', 'DATR'][r(18) % 3],
    Department_Letter: dept.charAt(0),
    Department_Code: `${dept.slice(0, 3).toUpperCase()}-${r(19) % 90 + 10}`,
    Department_Label: `${dept} ${['Paris', 'Londres', 'Hong Kong'][r(19) % 3]}`,
    Department_Group: dept === 'Finance' || dept === 'Risk' ? 'Control functions' : 'Business support',
  };
}

function explorerEntries(run: ExecutionSummary): ExplorerEntry[] {
  // A fused run has two sets of rows, one per phase: the cache is keyed by the control the view carries.
  const cacheKey = `${run.run_id}|${run.control_id}`;
  const cached = EXPLORER_CACHE.get(cacheKey);
  if (cached) return cached;
  const rules = rulesOf(run.control_id);
  const entries: ExplorerEntry[] = [];
  for (const b of blocksOf(run))
    for (let j = 0; j < b.n; j++) {
      const sec = Math.floor(j / rules.length);
      const { values, source } = identityOf(run.control_id, sec);
      const base: Record<string, Cell> = { _source_name: source.name ?? null, _source_sheet: source.sheet ?? null, _source_row: source.row ?? null };
      for (const [k, v] of Object.entries(values)) base[k] = v as Cell;
      entries.push({
        status: b.status,
        j,
        values: run.control_id.includes('manual_entries') ? { ...base, ...manualEntryValues(sec, values) } : base,
      });
    }
  EXPLORER_CACHE.set(cacheKey, entries);
  return entries;
}

function explorerLines(run: ExecutionSummary): ExplorerLine[] {
  return explorerEntries(run).map((e) => {
    const row = makeRow(run, e.status, e.j);
    return {
      row,
      values: {
        ...e.values,
        control_status: row.control_status ?? null,
        control_rule: row.control_rule ?? null,
        control_detail: row.control_detail ?? null,
        identity_key: row.identity_key ?? null,
        disposition: row.disposition?.judgment ?? 'none',
      },
    };
  });
}

const isBlank = (v: Cell | undefined) => v === null || v === undefined || String(v).trim() === '';

function matches(line: ExplorerLine, f: MockFilter, kind: ColumnKind): boolean {
  const v = line.values[f.column];
  const text = isBlank(v) ? '' : String(v);
  switch (f.op) {
    case 'in':
    case 'not_in': {
      const wanted = f.values ?? [];
      const hit = (isBlank(v) && wanted.includes(null)) || (!isBlank(v) && wanted.some((w) => w !== null && String(w) === text));
      return f.op === 'in' ? hit : !hit;
    }
    case 'contains':
      return text.toLocaleLowerCase().includes(String(f.value ?? '').toLocaleLowerCase());
    case 'between': {
      if (isBlank(v)) return false;
      const lo = f.min ?? null;
      const hi = f.max ?? null;
      if (kind === 'number') return (lo === null || Number(v) >= Number(lo)) && (hi === null || Number(v) <= Number(hi));
      return (lo === null || text >= String(lo)) && (hi === null || text <= String(hi));
    }
    case 'empty':
      return isBlank(v);
    default:
      return !isBlank(v);
  }
}

function explorerQuery(run: ExecutionSummary, query: HttpParams, skip: string | null = null) {
  const columns = explorerColumns(run.control_id);
  const kinds = new Map(columns.map((c) => [c.name, c.kind]));
  let filters: MockFilter[] = [];
  try {
    filters = JSON.parse(query.get('filters') ?? '[]') as MockFilter[];
  } catch {
    return { error: fail(422, 'filters : JSON invalide') };
  }
  const unknown = filters.find((f) => !kinds.has(f.column));
  if (unknown) return { error: fail(422, 'filters : colonne inconnue') };
  const status = query.get('status');
  const judgeable = query.get('judgeable') === 'true';
  const lines = explorerLines(run).filter(
    (l) =>
      (!status || l.row.control_status === status) &&
      (!judgeable || (!!l.row.identity_key && !!l.row.control_rule && l.row.control_status !== 'ok' && !l.row.disposition)) &&
      filters.every((f) => f.column === skip || matches(l, f, kinds.get(f.column)!)),
  );
  return { columns, lines, filters };
}

function selectedColumns(columns: MockColumn[], raw: string | null): string[] | MockReply {
  if (!raw) return columns.filter((c) => c.default_visible).map((c) => c.name);
  const names = JSON.parse(raw) as string[];
  return names.every((n) => columns.some((c) => c.name === n)) ? names : fail(422, 'columns : colonne inconnue');
}

function sortLines(lines: ExplorerLine[], column: string | null, desc: boolean, kind: ColumnKind | undefined): ExplorerLine[] {
  if (!column) return lines;
  return [...lines].sort((a, b) => {
    const va = a.values[column];
    const vb = b.values[column];
    if (isBlank(va) || isBlank(vb)) return isBlank(va) === isBlank(vb) ? 0 : isBlank(va) ? 1 : -1;
    const cmp = kind === 'number' ? Number(va) - Number(vb) : String(va).localeCompare(String(vb), 'fr', { numeric: true });
    return desc ? -cmp : cmp;
  });
}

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
    method: 'POST',
    path: /^\/executions\/([^/]+)\/continue$/,
    handle: ({ params: [id], body }) => {
      const run = continueRun(id, body);
      return run instanceof MockReply
        ? run
        : reply(202, { run_id: run.run_id, control_id: run.control_id, control_version: run.control_version, status: 'queued', warnings: [] });
    },
  },
  {
    method: 'POST',
    path: /^\/executions\/([^/]+)\/perimeters$/,
    handle: ({ params: [id] }) => regeneratePerimeters(id),
  },
  {
    method: 'GET',
    path: /^\/executions\/([^/]+)\/sources$/,
    handle: ({ params: [id] }) => {
      const run = findRun(id);
      return run ? sourcesOf(run) : notFound(id);
    },
  },
  {
    method: 'GET',
    path: /^\/executions\/([^/]+)\/artifacts$/,
    handle: ({ params: [id], query }) => {
      const run = readRun(id, query.get('phase'));
      return run instanceof MockReply ? run : artifactsOf(run);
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
    path: /^\/executions\/([^/]+)\/rows-explorer$/,
    handle: ({ params: [id], query }) => {
      const run = readRun(id, query.get('phase'));
      if (run instanceof MockReply) return run;
      if (run.status !== 'succeeded') return fail(404, 'aucune ligne jugée pour ce run');
      const q = explorerQuery(run, query);
      if (q.error) return q.error;
      const selected = selectedColumns(q.columns!, query.get('columns'));
      if (selected instanceof MockReply) return selected;
      const sort = query.get('sort');
      const kind = q.columns!.find((c) => c.name === sort)?.kind;
      if (sort && !kind) return fail(422, 'sort : colonne inconnue');
      const limit = Math.min(500, Math.max(1, Number(query.get('limit') ?? 100)));
      const offset = Math.max(0, Number(query.get('offset') ?? 0));
      const lines = sortLines(q.lines!, sort, query.get('desc') === 'true', kind).slice(offset, offset + limit);
      const values = selected.filter((n) => n !== 'disposition');
      return {
        run_id: run.run_id,
        control_id: run.control_id,
        control_version: run.control_version,
        identity_columns: identityOf(run.control_id, 0).cols,
        columns: q.columns,
        selected,
        total: q.lines!.length,
        total_all: (run.n_ok ?? 0) + (run.n_ko ?? 0) + (run.n_pending ?? 0),
        limit,
        offset,
        rows: lines.map((l) => ({ ...l.row, values: Object.fromEntries(values.map((n) => [n, l.values[n] ?? null])) })),
      };
    },
  },
  {
    method: 'GET',
    path: /^\/executions\/([^/]+)\/rows-explorer\/values$/,
    handle: ({ params: [id], query }) => {
      const run = readRun(id, query.get('phase'));
      if (run instanceof MockReply) return run;
      const column = query.get('column') ?? '';
      const q = explorerQuery(run, query, column);
      if (q.error) return q.error;
      const def = q.columns!.find((c) => c.name === column);
      if (!def) return fail(422, 'column : colonne inconnue');
      const search = (query.get('search') ?? '').toLocaleLowerCase();
      const limit = Math.min(200, Math.max(1, Number(query.get('limit') ?? 50)));
      const counts = new Map<string, { value: Cell; count: number }>();
      let empty = 0;
      for (const l of q.lines!) {
        const v = l.values[column];
        if (isBlank(v)) {
          empty++;
          continue;
        }
        const key = String(v);
        if (search && !key.toLocaleLowerCase().includes(search)) continue;
        const slot = counts.get(key) ?? { value: def.kind === 'bool' ? v : key, count: 0 };
        slot.count++;
        counts.set(key, slot);
      }
      const all = [...counts.values()].sort((a, b) => b.count - a.count || String(a.value).localeCompare(String(b.value)));
      return { column, values: all.slice(0, limit), empty, truncated: all.length > limit };
    },
  },
  {
    method: 'GET',
    path: /^\/executions\/([^/]+)\/rows-explorer\/export$/,
    handle: ({ params: [id], query }) => {
      const run = readRun(id, query.get('phase'));
      if (run instanceof MockReply) return run;
      const q = explorerQuery(run, query);
      if (q.error) return q.error;
      const selected = selectedColumns(q.columns!, query.get('columns'));
      if (selected instanceof MockReply) return selected;
      const control = ['control_status', 'control_rule', 'control_detail', 'disposition'];
      const header = [...control, ...selected.filter((n) => !control.includes(n))];
      const sort = query.get('sort');
      const kind = q.columns!.find((c) => c.name === sort)?.kind;
      const cell = (v: Cell | undefined) => {
        const t = isBlank(v) ? '' : String(v);
        return /[;"\n]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t;
      };
      const lines = sortLines(q.lines!, sort, query.get('desc') === 'true', kind).map((l) => header.map((n) => cell(l.values[n])).join(';'));
      return new Blob(['\uFEFF' + [header.join(';'), ...lines].join('\n')], { type: 'text/csv' });
    },
  },
  {
    method: 'POST',
    path: /^\/executions\/([^/]+)\/rows-explorer\/judge$/,
    handle: ({ params: [id], query, body }) => {
      const run = readRun(id, query.get('phase'));
      if (run instanceof MockReply) return run;
      if (run.control_id === ENRICHMENT && fusionOf(findRun(id)!)) return fail(409, "Les lignes d'enrichissement ne se jugent pas.");
      const b = (body ?? {}) as { status?: string | null; filters?: MockFilter[]; judgment?: string; reason?: string; author?: string; expected_count?: number };
      if (!['accepted', 'rejected', 'to_follow'].includes(String(b.judgment)) || !b.reason?.trim() || !b.author?.trim())
        return fail(422, 'judgment, reason and author are required');
      let params = new HttpParams().set('judgeable', 'true').set('filters', JSON.stringify(b.filters ?? []));
      if (b.status) params = params.set('status', b.status);
      const q = explorerQuery(run, params);
      if (q.error) return q.error;
      const lines = q.lines!;
      if (lines.length !== b.expected_count)
        return fail(409, `le lot a changé : ${lines.length} lignes à juger au lieu de ${b.expected_count}. Recompter avant de juger.`);
      const date = new Date().toISOString().slice(0, 10);
      let created = 0;
      let conflicts = 0;
      for (const { row } of lines) {
        const dkey = `${run.control_id}|${row.identity_key}|${row.control_rule}`;
        if (DISPOSITIONS.has(dkey)) conflicts++;
        else {
          DISPOSITIONS.set(dkey, { judgment: String(b.judgment), author: b.author, date });
          created++;
        }
      }
      return { created, conflicts };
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
    handle: ({ params: [id], query }) => {
      const run = readRun(id, query.get('phase'));
      if (run instanceof MockReply) return run;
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
