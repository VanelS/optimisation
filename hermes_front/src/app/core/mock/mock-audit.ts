import type {
  AuditRule,
  AuditSummary,
  CampaignCheck,
  CampaignStep,
  CampaignSummary,
  DataPreviewResponse,
  ExecutionManifest,
  PipelineNode,
  RuleActivity,
  RuleActivityOverlap,
} from '../../execution-audit/models/audit.model';
import { ExecutionSummary } from '../models';
import { MOCK_CONTROLS, MOCK_EXECUTIONS, MOCK_OD_RULES, MOCK_TODAY } from './fixtures';
import { mockVersionRules } from './mock-controls';
import { ME_CONTROL, ME_TAXONOMY, hexId, rng } from './mock-evaluations';
import { MockContext, MockRoute, fail } from './mock-types';

/** Mock routes owned by the audit area. Shared data: ./fixtures.ts (read-only import). */
export const auditMocks: MockRoute[] = [
  {
    method: 'GET',
    path: /^\/executions\/([^/]+)\/audit$/,
    handle: ({ params }) => auditFor(params[0]) ?? fail(404, 'Run introuvable'),
  },
  {
    method: 'GET',
    path: /^\/executions\/([^/]+)\/audit\/data$/,
    handle: auditData,
  },
];

const cache = new Map<string, AuditSummary>();
const PURGE_DAYS = 60;

function auditFor(runId: string): AuditSummary | null {
  const run = MOCK_EXECUTIONS.find((e) => e.run_id === runId);
  if (!run) return null;
  if (!cache.has(runId)) cache.set(runId, buildAudit(run));
  return cache.get(runId)!;
}

function sourceNames(controlId: string): string[] {
  return MOCK_CONTROLS.find((c) => c.control_id === controlId)?.source_names ?? [];
}

function buildAudit(run: ExecutionSummary): AuditSummary {
  const rand = rng(run.run_id);
  const isMe = run.control_id === ME_CONTROL;
  const ageDays = (MOCK_TODAY.getTime() - new Date(run.started_at ?? MOCK_TODAY).getTime()) / 86_400_000;
  const purged = ageDays > PURGE_DAYS;
  const ok = run.status === 'succeeded';
  const failedEarly = run.status === 'failed' && rand() < 0.5;

  const sources = Object.fromEntries(
    sourceNames(run.control_id).map((name) => [
      name,
      { sha256: run.status === 'running' && rand() < 0.3 ? null : hexId(`${run.run_id}:${name}`, 64), available: !purged },
    ]),
  );
  const campaign = isMe && ok ? campaignSummary(run, rand) : null;
  const metrics = campaign
    ? {
        total_rows: campaign.volumetry.total_rows,
        fdi_rows: campaign.volumetry.fdi_rows,
        not_fdi_rows: campaign.volumetry.not_fdi_rows,
        blank_rows: campaign.volumetry.blank_rows,
        filtered: true,
      }
    : null;

  // Fused run: what its gate recorded travels with the audit, and with chosen steps the campaign summary carries
  // the selection, the filters of the categorization and what became of the proposals of pass 2.
  const recorded = run.transform_metrics ?? {};
  const fused = Object.fromEntries(['fusion', 'enrichment'].flatMap((key) => (recorded[key] ? [[key, recorded[key]]] : [])));
  const selection = (recorded['fusion'] as { steps?: { selection?: Record<string, boolean> } } | undefined)?.steps?.selection;
  const chosen = recorded['campaign_summary'] as Pick<CampaignSummary, 'filters' | 'steps'> | undefined;
  if (campaign && selection && chosen) {
    const pass2 = chosen.steps.find((stage) => stage.id === 'rules_pass2')?.details ?? {};
    Object.assign(campaign, {
      step_selection: selection,
      filters: chosen.filters,
      steps: campaign.steps.map((stage) => (stage.id === 'rules_pass2' ? { ...stage, details: { ...stage.details, ...pass2 } } : stage)),
    });
  }
  const hasMetrics = metrics !== null || Object.keys(fused).length > 0;

  return {
    run_id: run.run_id,
    control_id: run.control_id,
    control_version: run.control_version,
    started_at: run.started_at,
    ended_at: run.ended_at,
    status: run.status,
    sources,
    transform_metrics: hasMetrics ? { ...fused, ...(metrics ?? {}), ...(campaign ? { campaign_summary: campaign } : {}) } : null,
    fdi_stats: metrics,
    campaign_summary: campaign,
    node_durations: nodeDurations(run, failedEarly),
    rules_snapshot: (mockVersionRules(run.control_id, run.control_version) as AuditRule[] | null) ?? RULES[run.control_id] ?? [],
    status_counts: run.status_counts,
    parquet_stages: {
      ingested: !purged && run.status !== 'queued',
      transformed: !purged && (ok || (run.status === 'failed' && !failedEarly)),
      processed: !purged && ok,
    },
    n_rows: run.n_rows,
    duration_s: run.duration_s,
    execution_manifest: isMe ? manifest(run, failedEarly) : null,
    replay_available: isMe && run.status !== 'running' && !failedEarly,
  };
}

function nodeDurations(run: ExecutionSummary, failedEarly: boolean): Partial<Record<PipelineNode, number>> | null {
  const total = run.duration_s ?? 60;
  const split: [PipelineNode, number][] = [
    ['data_ingestion', 0.18],
    ['data_transformation', 0.62],
    ['process_control', 0.17],
    ['action', 0.03],
  ];
  const done = run.status === 'succeeded' ? 4 : run.status === 'running' ? 1 : failedEarly ? 1 : 2;
  return Object.fromEntries(split.slice(0, done).map(([n, share]) => [n, Math.round(total * share * 1000) / 1000]));
}

// ---------- Campaign summary (schema_version 2), internally consistent ----------
const pctOf = (part: number, total: number) => (total ? Math.round((1000 * part) / total) / 10 : 0);
const cp = (n: number, total: number) => ({ n, pct: pctOf(n, total) });

function splitInt(total: number, weights: number[]): number[] {
  const sum = weights.reduce((a, b) => a + b, 0);
  const parts = weights.map((w) => Math.floor((total * w) / sum));
  parts[0] += total - parts.reduce((a, b) => a + b, 0);
  return parts;
}

function campaignSummary(run: ExecutionSummary, rand: () => number): CampaignSummary {
  const ok = run.n_ok ?? 0;
  const ko = run.n_ko ?? 0;
  const pending = run.n_pending ?? 0;
  const F = ok + ko + pending;
  const notFdi = Math.round(F * 0.42);
  const blank = Math.round(F * 0.004);
  const pair = ok + pending;
  const kMM = Math.round(ko * 0.7);
  const kS = ko - kMM;
  const p1 = Math.round(pair * 0.52);
  const q = Math.round(pair * 0.18);
  const a = pair - p1 - q;
  const aOld = Math.round(a * 0.2);
  const aNew = a - aOld;
  const m2 = kS + aOld;
  const [tf, rb, ri, ns] = splitInt(ko, ko > 10_000 ? [70, 12, 5, 13] : [8, 50, 22, 20]);
  const missing = Math.min(rb, Math.round(ko * 0.05));
  const [conflict, others] = splitInt(pending, [6, 4]);

  const start = new Date(run.started_at ?? MOCK_TODAY).getTime();
  const total = run.duration_s ?? 60;
  let cursor = start + total * 0.2 * 1000;
  const step = (
    id: CampaignStep['id'],
    share: number,
    rowsIn: number,
    resolved: CampaignStep['resolved'],
    reasons: Record<string, number>,
    cum: [number, number, number],
    details: Record<string, unknown> = {},
  ): CampaignStep => {
    const duration = Math.round(total * share * 1000) / 1000;
    const started = new Date(cursor).toISOString();
    cursor += duration * 1000;
    const unresolved = Object.values(reasons).reduce((x, y) => x + y, 0);
    return {
      id,
      started_at: started,
      ended_at: new Date(cursor).toISOString(),
      duration_s: duration,
      rows_in: rowsIn,
      resolved,
      unresolved: { count: unresolved, reasons: Object.fromEntries(Object.entries(reasons).filter(([, n]) => n > 0)) },
      cumulative: {
        macro: cp(cum[0], F),
        submacro: cp(cum[1], F),
        pair: cp(cum[2], F),
        missing_macro: cp(F - cum[0], F),
        missing_submacro: cp(F - cum[1], F),
        missing_pair: cp(F - cum[2], F),
      },
      details,
    };
  };
  const [nm1, rc1] = splitInt(F - p1, [85, 15]);
  const [nq, ka, km] = splitInt(F - p1 - q, [80, 12, 8]);
  const steps = [
    step('rules_pass1', 0.08, F, { macro: p1, submacro: p1, pair: p1 }, { no_rule_match: nm1, rule_conflict: rc1 }, [p1, p1, p1]),
    step('rules_pass2', 0.04, F - p1, { macro: m2, submacro: 0, pair: 0 }, { no_rule_match: F - p1 - m2 }, [p1 + m2, p1, p1], {
      reconciliation_dimension: 'macro',
    }),
    step('q1', 0.03, F - p1, { macro: q, submacro: q, pair: q }, { no_qualified_history: nq, key_ambiguous: ka, key_missing: km }, [
      p1 + m2 + q,
      p1 + q,
      p1 + q,
    ]),
    step(
      'ai',
      0.42,
      F - p1 - q,
      { macro: aNew, submacro: a, pair: a },
      { technical_failure: tf, rejected_below_threshold: rb, rejected_incomplete: ri, not_solicited: ns },
      [F - kMM, pair, pair],
      { reconciliation_dimension: 'pair' },
    ),
  ];

  const origin = {
    macro: { PREEXISTING: 0, Q1: q, RULES_1: p1, RULES_2: m2, AI: aNew, DISCARDED: 0, NONE: kMM },
    submacro: { PREEXISTING: 0, Q1: q, RULES_1: p1, RULES_2: 0, AI: a, DISCARDED: 0, NONE: ko },
  };
  const coverage = { macro_pct: pctOf(F - kMM, F), submacro_pct: pctOf(pair, F), pair_pct: pctOf(pair, F) };
  const check = (id: string, expected: number, actual: number): CampaignCheck => ({ id, ok: expected === actual, expected, actual });
  const sum = (o: Record<string, number>) => Object.values(o).reduce((x, y) => x + y, 0);
  const blockers = {
    ai_technical_failure: { count: tf, judged_status: 'ko' as const },
    ai_rejected: { count: rb + ri - missing, judged_status: 'ko' as const },
    ai_pending: { count: ns, judged_status: 'ko' as const },
    missing: { count: missing, judged_status: 'ko' as const },
    rule_conflict: { count: conflict, judged_status: 'pending' as const },
    categorized_as_other: { count: others, judged_status: 'pending' as const },
  };
  const checks: CampaignCheck[] = [
    check('total_rows', F + notFdi + blank, F + notFdi + blank),
    check('origin_macro', F, sum(origin.macro)),
    check('origin_submacro', F, sum(origin.submacro)),
    ...steps.map((s) =>
      check(`step_${s.id}`, s.rows_in, (s.id === 'rules_pass2' ? s.resolved.macro : s.resolved.pair) + s.unresolved.count),
    ),
    check('final_macro_pct', coverage.macro_pct, steps[3].cumulative.macro.pct),
    check('final_submacro_pct', coverage.submacro_pct, steps[3].cumulative.submacro.pct),
    check('final_pair_pct', coverage.pair_pct, steps[3].cumulative.pair.pct),
    // Appended by GET /audit, like the back end does.
    check('ko_status_counts', run.status_counts['ko'] ?? 0, tf + rb + ri - missing + ns + missing),
  ];
  const requested = a + tf + rb + ri;

  return {
    schema_version: 2,
    volumetry: { total_rows: F + notFdi + blank, fdi_rows: F, not_fdi_rows: notFdi, blank_rows: blank, filtered: true },
    steps,
    final: {
      coverage,
      coverage_value: {
        uncovered_amount_pct: Math.round(pctOf(kMM, F) * 8) / 10,
        others_amount_pct: Math.round(pctOf(others, F) * 12) / 10,
        amount_column: 'Net_Amount_Base_Ccy',
      },
      origin,
    },
    blockers,
    ai: {
      enabled: true,
      model: 'gpt-4.1-mini-2025-04-14',
      threshold: 0.8,
      requested,
      accepted: a,
      rejected_incomplete: ri,
      rejected_below_threshold: rb,
      technical_failure: tf,
      not_solicited: ns,
      initial_conflicts_resolved: Math.round(a * 0.1),
      confidence_mean: requested ? Math.round((0.82 + rand() * 0.08) * 1000) / 1000 : null,
      confidence_median: requested ? Math.round((0.86 + rand() * 0.07) * 1000) / 1000 : null,
      borderline_accepted: Math.round(a * 0.07),
      borderline_margin: 0.05,
      batches: Math.ceil(requested / 50),
      duration_s: steps[3].duration_s,
      submacro_completion: {
        enabled: true,
        eligible: kS + aOld,
        requested: aOld + Math.round(kS * 0.4),
        accepted: aOld,
        skipped_no_catalogue: Math.round(kS * 0.6),
        resolved_by_q1: 0,
        resolved_by_rules: 0,
      },
    },
    q1: { history_available: true, mapping_size: Math.round(F * 0.9) + 312, ambiguous_keys_excluded: ka },
    checks,
    rule_activity: ruleActivity(F, p1, m2, rand),
  };
}

function ruleActivity(F: number, p1: number, m2: number, rand: () => number): RuleActivity {
  const rules = MAPPING_RULES.map((r) => ({ id: r.rule_id, pass: r.macro_only ? 2 : 1, macro: r.macro_category, sub: r.submacro_category }));
  const pass1 = rules.filter((r) => r.pass === 1);
  const pass2 = rules.filter((r) => r.pass === 2);
  const exclusive = new Map<number, number>();
  // One pass-1 rule and one pass-2 rule never fire: the panel must show idle rules.
  splitInt(p1, pass1.map((_, i) => (i === pass1.length - 1 ? 0 : 2 + rand() * 6))).forEach((n, i) => exclusive.set(pass1[i].id, n));
  splitInt(m2, pass2.map((_, i) => (i === 0 ? 0 : 1 + rand() * 3))).forEach((n, i) => exclusive.set(pass2[i].id, n));
  const overlaps: RuleActivityOverlap[] = [
    [pass1[0].id, pass1[1].id, 0],
    [pass1[1].id, pass1[3].id, 1],
    [pass1[2].id, pass1[4].id, 2],
  ].map(([x, y, kind]) => {
    const rows = Math.max(1, Math.round(F * 0.004 * (kind + 1)));
    const conflictRows = kind === 0 ? 0 : Math.round(rows * (kind === 1 ? 0.4 : 1));
    return {
      rule_a: x,
      rule_b: y,
      rows,
      compatible_rows: rows - conflictRows,
      conflict_rows: conflictRows,
      conflict_dimensions: conflictRows ? (kind === 1 ? ['submacro' as const] : ['macro' as const, 'submacro' as const]) : [],
    };
  });
  const multi = new Map<number, number>();
  const partners = new Map<number, number>();
  const conflicts = new Map<number, number>();
  for (const o of overlaps) {
    for (const id of [o.rule_a, o.rule_b]) {
      multi.set(id, (multi.get(id) ?? 0) + o.rows);
      partners.set(id, (partners.get(id) ?? 0) + 1);
      if (o.conflict_rows) conflicts.set(id, (conflicts.get(id) ?? 0) + 1);
    }
  }
  const list = rules.map((r) => {
    const ex = exclusive.get(r.id) ?? 0;
    const mu = multi.get(r.id) ?? 0;
    return {
      rule_id: r.id,
      pass: r.pass,
      macro_category: r.macro,
      submacro_category: r.sub,
      hits: ex + mu,
      exclusive_hits: ex,
      multi_hits: mu,
      overlap_partners: partners.get(r.id) ?? 0,
      conflict_partners: conflicts.get(r.id) ?? 0,
    };
  });
  const hits = list.reduce((n, r) => n + r.hits, 0);
  const pairRows = overlaps.reduce((n, o) => n + o.rows, 0);
  const rowsWithHit = p1 + m2 + pairRows;
  return {
    version: 1,
    rows_evaluated: F,
    rows_with_hit: rowsWithHit,
    rules: list,
    overlaps,
    overlaps_truncated: false,
    summary: {
      active_rules: list.length,
      rules_without_hit: list.filter((r) => !r.hits).length,
      rules_with_overlap: list.filter((r) => r.overlap_partners).length,
      rules_in_conflict: list.filter((r) => r.conflict_partners).length,
      overlapping_pairs: overlaps.length,
      conflicting_pairs: overlaps.filter((o) => o.conflict_rows).length,
      compatible_only_pairs: overlaps.filter((o) => !o.conflict_rows).length,
    },
    checks: [
      { id: 'hits_equal_exclusive_plus_multi', ok: true, expected: hits, actual: hits },
      { id: 'rows_within_evaluated', ok: rowsWithHit <= F, expected: F, actual: rowsWithHit },
      { id: 'pair_rows_match_line_groups', ok: true, expected: pairRows, actual: pairRows },
      { id: 'pair_rows_split_compatible_conflict', ok: true, expected: pairRows, actual: pairRows },
    ],
  };
}

/** Categorization mapping (pass 1 sets the pair, pass 2 only the macro). */
export const MAPPING_RULES = [
  { rule_id: 101, pass: 1, macro: 0, sub: 0, conditions: [{ column: 'PCI', op: 'starts_with', value: '4486' }] },
  { rule_id: 102, pass: 1, macro: 0, sub: 1, conditions: [{ column: 'PCI', op: 'starts_with', value: '4487' }] },
  { rule_id: 103, pass: 1, macro: 1, sub: 0, conditions: [{ column: 'Description', op: 'contains', value: 'litige' }] },
  { rule_id: 104, pass: 1, macro: 2, sub: 0, conditions: [{ column: 'Description', op: 'contains', value: 'reclass' }] },
  { rule_id: 105, pass: 1, macro: 3, sub: 0, conditions: [{ column: 'Counterparty', op: 'in', value: ['LU02', 'UK03'] }] },
  { rule_id: 106, pass: 1, macro: 4, sub: 0, conditions: [{ column: 'Accounting_Ccy', op: 'not_in', value: ['EUR'] }] },
  { rule_id: 107, pass: 1, macro: 5, sub: 0, conditions: [{ column: 'PCI', op: 'starts_with', value: '641' }] },
  { rule_id: 108, pass: 1, macro: 5, sub: 1, conditions: [{ column: 'PCI', op: 'starts_with', value: '645' }] },
  { rule_id: 201, pass: 2, macro: 0, sub: 0, conditions: [{ column: 'Journal', op: 'eq', value: 'ACCR' }] },
  { rule_id: 202, pass: 2, macro: 1, sub: 0, conditions: [{ column: 'Journal', op: 'eq', value: 'PROV' }] },
  { rule_id: 203, pass: 2, macro: 2, sub: 0, conditions: [{ column: 'Journal', op: 'neq', value: 'MAN' }] },
].map((r) => ({
  rule_id: r.rule_id,
  enabled: true,
  macro_category: ME_TAXONOMY[r.macro].macro,
  submacro_category: ME_TAXONOMY[r.macro].submacros[r.sub],
  conditions: r.conditions,
  macro_only: r.pass === 2,
}));

function manifest(run: ExecutionSummary, failedEarly: boolean): ExecutionManifest {
  const stage = run.status === 'running' ? 'captured' : failedEarly ? 'compilation_failed' : 'rules_compiled';
  const compiled = stage === 'rules_compiled';
  return {
    schema_version: 1,
    compiler_version: 'mapping_compiler@3',
    engine_version: 'manual_entries_categorization.apply_rules@v1',
    stage,
    rules_source: 'mapping',
    choice_origin: 'explicit',
    control_id: run.control_id,
    control_version: run.control_version,
    control_digest: hexId(`${run.control_id}:${run.control_version}`, 64),
    ...(compiled
      ? {
          effective_rules: MAPPING_RULES,
          effective_rules_digest: hexId(`${run.run_id}:rules`, 64),
        }
      : {}),
    parent_run_id: null,
    control_date: run.control_date ?? null,
    options: {
      enable_ai_fallback: true,
      ai_confidence_threshold: 0.8,
      enable_submacro_completion: true,
      q1_key_columns: 'AlternativeKey',
      reevaluate_preexisting: false,
      default_category: 'Missing',
    },
    inputs: {
      synthese_od: {
        original_reference: `Synthese_OD_${(run.control_date ?? '2026-11').slice(0, 7)}.xlsx`,
        size_bytes: 18_400_000 + Math.round((run.n_rows ?? 1000) * 120),
        sha256: hexId(`${run.run_id}:synthese_od`, 64),
        source_params: { mode: 'xlsx', sheet: 'Synthese' },
      },
      mapping_categorization: {
        original_reference: 'Mapping_Categorization_v12.xlsx',
        size_bytes: 284_311,
        sha256: hexId(`${run.run_id}:mapping`, 64),
        source_params: { mode: 'xlsx', sheet: 'Mapping_Categorization_Formula' },
      },
    },
    diagnostics: failedEarly
      ? [
          { sheet: 'Mapping_Categorization_Formula', row: 48, cell: 'F48', formula_type: 'IF', kind: 'unsupported_function' },
          { sheet: 'Mapping_Categorization_Formula', row: 112, cell: 'H112', formula_type: 'VLOOKUP', kind: 'unresolved_reference' },
        ]
      : [],
    deviations: [
      {
        kind: 'categorization_semantics',
        after: { revision: 'rules-first@2', reevaluate_preexisting: false },
      },
    ],
  };
}

// ---------- Rules snapshots (process_control.rules) ----------
const RULES: Record<string, AuditRule[]> = {
  [ME_CONTROL]: [
    { name: 'macro_missing', status: 'ko', all_of: [{ column: 'macro_category', op: 'eq', value: 'Missing' }] },
    { name: 'submacro_missing', status: 'ko', all_of: [{ column: 'submacro_category', op: 'eq', value: 'Missing' }] },
    { name: 'rule_conflict', status: 'pending', all_of: [{ column: 'rule_conflict', op: 'eq', value: true }] },
    { name: 'categorized_as_other', status: 'pending', any_of: [{ column: 'macro_category', op: 'eq', value: 'Others' }] },
  ],
  section_setting: [
    {
      name: 'service_mismatch',
      status: 'ko',
      all_of: [
        { column: 'service_actual', op: 'not_null' },
        { column: 'service_actual', op: 'col_eq', other_column: 'service_expected' },
      ],
    },
    { name: 'unit_manager_missing', status: 'ko', any_of: [{ column: 'unit_manager', op: 'is_null' }] },
    {
      name: 'section_manager_not_fdi',
      status: 'pending',
      all_of: [
        { column: 'area', op: 'in', value: ['FDI', 'RPG'] },
        { column: 'section_manager', op: 'matches', value: '^(?!fdi-).*' },
      ],
    },
    {
      name: 'financing_tick_inconsistent',
      status: 'ko',
      none_of: [{ column: 'financing_tick', op: 'in', value: ['Y', 'N'] }],
    },
    {
      name: 'subsection_label_mismatch',
      status: 'pending',
      enabled: false,
      all_of: [{ column: 'sub_section', op: 'starts_with', value: 'PnL-BS-' }],
    },
  ],
  od_data_generation: MOCK_OD_RULES,
};

// ---------- /audit/data ----------
const ME_RAW: Record<string, string[]> = {
  synthese_od: ['Document_Nb', 'Posting_Date', 'PCI', 'Account_Label', 'Section', 'Entity', 'Amount', 'Ccy', 'Department', 'Description', 'Operator'],
  mapping_categorization: ['Rule_Id', 'Pass', 'Macro_Category', 'Submacro_Category', 'Formula'],
};
const ME_TRANSFORMED = ['Key', 'Document_Nb', 'Posting_Date', 'PCI', 'Account_Label', 'Section', 'Accounting_Entity', 'Net_Amount_Base_Ccy', 'Accounting_Ccy', 'Department', 'Description', '_source_name', '_source_row'];
const ME_PROCESSED = [...ME_TRANSFORMED, 'macro_category', 'submacro_category', 'categorization_source', 'rule_id', 'categorization_confidence', '_control_status', '_control_rule'];
const GENERIC_TRANSFORMED = ['identity_key', 'Section', 'Accounting_Entity', 'service_actual', 'service_expected', 'unit_manager', 'section_manager', '_source_name', '_source_row'];
const GENERIC_PROCESSED = [...GENERIC_TRANSFORMED, '_control_status', '_control_rule'];
const ACCOUNTS: [string, string][] = [
  ['448610', 'Charges à payer'],
  ['448700', 'Produits à recevoir'],
  ['151100', 'Provisions pour litiges'],
  ['471000', 'Comptes d’attente'],
  ['641100', 'Salaires et appointements'],
  ['666000', 'Pertes de change'],
];

function cell(col: string, i: number, run: ExecutionSummary, rand: () => number): unknown {
  const [pci, label] = ACCOUNTS[i % ACCOUNTS.length];
  const tax = ME_TAXONOMY[i % (ME_TAXONOMY.length - 1)];
  switch (col) {
    case 'Key':
    case 'identity_key':
      return hexId(`${run.run_id}:${i}`, 16);
    case 'Document_Nb':
      return `OD2611${String(100000 + i)}`;
    case 'Posting_Date':
      return `2026-11-${String(1 + (i % 28)).padStart(2, '0')}`;
    case 'PCI':
      return pci;
    case 'Account_Label':
      return label;
    case 'Section':
      return `SEC-${1000 + (i % 37)}`;
    case 'Entity':
    case 'Accounting_Entity':
      return ['FR01', 'LU02', 'UK03'][i % 3];
    case 'Amount':
    case 'Net_Amount_Base_Ccy':
      return Math.round((rand() - 0.35) * 250_000) / 100;
    case 'Ccy':
    case 'Accounting_Ccy':
      return ['EUR', 'EUR', 'USD', 'GBP'][i % 4];
    case 'Department':
      return i % 5 === 0 ? 'Not FDI' : 'FDI';
    case 'Description':
      return ['Accrual legal fees Q4', 'Reclass section 1042', 'Provision litige client', 'Recharge IT intragroupe', 'FX revaluation USD'][i % 5];
    case 'Operator':
      return ['cdurand', 'lbernard', 'mpetit', 'nbenali'][i % 4];
    case '_source_name':
      return run.control_id === ME_CONTROL ? 'synthese_od' : 'perimeters';
    case '_source_row':
      return i + 2;
    case 'macro_category':
      return i % 9 === 0 ? 'Missing' : tax.macro;
    case 'submacro_category':
      return i % 9 === 0 || i % 7 === 0 ? 'Missing' : tax.submacros[0];
    case 'categorization_source':
      return ['RULES', 'RULES', 'Q1', 'AI_FALLBACK', 'AI_UNRESOLVED'][i % 5];
    case 'rule_id':
      return i % 5 < 2 ? MAPPING_RULES[i % MAPPING_RULES.length].rule_id : null;
    case 'categorization_confidence':
      return ['high', 'high', 'medium', 'low'][i % 4];
    case '_control_status':
      return i % 9 === 0 || i % 7 === 0 ? 'ko' : i % 11 === 0 ? 'pending' : 'ok';
    case '_control_rule':
      return i % 9 === 0 ? 'macro_missing' : i % 7 === 0 ? 'submacro_missing' : i % 11 === 0 ? 'rule_conflict' : null;
    case 'Rule_Id':
      return MAPPING_RULES[i % MAPPING_RULES.length].rule_id;
    case 'Pass':
      return MAPPING_RULES[i % MAPPING_RULES.length].macro_only ? 2 : 1;
    case 'Macro_Category':
      return MAPPING_RULES[i % MAPPING_RULES.length].macro_category;
    case 'Submacro_Category':
      return MAPPING_RULES[i % MAPPING_RULES.length].submacro_category;
    case 'Formula':
      return `=IF(LEFT([PCI];4)="${pci.slice(0, 4)}";1;0)`;
    case 'service_actual':
    case 'service_expected':
      return ['HP', 'CMF', 'CMFR', 'PnL-BS-01'][(i + (col === 'service_actual' && i % 6 === 0 ? 1 : 0)) % 4];
    case 'unit_manager':
      return i % 8 === 0 ? null : ['H. Tanaka', 'L. Bernard', 'M. Petit'][i % 3];
    case 'section_manager':
      return ['fdi-ops@hermes.local', 'rpg-desk@hermes.local'][i % 2];
    default:
      return `${col}-${i + 1}`;
  }
}

function auditData({ params, query }: MockContext): unknown {
  const audit = auditFor(params[0]);
  if (!audit) return fail(404, 'Run introuvable');
  const run = MOCK_EXECUTIONS.find((e) => e.run_id === audit.run_id)!;
  const stage = query.get('stage');
  const source = query.get('source');
  const limit = Math.min(500, Math.max(1, Number(query.get('limit') ?? 100)));
  const offset = Math.max(0, Number(query.get('offset') ?? 0));
  const isMe = run.control_id === ME_CONTROL;
  let columns: string[];
  let total = run.n_rows ?? 0;

  if (stage === 'raw') {
    if (!source) return fail(422, "le paramètre 'source' est obligatoire pour stage=raw");
    if (!(source in audit.sources)) return fail(404, `source '${source}' inconnue pour ce run ou parquet non indexé`);
    if (!audit.parquet_stages.ingested) return fail(404, `fichier parquet absent du disque : ${source}.parquet`);
    columns = (isMe ? ME_RAW[source] : null) ?? ['row_id', 'Section', 'Accounting_Entity', 'Description', 'Amount'];
    total = source === 'mapping_categorization' ? MAPPING_RULES.length : Math.round((run.n_rows || 1200) * 1.4);
  } else if (stage === 'transformed') {
    if (!audit.parquet_stages.transformed)
      return fail(404, 'transformed_path absent — le nœud data_transformation n’a pas abouti');
    columns = isMe ? ME_TRANSFORMED : GENERIC_TRANSFORMED;
    total = total || 1200;
  } else if (stage === 'processed') {
    if (!audit.parquet_stages.processed)
      return fail(404, 'aucun parquet jugé pour ce run : process_control n’a pas abouti');
    columns = isMe ? ME_PROCESSED : GENERIC_PROCESSED;
  } else {
    return fail(422, 'stage must be raw, transformed or processed');
  }

  const rand = rng(`${run.run_id}:${stage}:${source}:${offset}`);
  const count = Math.max(0, Math.min(limit, total - offset));
  const rows = Array.from({ length: count }, (_, k) =>
    Object.fromEntries(columns.map((c) => [c, cell(c, offset + k, run, rand)])),
  );
  const page: DataPreviewResponse = { stage: stage!, source_name: source, columns, total_rows: total, limit, offset, rows };
  return page;
}
