import { ControlSummary, Disposition, EvidenceFile, ExecutionSummary, Json } from '../models';
import { MOCK_ANOMALY_ORIGINS, MOCK_CONTROLS, MOCK_EXECUTIONS, MOCK_OD_RULES, MOCK_PEOPLE, MOCK_TODAY, MOCK_USER } from './fixtures';
import { finalCounts, simulate } from './mock-executions';
import { mockAssistFormula, mockCheckFormulas, mockOpenRule } from './mock-rule-formulas';
import { MockContext, MockReply, MockRoute, fail, reply } from './mock-types';

/** Mock routes owned by the controls area. Shared data: ./fixtures.ts. */

const CATEGORIZATION = 'manual_entries_categorization';
/** Enrichment of the fused categorization: the OD generation, run first in the same execution. */
const ENRICHMENT = 'od_data_generation';
const MAPPING_SOURCE = 'mapping_categorization';
const CORRECTED_PREFIX = 'mapping-corrected-';

function hash(text: string): number {
  let h = 2166136261;
  for (const ch of text) h = Math.imul(h ^ ch.charCodeAt(0), 16777619);
  return h >>> 0;
}
const hex = (seed: string, len: number): string => {
  let out = '';
  for (let i = 0; out.length < len; i++) out += hash(`${seed}:${i}`).toString(16).padStart(8, '0');
  return out.slice(0, len);
};
const nowIso = () => new Date().toISOString();
const findControl = (id: string) => MOCK_CONTROLS.find((c) => c.control_id === id);
const controlNotFound = (id: string) => fail(404, `Control '${id}' not found`);

// ---------------------------------------------------------------- version documents

type Cond = [column: string, op: string, value?: unknown];
const cond = ([column, op, value]: Cond): Json => (value === undefined ? { column, op } : { column, op, value });
/** A written rule description, one per UI language (Rule.description of the back). */
type RuleText = string | { fr: string; en: string };
const rule = (name: string, status: string, all: Cond[], description?: RuleText): Json => ({
  name,
  status,
  enabled: true,
  all_of: all.map(cond),
  ...(description ? { description } : {}),
});
const when = (en: string, fr: string): RuleText => ({
  en: `Triggers an anomaly when ${en}`,
  fr: `Signale une anomalie quand ${fr}`,
});
const NOT_SCOPED: Cond[] = [
  ['service_actual', 'ne', 'OUT_OF_SCOPE'],
  ['service_actual', 'ne', 'ASHP'],
];

/** section_setting v003: the 24 rules of the champion (descriptions as shown in the Rules tab). */
const SS_RULES: Json[] = [
  rule('books_incoherent', 'ko', [['books_consistent', 'eq', false]], when(
    'accounting books consistency is not verified.',
    'la cohérence des books comptables n’est pas vérifiée.',
  )),
  rule('service_incorrect_desactivated', 'ko', [['service_ok', 'eq', false], ['section_active', 'eq', false]], when(
    'the assigned service of the section is incorrect and the section is deactivated.',
    'le service affecté à la section est incorrect et la section est désactivée.',
  )),
  rule('service_incorrect', 'ko', [['service_ok', 'eq', false]], when(
    'the assigned service of the section is incorrect.',
    'le service affecté à la section est incorrect.',
  )),
  rule('unit_mgr_not_fdi', 'ko', [['unit_mgr_ok', 'eq', false], ['service_actual', 'contains', 'CMF']], when(
    'the Unit Manager is not correctly assigned and currently assigned service contains "CMF".',
    'le responsable d’unité n’est pas correctement affecté et le service actuellement affecté contient « CMF ».',
  )),
  rule('unit_mgr_on_hp', 'ko', [['unit_mgr_ok', 'eq', false], ['service_actual', 'eq', 'HP']], when(
    'the Unit Manager is not correctly assigned and the assigned service is "HP".',
    'le responsable d’unité n’est pas correctement affecté et le service affecté est « HP ».',
  )),
  rule('unit_mgr_missing', 'ko', [['unit_mgr_ok', 'eq', false]], when(
    'the Unit Manager is not correctly assigned.',
    'le responsable d’unité n’est pas correctement affecté.',
  )),
  rule('section_mgr_not_fdi', 'ko', [['section_mgr_ok', 'eq', false], ['service_actual', 'contains', 'CMF']], when(
    'the Section Manager is not correctly assigned and currently assigned service contains "CMF".',
    'le responsable de section n’est pas correctement affecté et le service actuellement affecté contient « CMF ».',
  )),
  rule('section_mgr_on_hp', 'ko', [['section_mgr_ok', 'eq', false], ['service_actual', 'eq', 'HP']], when(
    'the Section Manager is not correctly assigned and the assigned service is "HP".',
    'le responsable de section n’est pas correctement affecté et le service affecté est « HP ».',
  )),
  rule('section_mgr_missing', 'ko', [['section_mgr_ok', 'eq', false]], when(
    'the Section Manager is not correctly assigned.',
    'le responsable de section n’est pas correctement affecté.',
  )),
  rule('unit_mgr_not_authorized_paris', 'ko', [['unit_mgr_authorized', 'eq', false]], when(
    'the Unit Manager is not on the authorized list.',
    'le responsable d’unité ne figure pas dans la liste des personnes autorisées.',
  )),
  rule('mgr_hierarchy_inconsistent', 'pending', [['hierarchy_ok', 'eq', false]], when(
    'the hierarchy between Unit Manager and Section Manager is inconsistent.',
    'la hiérarchie entre le responsable d’unité et le responsable de section est incohérente.',
  )),
  rule('financing_tick_inconsistent', 'pending', [['financing_tick_ok', 'eq', false]], when(
    'the financing tick is inconsistent.',
    'la coche de financement est incohérente.',
  )),
  rule('out_of_scope_missing_comment', 'ko', [['service_actual', 'eq', 'OUT_OF_SCOPE'], ['section_comment', 'is_null']], when(
    'the assigned service is "out of scope" (OUT_OF_SCOPE) and section comment is not provided.',
    'le service affecté est « hors périmètre » (OUT_OF_SCOPE) et le commentaire de section n’est pas renseigné.',
  )),
  rule('out_of_scope_empty_comment', 'ko', [['service_actual', 'eq', 'OUT_OF_SCOPE'], ['section_comment', 'eq', '']], when(
    'the assigned service is "out of scope" (OUT_OF_SCOPE) and section comment is (empty).',
    'le service affecté est « hors périmètre » (OUT_OF_SCOPE) et le commentaire de section est vide.',
  )),
  rule('ashp_missing_comment', 'ko', [['service_actual', 'eq', 'ASHP'], ['section_comment', 'is_null']], when(
    'the assigned service is "ASHP" and section comment is not provided.',
    'le service affecté est « ASHP » et le commentaire de section n’est pas renseigné.',
  )),
  rule('ashp_empty_comment', 'ko', [['service_actual', 'eq', 'ASHP'], ['section_comment', 'eq', '']], when(
    'the assigned service is "ASHP" and section comment is (empty).',
    'le service affecté est « ASHP » et le commentaire de section est vide.',
  )),
  rule('section_type_non_pilotable_in_scope', 'ko', [['section_type', 'in', ['Reporting', 'Technique', 'Accounting']], ...NOT_SCOPED], when(
    'the section type is one of ( Reporting, Technique, Accounting ), the assigned service is not "out of scope" (OUT_OF_SCOPE) and the assigned service is not "ASHP".',
    'le type de section est Reporting, Technique ou Accounting, alors que le service affecté n’est ni « hors périmètre » (OUT_OF_SCOPE) ni « ASHP ».',
  )),
  rule('entity_prefix_nx_not_emea', 'ko', [['accounting_entity', 'starts_with', 'NX'], ['service_actual', 'ne', 'EMEA'], ['section_active', 'eq', true]], when(
    'the accounting entity prefix starts with "NX", currently assigned service is not "EMEA" and the section is active.',
    'l’entité comptable commence par « NX », le service actuellement affecté n’est pas « EMEA » et la section est active.',
  )),
  rule('financing_tick_ko_action_required', 'ko', [['financing_tick_ok', 'eq', false], ['section_active', 'eq', true]], when(
    'the financing tick is inconsistent and the section is active.',
    'la coche de financement est incohérente et la section est active.',
  )),
  rule('desactivated_section_active_service', 'ko', [['section_active', 'eq', false], ...NOT_SCOPED], when(
    'the section is deactivated, the assigned service is not "out of scope" (OUT_OF_SCOPE) and the assigned service is not "ASHP".',
    'la section est désactivée alors que le service affecté n’est ni « hors périmètre » (OUT_OF_SCOPE) ni « ASHP ».',
  )),
  rule('followed_madonne_without_section_mgr', 'ko', [['followed_madonne', 'eq', true], ['section_mgr_actual', 'is_null']], when(
    'the section is tracked in Madonne and currently assigned Section Manager is not provided.',
    'la section est suivie dans Madonne et aucun responsable de section n’est actuellement affecté.',
  )),
  rule('followed_madonne_without_unit_mgr', 'ko', [['followed_madonne', 'eq', true], ['unit_mgr_actual', 'is_null']], when(
    'the section is tracked in Madonne and currently assigned Unit Manager is not provided.',
    'la section est suivie dans Madonne et aucun responsable d’unité n’est actuellement affecté.',
  )),
  rule('active_section_no_service', 'ko', [['section_active', 'eq', true], ['service_actual', 'is_null']], when(
    'the section is active and currently assigned service is not provided.',
    'la section est active et aucun service n’est actuellement affecté.',
  )),
  rule('no_bu5_no_bu3_active_section', 'ko', [['section_active', 'eq', true], ['bu5_code', 'is_null'], ['bu3_code', 'is_null']], when(
    'the section is active, BU5 code (business unit level 5) is not provided and BU3 code (business unit level 3) is not provided.',
    'la section est active et ni le code BU5 (business unit de niveau 5) ni le code BU3 (business unit de niveau 3) ne sont renseignés.',
  )),
];

const ME_RULES: Json[] = [
  rule('uncategorized_entry', 'ko', [['macro_category', 'is_null']]),
  rule('low_confidence_ai', 'pending', [['ai_confidence', 'lt', 0.75]]),
  rule('macro_mismatch_history', 'ko', [['macro_matches_history', 'eq', false]]),
  rule('missing_justification', 'ko', [['justification', 'is_null'], ['amount_eur', 'ge', 100000]]),
];
const OD_RULES = MOCK_OD_RULES as unknown as Json[];
const GENERIC_RULES: Json[] = [
  rule('check_amount', 'ko', [['amount', 'gt', 1000000]]),
  rule('check_counterparty', 'ko', [['counterparty', 'is_null']]),
];

const lit = (value: string | number | boolean) => ({ type: 'literal', position: 0, value });
const col = (value: string) => ({ type: 'column', position: 0, value });
const call = (name: string, ...args: Json[]) => ({ type: 'call', position: 0, name, args });
const catRule = (rule_id: number, macro: string, submacro: string, conditions: Json[], enabled = true): Json => ({
  rule_id,
  enabled,
  macro_category: macro,
  submacro_category: submacro,
  conditions,
});
const ME_CATEGORIZATION: Json[] = [
  catRule(1, 'PNL', 'Fees & commissions', [{ column: 'account', op: 'starts_with', value: '706' }]),
  catRule(2, 'PNL', 'Provisions', [{ column: 'account', op: 'starts_with', value: '681' }]),
  catRule(3, 'PNL', 'FX revaluation', [{ column: 'journal', op: 'in', value: ['REVAL', 'FXREV'] }]),
  catRule(4, 'CRS', 'Reclassification', [{ column: 'label', op: 'contains', value: 'RECLASS' }]),
  catRule(5, 'CRS', 'Intercompany', [
    { expression_version: 1, expression: call('contains', col('counterparty'), lit('NX')) },
    { column: 'entity', op: 'not_in', value: ['NXFR'] },
  ]),
  catRule(6, 'PNL', 'Accruals', [{ column: 'journal', op: 'eq', value: 'ACCR' }]),
  catRule(7, 'CRS', 'Collateral', [
    {
      expression_version: 1,
      expression: {
        type: 'binary',
        position: 0,
        op: 'and',
        left: call('left', col('account'), lit(3)),
        right: { type: 'binary', position: 0, op: '>', left: col('amount_eur'), right: lit(50000) },
      },
    },
  ]),
  catRule(8, 'PNL', 'Manual adjustments', [{ column: 'user_department', op: 'eq', value: 'CCC' }], false),
];

type SourceSpec = [name: string, sheet: string | null];
function versionDoc(c: ControlSummary, sources: SourceSpec[], identity: string[], rules: Json[], params: Json = {}): Json {
  return {
    control_id: c.control_id,
    label: c.label,
    description: c['description'] ?? '',
    owner: c['owner'] ?? MOCK_USER.email,
    created_at: c['created_at'] ?? nowIso(),
    manager: c.manager ?? null,
    section_code: c.section_code ?? null,
    kure_status: c.kure_status ?? null,
    periodicity: c.periodicity ?? 'monthly',
    risk_level: c.risk_level ?? null,
    planning: c.planning ?? { steps: [] },
    data_ingestion: {
      sources: Object.fromEntries(
        sources.map(([name, sheet]) => [
          name,
          { mode: 'file', sheet, cell_range: null, header: { rows: 1 }, instruction: null, resolution: null, connection_ref: null, sql_ref: null },
        ]),
      ),
    },
    data_transformation: { engine: 'python', transform_ref: `${c.control_id}.transform`, params },
    process_control: { identity_columns: identity, default_status: 'ok', rules },
    action: { action: 'report', create_report: true, format: 'xlsx', template_id: null, send: false, send_target: null },
  };
}

/** control_id → version → document. Seeded lazily from MOCK_CONTROLS. */
const VERSIONS = new Map<string, Map<string, Json>>();

function seed(c: ControlSummary): Map<string, Json> {
  const docs = new Map<string, Json>();
  const at = (versions: string[], build: (i: number) => Json) => versions.forEach((v, i) => docs.set(v, build(i)));
  switch (c.control_id) {
    case 'section_setting': {
      const src: SourceSpec[] = [['perimeters', 'Perimeters'], ['rpg_fdi', 'RPG'], ['setting', 'Sections']];
      const ids = ['section_code', 'section_label'];
      at(['v001', 'v002', 'v003'], (i) => versionDoc(c, src, ids, structuredClone(SS_RULES.slice(0, [20, 22, 24][i]))));
      break;
    }
    case CATEGORIZATION: {
      const src: SourceSpec[] = [['synthese_od', 'OD'], ['synthese_od_q1', null], [MAPPING_SOURCE, 'Mapping']];
      // Fused control: its enrichment (the OD generation) runs first, in the same execution, and writes the synthesis.
      at(['v001', 'v002', 'v003', 'v004'], (i) => ({
        ...versionDoc(c, src, ['entry_id', 'account'], structuredClone(ME_RULES), {
          categorization_rules: structuredClone(ME_CATEGORIZATION.slice(0, [4, 6, 7, 8][i])),
        }),
        enrichment: { control_id: ENRICHMENT, version: null },
      }));
      break;
    }
    case 'od_data_generation':
      at(['v001', 'v002', 'v003'], (i) =>
        versionDoc(c, c.source_names.map((n) => [n, null]), ['entry_id', 'entity'], structuredClone(OD_RULES.slice(0, 5 + i))),
      );
      break;
    default:
      at(c.versions, () =>
        versionDoc(c, c.source_names.map((n) => [n, 'Data']), ['row_id'], structuredClone(GENERIC_RULES)),
      );
  }
  return docs;
}

function docsOf(c: ControlSummary): Map<string, Json> {
  let docs = VERSIONS.get(c.control_id);
  if (!docs) VERSIONS.set(c.control_id, (docs = seed(c)));
  return docs;
}

/** process_control.rules of a control version, so other mocks (audit) show the same rules as the Rules tab. */
export function mockVersionRules(controlId: string, version: string): Json[] | null {
  const c = findControl(controlId);
  const doc = c ? docOf(c, version) : null;
  return doc ? judgeRulesOf(doc) : null;
}

/** A version listed by another area's mock (wizard, assistant) gets the latest known document. */
function docOf(c: ControlSummary, version: string): Json | null {
  if (!c.versions.includes(version)) return null;
  const docs = docsOf(c);
  let doc = docs.get(version);
  if (!doc) {
    const known = [...docs.keys()].sort();
    const base = known.length ? docs.get(known[known.length - 1])! : versionDoc(c, c.source_names.map((n) => [n, 'Data']), ['row_id'], []);
    doc = structuredClone(base);
    docs.set(version, doc);
  }
  return doc;
}

function saveVersion(c: ControlSummary, doc: Json, makeChampion: boolean) {
  const max = Math.max(0, ...c.versions.map((v) => Number(v.replace(/^v/, '')) || 0));
  const version = `v${String(max + 1).padStart(3, '0')}`;
  docsOf(c).set(version, { ...structuredClone(doc), control_id: c.control_id });
  c.versions.push(version);
  if (makeChampion || !c.champion) c.champion = version;
  return reply(201, { control_id: c.control_id, version, is_champion: c.champion === version });
}

const championDoc = (c: ControlSummary): Json | null => (c.champion ? docOf(c, c.champion) : null);
/** The version whose categorization rules are read or changed: the champion unless another one is being worked on. */
const rulesDoc = (c: ControlSummary, version: unknown): Json | null => (typeof version === 'string' && version ? docOf(c, version) : championDoc(c));
const canPromoteRules = (): boolean => ['manager', 'admin'].includes(String(MOCK_USER.role));
const PROMOTION_RESERVED = 'Seul un manager ou un administrateur peut passer des règles en champion.';
const judgeRulesOf = (doc: Json): Json[] => ((doc['process_control'] as Json | undefined)?.['rules'] as Json[]) ?? [];
const catRulesOf = (doc: Json): Json[] =>
  (((doc['data_transformation'] as Json | undefined)?.['params'] as Json | undefined)?.['categorization_rules'] as Json[]) ?? [];
function withCatRules(doc: Json, rules: Json[]): Json {
  const next = structuredClone(doc);
  const dt = (next['data_transformation'] ??= {}) as Json;
  ((dt['params'] ??= {}) as Json)['categorization_rules'] = rules;
  return next;
}

// ---------------------------------------------------------------- mapping import (Rules tab)

const outcome = (r: Json) => ({
  macro_category: r['macro_category'],
  submacro_category: r['submacro_category'],
  enabled: r['enabled'] !== false,
});

/**
 * Rules "compiled" from an uploaded mapping file: the demo cannot read the workbook, so it derives a plausible
 * next mapping from the champion (one rule changed, one removed, two added), the same for the same champion.
 */
/**
 * The mock mapping file: the champion's rules without rule 8, rule 3 retouched, two new rules.
 * `replace` saves exactly that; `merge` keeps rule 8 (the file does not mention it).
 */
function importedMapping(doc: Json, mode: unknown = 'replace'): { rules: Json[]; digest: string; fileCount: number; kept: number } {
  const current = catRulesOf(doc);
  const merge = mode === 'merge';
  const next = Math.max(0, ...current.map((r) => Number(r['rule_id']))) + 1;
  const inFile = current.filter((r) => r['rule_id'] !== 8);
  const rules: Json[] = (merge ? current : inFile).map((r) =>
    r['rule_id'] === 3 ? { ...structuredClone(r), submacro_category: 'FX revaluation & hedging' } : structuredClone(r),
  );
  rules.push(
    catRule(next, 'CRS', 'Cash pooling', [{ column: 'journal', op: 'eq', value: 'POOL' }]),
    catRule(next + 1, 'PNL', 'Bank fees', [{ column: 'account', op: 'starts_with', value: '627' }]),
  );
  return {
    rules,
    digest: hex(`${merge ? 'merge' : 'replace'}:${JSON.stringify(rules)}`, 32),
    fileCount: inFile.length + 2,
    kept: merge ? current.length - inFile.length : 0,
  };
}

function rulesDiff(current: Json[], proposed: Json[], kept = 0): Json {
  const before = new Map(current.map((r) => [Number(r['rule_id']), r]));
  const after = new Map(proposed.map((r) => [Number(r['rule_id']), r]));
  const added = [...after.keys()].filter((id) => !before.has(id)).sort((a, b) => a - b);
  const removed = [...before.keys()].filter((id) => !after.has(id)).sort((a, b) => a - b);
  const common = [...after.keys()].filter((id) => before.has(id)).sort((a, b) => a - b);
  const changed = common.filter((id) => JSON.stringify(before.get(id)) !== JSON.stringify(after.get(id)));
  return {
    added,
    changed,
    removed,
    unchanged: common.length - changed.length - kept,
    kept,
    details: [
      ...changed.map((id) => ({ rule_id: id, kind: 'changed', before: outcome(before.get(id)!), after: outcome(after.get(id)!) })),
      ...added.map((id) => ({ rule_id: id, kind: 'added', before: null, after: outcome(after.get(id)!) })),
      ...removed.map((id) => ({ rule_id: id, kind: 'removed', before: outcome(before.get(id)!), after: null })),
    ],
  };
}

// ---------------------------------------------------------------- categorization activity

const OD_COLUMNS = ['entry_id', 'account', 'journal', 'label', 'counterparty', 'entity', 'amount_eur', 'user_department', 'currency'];
const ACTIVITY_ROWS = 4211;

function conditionColumns(rules: Json[]): string[] {
  const cols = new Set<string>();
  const walk = (n: unknown): void => {
    if (!n || typeof n !== 'object') return;
    const node = n as Json;
    if (node['type'] === 'column' && typeof node['value'] === 'string') cols.add(node['value']);
    Object.values(node).forEach((v) => (Array.isArray(v) ? v.forEach(walk) : walk(v)));
  };
  for (const r of rules) {
    for (const c of (r['conditions'] as Json[]) ?? []) {
      if (typeof c['column'] === 'string') cols.add(c['column']);
      walk(c['expression']);
    }
  }
  return [...cols].sort();
}

function ruleActivity(rules: Json[], runId: string | null, draft: boolean) {
  const active = rules.filter((r) => r['enabled'] !== false);
  const stats = active.map((r) => {
    const id = Number(r['rule_id']);
    const hits = hash(`${id}:${JSON.stringify(r['conditions'])}`) % 640;
    return { rule_id: id, pass: 1, macro_category: r['macro_category'], submacro_category: r['submacro_category'], hits };
  });
  // Rules 3 and 4 match the same FX reclass entries with different macros: one conflicting pair.
  const conflict = (id: number) => (stats.some((s) => s.rule_id === 3) && stats.some((s) => s.rule_id === 4) && (id === 3 || id === 4) ? 1 : 0);
  const rows = stats.map((s) => {
    const c = conflict(s.rule_id);
    const shared = c ? Math.min(37, s.hits) : 0;
    return { ...s, exclusive_hits: s.hits - shared, multi_hits: shared, overlap_partners: c, conflict_partners: c };
  });
  const withHit = rows.reduce((n, r) => n + r.exclusive_hits, 0) + (rows.some((r) => r.multi_hits) ? 37 : 0);
  const inConflict = rows.filter((r) => r.conflict_partners).length;
  return {
    rule_activity: {
      version: 1,
      rows_evaluated: ACTIVITY_ROWS,
      rows_with_hit: Math.min(withHit, ACTIVITY_ROWS),
      rules: rows,
      overlaps: inConflict ? [{ rule_ids: [3, 4], rows: 37, kind: 'conflict' }] : [],
      overlaps_truncated: false,
      summary: {
        active_rules: rows.length,
        rules_without_hit: rows.filter((r) => !r.hits).length,
        rules_with_overlap: inConflict,
        rules_in_conflict: inConflict,
        overlapping_pairs: inConflict ? 1 : 0,
        conflicting_pairs: inConflict ? 1 : 0,
        compatible_only_pairs: 0,
      },
      checks: [],
    },
    campaign_summary: null,
    run_id: runId,
    file: null,
    total_rows: ACTIVITY_ROWS,
    rules_source: 'inline',
    choice_origin: draft ? 'draft_preview' : 'latest_succeeded_run',
  };
}

// ---------------------------------------------------------------- mapping diagnostics

const MAPPING_ERRORS: [cell: string, dimension: 'macro' | 'submacro', kind: string, position: number, message: string, formula: string][] = [
  ['C4', 'macro', 'unknown_function', 4, "Unknown function 'containz'", "if(containz([label], 'FEES'), 'PNL', '')"],
  ['C7', 'macro', 'arity', 3, "Function 'left' expects 2 arguments, got 1", "if(left([account]) = '706', 'PNL', '')"],
  ['D7', 'submacro', 'unbalanced_parenthesis', 38, 'Missing closing parenthesis', "if(left([account], 3) = '706', 'Fees'"],
  ['C12', 'macro', 'unknown_column', 7, "Unknown column '[jounral]'", "if([jounral] in ('REVAL', 'FXREV'), 'PNL', '')"],
  ['D15', 'submacro', 'syntax', 22, "Unexpected token '=='", "if([journal] = 'ACCR' == true, 'Accruals', '')"],
  ['D18', 'submacro', 'string_literal', 31, 'Unterminated string literal', "if(contains([label], 'RECLASS), 'Reclassification', '')"],
  ['C21', 'macro', 'type_mismatch', 15, "Operator '>' cannot compare text and number", "if([amount_eur] > '50000', 'CRS', '')"],
];

function mappingSha(ctx: Json): string {
  return hex(`mapping:${ctx['filename'] ?? ctx['run_id'] ?? ''}:${ctx['version'] ?? ''}`, 64);
}
const isCorrected = (ctx: Json) => String(ctx['filename'] ?? '').startsWith(CORRECTED_PREFIX);

function mappingDiagnostics(ctx: Json) {
  const sha = mappingSha(ctx);
  const diagnostics = isCorrected(ctx)
    ? []
    : MAPPING_ERRORS.map(([cell, dimension, kind, position, message, original_formula]) => ({
        sheet: 'Mapping',
        row: Number(cell.slice(1)),
        cell,
        formula_type: dimension,
        kind,
        position,
        message,
        dimension,
        diagnostic_id: hex(`${sha}:${cell}`, 64),
        original_formula,
      }));
  return { version: String(ctx['version'] ?? 'v004'), source_sha256: sha, compiler_version: 1, status: diagnostics.length ? 'invalid' : 'valid', diagnostics };
}

const SUGGESTED: Record<string, string> = {
  C4: "if(contains([label], 'FEES'), 'PNL', '')",
  C7: "if(left([account], 3) = '706', 'PNL', '')",
  D7: "if(left([account], 3) = '706', 'Fees', '')",
  C12: "if([journal] in ('REVAL', 'FXREV'), 'PNL', '')",
  D15: "if([journal] = 'ACCR', 'Accruals', '')",
  D18: "if(contains([label], 'RECLASS'), 'Reclassification', '')",
};

/** Context must name exactly one of filename / run_id; returns an error reply when it does not. */
function badContext(id: string, ctx: Json) {
  if (!findControl(id)) return controlNotFound(id);
  if (id !== CATEGORIZATION) return fail(422, `Mapping correction is only available for ${CATEGORIZATION}`);
  if (!ctx['filename'] === !ctx['run_id']) return fail(422, 'Provide exactly one of filename or run_id');
  return null;
}

// ---------------------------------------------------------------- dispositions, evidence, occurrences

const DISPOSITIONS: Disposition[] = [
  ['service_incorrect', 'to_follow', 'OK', '2026-10-15T15:41:00', 'SEC4103|Structured Credit New York 1', 'lea.bernard@hermes.local', '01M7PZE8RK2A'],
  ['section_mgr_not_fdi', 'rejected', 'rejected', '2026-09-10T14:43:00', 'SEC4112|Prime Services Paris 2', 'marc.petit@hermes.local', null],
  ['section_mgr_not_fdi', 'accepted', 'yes', '2026-09-10T14:41:00', 'SEC4109|Fixed Income London 2', 'marc.petit@hermes.local', null],
  ['service_incorrect', 'to_follow', 'à trancher', '2026-09-10T14:39:00', 'SEC4106|Commodities Geneva 1', 'nadia.benali@hermes.local', null],
].map(([rule_name, judgment, reason, created_at, identity_key, author, run], i) => {
  const run_id = run ?? MOCK_EXECUTIONS.find((e) => e.control_id === 'section_setting' && e.started_at?.startsWith('2026-09-10'))?.run_id ?? '01M7PZE8RK2A';
  return {
    disposition_id: `disp_${hex(`ss:${i}`, 12)}`,
    control_id: 'section_setting',
    identity_key: identity_key!,
    rule_name: rule_name!,
    judgment: judgment!,
    reason: reason!,
    author: author!,
    reason_category: judgment === 'rejected' ? 'incorrect_data' : judgment === 'accepted' ? 'authorised_exception' : null,
    created_at: created_at!,
    revoked_at: null,
    control_version_at_disposition: created_at!.startsWith('2026-10') ? 'v003' : 'v001',
    run_id_at_disposition: run_id,
    valid_from_period: created_at!.slice(0, 7),
    valid_until_period: null,
  };
});

const EVIDENCE_TYPES = new Set(['xlsx', 'xlsm', 'csv', 'pdf', 'eml', 'txt']);
const MAX_EVIDENCE_BYTES = 25 * 1024 * 1024;
interface StoredEvidence extends EvidenceFile {
  blob: Blob;
}
const EVIDENCE = new Map<string, StoredEvidence[]>([
  [
    'section_setting',
    [
      { name: 'Attestation_SEC-C02_2026-11.pdf', size: 184_320, modified_at: '2026-11-19T09:12:00', content_type: 'pdf' },
      { name: 'Revue_managers_novembre.xlsx', size: 46_112, modified_at: '2026-11-18T17:40:00', content_type: 'xlsx' },
    ].map((f) => ({ ...f, blob: new Blob([`Mock evidence ${f.name}`], { type: 'application/octet-stream' }) })),
  ],
]);
const evidenceOf = (id: string) => EVIDENCE.get(id) ?? [];
const publicEvidence = ({ blob: _blob, ...file }: StoredEvidence): EvidenceFile => file;

const OCCURRENCE_STATUSES = ['in_progress', 'to_judge', 'validated', 'done', 'validated', 'waived'];

function occurrences(c: ControlSummary, limit: number): Json[] {
  const out: Json[] = [];
  const created = String(c['created_at'] ?? '2026-01-01').slice(0, 7);
  for (let i = 0; i < limit; i++) {
    const start = new Date(MOCK_TODAY.getFullYear(), MOCK_TODAY.getMonth() - i, 1);
    const end = new Date(start.getFullYear(), start.getMonth() + 1, 0);
    const key = `${start.getFullYear()}-${String(start.getMonth() + 1).padStart(2, '0')}`;
    if (key < created) break;
    const run = MOCK_EXECUTIONS.find((e) => e.control_id === c.control_id && e.started_at?.startsWith(key));
    const due = new Date(end.getFullYear(), end.getMonth() + 1, 10);
    let status = OCCURRENCE_STATUSES[i] ?? 'validated';
    if (status !== 'waived' && !run) status = i === 0 ? 'open' : 'late';
    const ymd = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    const owner = MOCK_PEOPLE[(i + 1) % MOCK_PEOPLE.length];
    out.push({
      id: 1000 + hash(`${c.control_id}:${key}`) % 9000,
      control_id: c.control_id,
      period_key: key,
      period_start: ymd(start),
      period_end: ymd(end),
      due_at: `${ymd(due)}T18:00:00`,
      owner_sub: `u-${hex(owner, 4)}`,
      owner_name: owner.split('@')[0].split('.').map((p) => p[0].toUpperCase() + p.slice(1)).join(' '),
      status,
      control_version: run?.control_version ?? c.champion,
      current_run_id: run?.run_id ?? null,
      ko_total: run?.n_ko ?? null,
      ko_unjudged: run?.n_ko == null ? null : status === 'to_judge' ? Math.round(run.n_ko * 0.12) : 0,
      waived_reason: status === 'waived' ? 'Closing freeze: control waived by the CCC committee' : null,
      closed_at: status === 'done' || status === 'validated' ? `${ymd(due)}T10:00:00` : null,
      closed_by: status === 'done' || status === 'validated' ? owner : null,
      validated_at: status === 'validated' ? `${ymd(due)}T16:30:00` : null,
      validated_by: status === 'validated' ? 'camille.durand@hermes.local' : null,
      created_at: `${ymd(start)}T00:05:00`,
    });
  }
  return out;
}

// ---------------------------------------------------------------- source checks

const PREVIEW_COLUMNS: Record<string, string[]> = {
  entries_od: ['Key', 'Entity', 'Account', 'Section', 'Amount', 'Currency', 'Posting_Date', 'Operator_ID', 'Validator_ID'],
  accounts: ['Account', 'Label', 'PCI_Classification', 'Account_Typology'],
  fx_rates: ['Currency', 'Rate_Date', 'Rate'],
  perimeters: ['Section', 'Service', 'T_NT', 'BU3', 'BU5'],
};

/** Sources a version declares, then those of its enrichment (fused control): each is read as its own definition says. */
function declaredSources(doc: Json | null): Record<string, Json> {
  const own = ((doc?.['data_ingestion'] as Json | undefined)?.['sources'] ?? {}) as Record<string, Json>;
  const enrichment = findControl(String((doc?.['enrichment'] as Json | undefined)?.['control_id'] ?? ''));
  const theirs = enrichment ? (((championDoc(enrichment)?.['data_ingestion'] as Json | undefined)?.['sources'] ?? {}) as Record<string, Json>) : {};
  return { ...theirs, ...own };
}

/** A launch of a fused control that does not bring the synthesis: its enrichment runs first, in the same execution. */
const isFusedLaunch = (doc: Json | null, sources: Record<string, unknown>): boolean => !!doc?.['enrichment'] && !sources['synthese_od'];

/** POST /controls/{id}/preview-source. Files with "entries" or "_fr" in their name are written with ";". */
function previewSource(id: string, body: Json) {
  const c = findControl(id);
  if (!c) return controlNotFound(id);
  const name = String(body['source_name'] ?? '');
  const filename = String(body['filename'] ?? '');
  const doc = docOf(c, String(body['version'] ?? c.champion ?? ''));
  const source = declaredSources(doc)[name];
  if (!source) return fail(422, `Source inconnue : '${name}'.`);
  const columns = PREVIEW_COLUMNS[name] ?? ['Code', 'Label', 'Value', 'Updated_On'];
  const cell = (col: string, i: number): string =>
    col === 'Amount' ? `${((hash(`${filename}${i}`) % 2_000_000) / 100 - 5000).toFixed(2).replace('.', ',')}` : `${col.split('_')[0]}-${100 + i}`;
  const rows = Array.from({ length: 20 }, (_, i) => columns.map((col) => cell(col, i)));
  if (!filename.toLowerCase().endsWith('.csv'))
    return { mode: 'xlsx', columns, rows, truncated: true, sheet: (source['sheet'] as string | null) ?? 'Data' };
  const actual = /entries|_fr/i.test(filename) ? ';' : ',';
  const declared = (source['separator'] as string | undefined) ?? ',';
  const chosen = (body['separator'] as string | null) ?? null;
  const used = chosen ?? actual;
  const csv = (row: string[]) => row.join(actual);
  const split = (line: string) => line.split(used);
  return {
    mode: 'csv',
    columns: split(csv(columns)),
    rows: rows.map((r) => split(csv(r))),
    truncated: true,
    separator: used,
    detected_separator: actual,
    declared_separator: declared,
    encoding: (body['encoding'] as string | null) ?? (source['encoding'] as string | undefined) ?? 'utf-8-sig',
  };
}

function validateSource(id: string, body: Json) {
  const c = findControl(id);
  if (!c) return controlNotFound(id);
  const rulesSource = body['rules_source'];
  if (rulesSource != null && id !== CATEGORIZATION) return fail(422, `rules_source is only accepted for ${CATEGORIZATION}`);
  const name = String(body['source_name'] ?? '');
  const filename = String(body['filename'] ?? '');
  if (!filename) return fail(422, 'filename is required');
  const version = String(body['version'] ?? c.champion ?? '');
  const doc = docOf(c, version);
  if (!doc) return fail(404, `Version '${version}' not found`);
  const sources = declaredSources(doc);
  const size_mb = Math.round((0.4 + (hash(filename) % 260) / 100) * 10) / 10;
  const base = { sheets_found: [] as string[], sheets_required: [] as string[], size_mb, n_rows: null as number | null };
  if (!sources[name]) return { ...base, ok: false, errors: [`Source '${name}' is not declared in ${version}`], warnings: [] };
  const sheet = sources[name]['sheet'] as string | null;
  const required = sheet ? [sheet] : [];
  if (name === MAPPING_SOURCE && rulesSource === 'inline')
    return { ...base, ok: true, errors: [], warnings: ['Mapping ignored: the inline rules of the version are used.'], sheets_required: required };
  if (/invalid|wrong/i.test(filename))
    return { ...base, ok: false, errors: [`Sheet "${sheet ?? 'Data'}" not found in ${filename}`], warnings: [], sheets_found: ['Sheet1'], sheets_required: required };
  const found = sheet ? [sheet, 'Notes'] : [];
  if (name === MAPPING_SOURCE && !filename.startsWith(CORRECTED_PREFIX))
    return {
      ...base,
      ok: false,
      errors: [`${MAPPING_ERRORS.length} invalid formulas in the categorization mapping (sheet "Mapping").`],
      warnings: [],
      sheets_found: found,
      sheets_required: required,
      n_rows: 214,
    };
  return {
    ...base,
    ok: true,
    errors: [],
    warnings: hash(filename) % 3 === 0 ? ['3 empty rows were ignored'] : [],
    sheets_found: found,
    sheets_required: required,
    n_rows: 1200 + (hash(filename) % 6000),
  };
}

function launch(id: string, body: Json) {
  const c = findControl(id);
  if (!c) return controlNotFound(id);
  if (body['rules_source'] != null && id !== CATEGORIZATION) return fail(422, `rules_source is only accepted for ${CATEGORIZATION}`);
  const version = String(body['version'] ?? c.champion ?? '');
  const doc = docOf(c, version);
  if (!doc) return fail(404, `Version '${version}' not found`);
  const sources = (body['sources'] ?? {}) as Record<string, string>;
  const dropsMapping = id === CATEGORIZATION && body['rules_source'] === 'inline';
  const optional = new Set(c.optional_source_names ?? []);
  // Bringing the synthesis keeps a fused control a plain categorization: the sources of its enrichment are not asked.
  const fused = isFusedLaunch(doc, sources);
  const asked = doc['enrichment'] && !fused ? ['synthese_od'] : c.source_names;
  const missing = asked.filter((n) => !sources[n] && !optional.has(n) && !(dropsMapping && n === MAPPING_SOURCE));
  if (missing.length) return fail(422, fused ? `Sources requises manquantes : ${missing.join(', ')}.` : `Missing sources: ${missing.join(', ')}`);
  const started = nowIso();
  const run_id = `01M9${hex(`${id}:${started}`, 10).toUpperCase()}`;
  const run: ExecutionSummary = {
    run_id,
    control_id: id,
    control_version: version,
    control_date: (body['control_date'] as string | undefined) ?? started.slice(0, 10),
    launched_by: MOCK_USER.email ?? null,
    launched_by_name: MOCK_USER.name ?? null,
    status: 'queued',
    sources,
    status_counts: {},
    n_rows: null,
    n_ok: null,
    n_ko: null,
    n_pending: null,
    n_new_ko: null,
    duration_s: null,
    send_status: null,
    report_format: null,
    excel_available: false,
    started_at: started,
    ended_at: null,
    error: null,
    audit_available: false,
    // A fused launch of the demo stops at its enrichment (coherence KO): the page then offers to continue or rerun.
    ...(fused
      ? {
          transform_metrics: {
            fusion: { enrichment_control_id: ENRICHMENT, enrichment_version: findControl(ENRICHMENT)?.champion ?? 'v001', phase: 'enrichment', frozen_sources: {} },
            enrichment: {
              control_id: ENRICHMENT,
              status_counts: { ok: 4820, ko: 162, pending: 0 },
              n_rows: 4982,
              rules: MOCK_OD_RULES.map(({ name, status, enabled }) => ({ name, status, enabled })),
              transform_metrics: { anomaly_origins: MOCK_ANOMALY_ORIGINS },
              duration_s: 12,
            },
            halts: true,
          },
        }
      : {}),
  };
  MOCK_EXECUTIONS.unshift(run);
  c.last_execution = { run_id, status: 'queued', started_at: started };
  simulate(run_id, 12000, { ...finalCounts(4812, 37, 6, 3), excel_available: id !== 'od_data_generation' });
  return reply(202, { run_id, control_id: id, control_version: version, status: 'queued', warnings: [] });
}

// ---------------------------------------------------------------- routes

/** Resolves `params[0]` to a control (404 otherwise); `body` defaults to `{}`. */
// =====================================================================================
// Settings tables stored with the champion version (/controls/{id}/reference-tables)
// =====================================================================================

type RefRow = Record<string, string>;
type RefTables = Record<string, RefRow[]>;
const BU2 = 'eMatch - Business unit 2 - Full name';
const BU3 = 'eMatch - Business unit 3 - Full name';
const BU5 = 'eMatch - Business unit 5 - Domain name';
const REF_SHEETS: Record<string, { columns: string[]; key: string[]; required: string[] }> = {
  DefaultService_BU_Section: {
    columns: [BU2, BU3, BU5, 'Section', 'Section label', 'Service', 'Comment', 'Financing Tick', 'Mode'],
    key: [BU2, BU3, BU5, 'Section', 'Section label'],
    required: ['Service'],
  },
  Default_EntityService: {
    columns: ['Entity', 'Followed', 'Default Comment', 'Default Service', 'Mode'],
    key: ['Entity'],
    required: ['Entity', 'Default Service'],
  },
  Section_Type_NotEligible: { columns: ['Section type', 'Reference source', 'Eligible'], key: ['Section type', 'Reference source'], required: ['Eligible'] },
  Manager_List_PortoSide: { columns: ['Manager', 'Code_UO', 'Label UO', 'Long Label'], key: ['Code_UO'], required: ['Manager', 'Code_UO'] },
};
const refRow = (sheet: string, values: Record<string, string | undefined>): RefRow => ({
  ...Object.fromEntries(REF_SHEETS[sheet].columns.map((c) => [c, values[c] ?? ''])),
  Active: values['Active'] ?? 'True',
});
const REF_SEED: RefTables = {
  DefaultService_BU_Section: [
    { [BU2]: 'INACTIF', Service: 'HP', Comment: 'HP - BU2 = INACTIF', Mode: 'Force' },
    { [BU2]: 'Pole BGC', Service: 'CMFR', Mode: 'CMF/CMFR' },
    { [BU3]: 'Global Markets', Service: 'CMFR', Mode: 'CMF/CMFR' },
    { [BU3]: 'Global Trade', Service: 'CMF', 'Financing Tick': 'True', Mode: 'CMF/CMFR' },
    { [BU5]: 'Pole Paiements', Service: 'HP', Comment: 'HP - BU5 = Pole Paiements', Mode: 'Force' },
    { Section: '2F1', Service: 'CMFR', Comment: 'CMFR - 2F1 Followed due to OSI reco', Mode: 'Force' },
    { 'Section label': 'Titre de PART', Service: 'HP', Comment: 'HP - Titres de participations', Mode: 'Force' },
  ].map((r) => refRow('DefaultService_BU_Section', r)),
  Default_EntityService: [
    { Entity: 'NX', Followed: 'True', 'Default Service': 'CMF', Mode: 'CMF/CMFR' },
    { Entity: 'PA', Followed: 'True', 'Default Service': 'PnL-BS-PA', Mode: 'CMF/CMFR' },
    { Entity: 'NX253', Followed: 'False', 'Default Comment': 'HP - Entity desactivated', 'Default Service': 'HP', Mode: 'Force' },
  ].map((r) => refRow('Default_EntityService', r)),
  Section_Type_NotEligible: [
    { 'Section type': 'Reporting', Eligible: 'False' },
    { 'Section type': 'Technique', Eligible: 'False' },
    { 'Reference source': 'eMATCH', Eligible: 'False' },
  ].map((r) => refRow('Section_Type_NotEligible', r)),
  Manager_List_PortoSide: [
    { Manager: 'M. Okafor', Code_UO: 'SN98560131', 'Label UO': 'PT-BSA-FIN-FDI CCC EMCO', 'Long Label': 'PT-BSA-FIN-FDI CCC GLOBAL MARKETS EQUITY' },
    { Manager: 'A. Piedade', Code_UO: 'SN32070464', 'Label UO': 'PT-BSA-FIN-FDI CCC APAC', 'Long Label': 'PT-BSA-FIN-FDI CCC INT APAC' },
  ].map((r) => refRow('Manager_List_PortoSide', r)),
};

function refTablesOf(c: ControlSummary): RefTables {
  const doc = championDoc(c);
  if (doc && !doc['reference_tables'] && c.control_id === 'section_setting') doc['reference_tables'] = structuredClone(REF_SEED);
  return structuredClone((doc?.['reference_tables'] as RefTables | undefined) ?? Object.fromEntries(Object.keys(REF_SHEETS).map((s) => [s, []])));
}

const refKey = (sheet: string, row: RefRow) => REF_SHEETS[sheet].key.map((c) => (row[c] ?? '').toUpperCase()).join('|');
const refKeyLabel = (sheet: string, row: RefRow) =>
  REF_SHEETS[sheet].key
    .filter((c) => row[c])
    .map((c) => `${c} = ${row[c]}`)
    .join(' · ') || '(ligne sans critère)';

function refDiff(before: RefTables, after: RefTables): Json[] {
  const changes: Json[] = [];
  for (const sheet of Object.keys(REF_SHEETS)) {
    const old = new Map((before[sheet] ?? []).map((r) => [refKey(sheet, r), r]));
    const next = new Map((after[sheet] ?? []).map((r) => [refKey(sheet, r), r]));
    for (const [key, row] of next) {
      const previous = old.get(key);
      const columns = previous ? [...REF_SHEETS[sheet].columns, 'Active'].filter((c) => previous[c] !== row[c]) : [];
      if (!previous) changes.push({ sheet, change: 'added', key: refKeyLabel(sheet, row), before: null, after: row });
      else if (columns.length) changes.push({ sheet, change: 'changed', key: refKeyLabel(sheet, row), before: previous, after: row, columns });
    }
    for (const [key, row] of old) if (!next.has(key)) changes.push({ sheet, change: 'removed', key: refKeyLabel(sheet, row), before: row, after: null });
  }
  return changes;
}

function refErrors(tables: RefTables): string[] {
  const errors: string[] = [];
  for (const [sheet, spec] of Object.entries(REF_SHEETS))
    (tables[sheet] ?? []).forEach((row, i) => {
      for (const c of spec.required) if (!row[c]) errors.push(`${sheet}, ligne ${i + 1} : « ${c} » est obligatoire.`);
      if (!spec.key.some((c) => row[c])) errors.push(`${sheet}, ligne ${i + 1} : aucun critère renseigné (${spec.key.join(', ')}).`);
    });
  return errors;
}

/** Row operations, like the back end: one row per match, or an error. A file import cannot be parsed here, so it proposes a fixed edit. */
function refPreview(c: ControlSummary, body: unknown): Json {
  const current = refTablesOf(c);
  const proposed = structuredClone(current);
  const errors: string[] = [];
  const raw = body instanceof FormData ? body.get('operations') : null;
  const operations: Json[] =
    typeof raw === 'string'
      ? (JSON.parse(raw) as Json[])
      : [
          { op: 'update', sheet: 'DefaultService_BU_Section', match: { Section: '2F1' }, row: { Service: 'CMF', Comment: 'CMF - 2F1' } },
          { op: 'add', sheet: 'DefaultService_BU_Section', row: { [BU3]: 'Real Assets', Service: 'CMF', 'Financing Tick': 'True', Mode: 'CMF/CMFR' } },
        ];
  operations.forEach((o, i) => {
    const sheet = String(o['sheet']);
    const spec = REF_SHEETS[sheet];
    if (!spec) return void errors.push(`Opération ${i + 1} : feuille inconnue « ${sheet} ».`);
    const row = (o['row'] ?? {}) as RefRow;
    const match = (o['match'] ?? {}) as RefRow;
    const unknown = [...Object.keys(row), ...Object.keys(match)].filter((col) => !spec.columns.includes(col));
    if (unknown.length) return void errors.push(`Opération ${i + 1} : colonne inconnue dans ${sheet} : ${unknown.join(', ')}.`);
    if (o['op'] === 'add') return void proposed[sheet].push(refRow(sheet, row));
    const found = proposed[sheet].filter((r) => Object.keys(match).length && Object.entries(match).every(([col, v]) => (r[col] ?? '').toUpperCase() === String(v).toUpperCase()));
    if (found.length !== 1) return void errors.push(`Opération ${i + 1} : ${found.length} ligne(s) correspondent dans ${sheet} ; une seule attendue.`);
    if (o['op'] === 'update') Object.assign(found[0], row);
    else found[0]['Active'] = o['op'] === 'activate' ? 'True' : 'False';
  });
  return { base_version: c.champion, tables: proposed, diff: refDiff(current, proposed), errors: [...errors, ...refErrors(proposed)] };
}

function refSave(c: ControlSummary, body: Json) {
  if (MOCK_USER.role !== 'admin') return fail(403, 'Seuls les administrateurs peuvent modifier le paramétrage.');
  if (body['base_version'] !== c.champion)
    return fail(409, `Le paramétrage a changé depuis l'aperçu (version ${c.champion}, aperçu sur ${String(body['base_version'])}). Recharger puis recommencer.`);
  const tables = body['tables'] as RefTables;
  const errors = refErrors(tables);
  if (errors.length) return fail(422, errors.join(' '));
  refTablesOf(c);
  return saveVersion(c, { ...championDoc(c)!, reference_tables: tables }, !!body['make_champion']);
}

const withControl =
  (handle: (c: ControlSummary, ctx: MockContext) => unknown) =>
  (ctx: MockContext): unknown => {
    const c = findControl(ctx.params[0]);
    return c ? handle(c, { ...ctx, body: ctx.body ?? {} }) : controlNotFound(ctx.params[0]);
  };

export const controlsMocks: MockRoute[] = [
  // ---- Settings tables ----
  {
    method: 'GET',
    path: /^\/controls\/([^/]+)\/reference-tables$/,
    handle: withControl((c) => {
      const stored = !!championDoc(c)?.['reference_tables'] || c.control_id === 'section_setting';
      return {
        control_id: c.control_id,
        version: c.champion,
        tables: refTablesOf(c),
        sheets: Object.fromEntries(Object.entries(REF_SHEETS).map(([name, spec]) => [name, spec.columns])),
        stored,
      };
    }),
  },
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/reference-tables\/preview$/,
    handle: (ctx) => {
      const c = findControl(ctx.params[0]);
      return c ? refPreview(c, ctx.body) : controlNotFound(ctx.params[0]);
    },
  },
  { method: 'POST', path: /^\/controls\/([^/]+)\/reference-tables$/, handle: withControl((c, { body }) => refSave(c, body as Json)) },
  // ---- Versions ----
  {
    method: 'GET',
    path: /^\/controls\/([^/]+)\/versions\/([^/]+)$/,
    handle: withControl((c, { params: [, v] }) => docOf(c, v) ?? fail(404, `Version '${v}' not found`)),
  },
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/versions$/,
    handle: withControl((c, { body }) =>
      body['definition'] ? saveVersion(c, body['definition'] as Json, !!body['make_champion']) : fail(422, 'definition is required'),
    ),
  },
  {
    method: 'DELETE',
    path: /^\/controls\/([^/]+)\/versions\/([^/]+)$/,
    handle: withControl((c, { params: [, v] }) => {
      if (!c.versions.includes(v)) return fail(404, `Version '${v}' not found`);
      if (c.champion === v) return fail(409, `Version ${v} is the champion; promote another version first`);
      c.versions.splice(c.versions.indexOf(v), 1);
      docsOf(c).delete(v);
      return reply(204, null);
    }),
  },
  {
    method: 'PUT',
    path: /^\/controls\/([^/]+)\/description$/,
    handle: withControl((c, { body }) => {
      const doc = championDoc(c);
      if (!doc) return fail(404, `${c.control_id} : aucun champion`);
      const text = String(body['description'] ?? '').trim();
      if (text.length > 4000) return fail(422, 'La description dépasse 4000 caractères');
      c['description'] = text || null;
      return saveVersion(c, { ...structuredClone(doc), description: text }, body['make_champion'] !== false);
    }),
  },
  {
    method: 'PUT',
    path: /^\/controls\/([^/]+)\/champion$/,
    handle: withControl((c, { body }) => {
      const v = String(body['version'] ?? '');
      if (!c.versions.includes(v)) return fail(404, `Version '${v}' not found`);
      c.champion = v;
      return { control_id: c.control_id, version: v, is_champion: true };
    }),
  },
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/versions\/([^/]+)\/toggle-rules$/,
    handle: withControl((c, { params: [, v], body }) => {
      const doc = docOf(c, v);
      if (!doc) return fail(404, `Version '${v}' not found`);
      const enabled = new Set((body['enabled_rules'] as string[]) ?? []);
      const next = structuredClone(doc);
      const rules = judgeRulesOf(next);
      const unknown = [...enabled].filter((n) => !rules.some((r) => r['name'] === n));
      if (unknown.length) return fail(422, `Unknown rules: ${unknown.join(', ')}`);
      rules.forEach((r) => (r['enabled'] = enabled.has(String(r['name']))));
      return saveVersion(c, next, !!body['make_champion']);
    }),
  },

  // ---- Launch ----
  { method: 'POST', path: /^\/controls\/([^/]+)\/executions$/, handle: ({ params: [id], body }) => launch(id, body ?? {}) },
  { method: 'POST', path: /^\/controls\/([^/]+)\/validate-source$/, handle: ({ params: [id], body }) => validateSource(id, body ?? {}) },
  { method: 'POST', path: /^\/controls\/([^/]+)\/preview-source$/, handle: ({ params: [id], body }) => previewSource(id, body ?? {}) },
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/dry-run$/,
    handle: withControl((c, { body }) => {
      if (body['rules_source'] != null && c.control_id !== CATEGORIZATION)
        return fail(422, `rules_source is only accepted for ${CATEGORIZATION}`);
      let version = String(body['version'] ?? c.champion ?? '');
      let doc = docOf(c, version);
      if (!doc) return fail(404, `Version '${version}' not found`);
      // Fused launch: the dry run is the one of the enrichment, with its own sources.
      const enrichment = isFusedLaunch(doc, (body['sources'] ?? {}) as Json) ? findControl(ENRICHMENT) : undefined;
      if (enrichment?.champion) {
        c = enrichment;
        version = enrichment.champion;
        doc = docOf(c, version)!;
      }
      const pc = doc['process_control'] as Json;
      const identity = (pc['identity_columns'] as string[]) ?? [];
      const ruleCols = [...new Set(judgeRulesOf(doc).flatMap((r) => ((r['all_of'] ?? r['any_of'] ?? r['none_of']) as Json[]).map((x) => String(x['column']))))];
      // One rule column is absent from the sample so the result shows what a failing check looks like.
      const missing = c.control_id === 'section_setting' ? ['bu3_code'] : [];
      const columns = [...identity, ...ruleCols.filter((x) => !missing.includes(x))];
      return {
        control_id: c.control_id,
        version,
        n_rows_sampled: Number(body['sample_rows'] ?? 200),
        columns,
        missing_rule_columns: missing.filter((m) => ruleCols.includes(m)),
        missing_identity_columns: [],
        ok: !missing.some((m) => ruleCols.includes(m)),
      };
    }),
  },

  // ---- Categorization mapping correction ----
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/mapping-diagnostics$/,
    handle: ({ params: [id], body }) => badContext(id, body ?? {}) ?? mappingDiagnostics(body),
  },
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/mapping-assistance$/,
    handle: ({ params: [id], body }) => {
      const ctx = (body ?? {}) as Json;
      const bad = badContext(id, ctx);
      if (bad) return bad;
      if (ctx['expected_sha256'] !== mappingSha(ctx)) return fail(409, 'The mapping file changed since the diagnostics were computed');
      const ids = (ctx['diagnostic_ids'] as string[]) ?? [];
      if (!ids.length || ids.length > 5) return fail(422, 'diagnostic_ids must contain between 1 and 5 ids');
      const diags = mappingDiagnostics(ctx).diagnostics;
      const results = ids.map((diagnostic_id) => {
        const d = diags.find((x) => x.diagnostic_id === diagnostic_id);
        if (!d) return { diagnostic_id, explanation: 'Unknown diagnostic.', suggested_formula: null, warnings: [], status: 'no_suggestion' };
        const suggestion = SUGGESTED[d.cell] ?? null;
        return {
          diagnostic_id,
          explanation: `${d.message}. The formula in ${d.sheet}!${d.cell} cannot be compiled, so its ${d.dimension} category is never assigned.`,
          suggested_formula: suggestion,
          warnings: d.kind === 'unknown_column' ? ['Check that [journal] is the intended column.'] : [],
          status: suggestion ? 'suggestion_valid' : 'no_suggestion',
        };
      });
      return { model: 'gpt-5.6-sol', results };
    },
  },
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/mapping-corrections$/,
    handle: ({ params: [id], body }) => {
      const ctx = (body ?? {}) as Json;
      const bad = badContext(id, ctx);
      if (bad) return bad;
      if (ctx['confirmed'] !== true) return fail(422, 'confirmed must be true');
      if (ctx['expected_sha256'] !== mappingSha(ctx)) return fail(409, 'The mapping file changed since the diagnostics were computed');
      const corrections = (ctx['corrections'] as Json[]) ?? [];
      if (!corrections.length) return fail(422, 'corrections must not be empty');
      const known = new Set(mappingDiagnostics(ctx).diagnostics.map((d) => d.diagnostic_id));
      if (corrections.some((x) => !known.has(String(x['diagnostic_id'])))) return fail(422, 'Unknown diagnostic_id');
      return reply(201, { name: `${CORRECTED_PREFIX}${hex(JSON.stringify(corrections), 32)}.xlsx`, size: 48_640, modified_at: nowIso() });
    },
  },

  // ---- Categorization rules ----
  {
    method: 'GET',
    path: /^\/controls\/([^/]+)\/categorization-rules$/,
    handle: withControl((c, { query }) => {
      const doc = rulesDoc(c, query.get('version'));
      return doc ? catRulesOf(doc) : fail(404, `Version '${query.get('version')}' not found`);
    }),
  },
  // ---- Rule editor: a rule written as the two formulas of a mapping row ----
  {
    method: 'GET',
    path: /^\/controls\/([^/]+)\/categorization-rules\/formula\/columns$/,
    handle: withControl((c, { query }) => {
      const rules = catRulesOf(rulesDoc(c, query.get('version')) ?? {});
      const run = MOCK_EXECUTIONS.find((e) => e.control_id === c.control_id && e.status === 'succeeded');
      const data = run ? [...OD_COLUMNS].sort() : [];
      return {
        columns: [...new Set([...conditionColumns(rules), ...data, 'Macro_Category', 'Submacro_Category'])].sort(),
        data_columns: data,
        run_id: run?.run_id ?? null,
      };
    }),
  },
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/categorization-rules\/formula\/check$/,
    handle: withControl((_, { body }) => mockCheckFormulas(body['macro_formula'], body['submacro_formula'], Number(body['rule_id'] ?? 1))),
  },
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/categorization-rules\/formula\/assist$/,
    handle: withControl((_, { body }) => mockAssistFormula(body['dimension'] === 'submacro' ? 'submacro' : 'macro', String(body['formula'] ?? ''))),
  },
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/categorization-rules\/formula$/,
    handle: withControl((c, { body }) => {
      if (body['make_champion'] && !canPromoteRules()) return fail(403, PROMOTION_RESERVED);
      const doc = rulesDoc(c, body['base_version']);
      if (!doc) return fail(404, `Version '${String(body['base_version'])}' not found`);
      const rules = catRulesOf(doc);
      const create = !!body['create'];
      const ruleId = Number(body['rule_id'] ?? Math.max(0, ...rules.map((r) => Number(r['rule_id']))) + 1);
      const checked = mockCheckFormulas(body['macro_formula'], body['submacro_formula'], ruleId, body['enabled'] !== false);
      if (!checked['valid']) return fail(422, { message: 'Les formules de la règle ne sont pas valides.', diagnostics: checked['diagnostics'] });
      const place = rules.findIndex((r) => Number(r['rule_id']) === ruleId);
      if (create && place >= 0) return fail(409, `Le numéro ${ruleId} est déjà celui d'une autre règle.`);
      if (!create && place < 0) return fail(404, `Règle de catégorisation ${ruleId} introuvable.`);
      const next = create ? [...rules, checked['rule'] as Json] : rules.map((r, i) => (i === place ? (checked['rule'] as Json) : r));
      const saved = saveVersion(c, withCatRules(doc, next), !!body['make_champion']) as MockReply;
      return reply(201, { ...(saved.body as Json), rule_id: ruleId });
    }),
  },
  {
    method: 'GET',
    path: /^\/controls\/([^/]+)\/categorization-rules\/(\d+)\/formula$/,
    handle: withControl((c, { params: [, ruleId], query }) => {
      const rule = catRulesOf(rulesDoc(c, query.get('version')) ?? {}).find((r) => Number(r['rule_id']) === Number(ruleId));
      return rule ? mockOpenRule(rule) : fail(404, `Règle de catégorisation ${ruleId} introuvable.`);
    }),
  },
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/categorization-rules\/activity$/,
    handle: withControl((c, { body }) => {
      const run = MOCK_EXECUTIONS.find((e) => e.control_id === c.control_id && e.status === 'succeeded');
      if (!run) return fail(404, 'No succeeded execution to preview the rules on');
      const draft = Array.isArray(body['rules']);
      return ruleActivity(draft ? (body['rules'] as Json[]) : catRulesOf(championDoc(c) ?? {}), run.run_id, draft);
    }),
  },
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/categorization-rules\/import\/preview$/,
    handle: withControl((c, { body }) => {
      if (c.control_id !== CATEGORIZATION) return fail(422, 'Seul le contrôle de catégorisation importe un fichier de mapping.');
      const doc = championDoc(c);
      if (!doc) return fail(422, "Ce contrôle n'a pas de version champion.");
      const filename = String(body['filename'] ?? '');
      // A file named "…erreur…" / "…broken…" has formulas in error: the same ones the correction panel lists.
      const failing = /erreur|formule|broken/i.test(filename) ? mappingDiagnostics({ filename, version: c.champion }).diagnostics : [];
      if (failing.length)
        return fail(422, {
          message: `${failing.length} formule(s) du mapping ne se compilent pas.`,
          diagnostics: failing.map(({ sheet, row, cell, formula_type, kind, position, message }) => ({ sheet, row, cell, formula_type, kind, position, message })),
        });
      const mode = body['mode'] === 'merge' ? 'merge' : 'replace';
      const { rules, digest, fileCount, kept } = importedMapping(doc, mode);
      // A file named like an export comes from the champion; "…ancien…" / "…old…" from an earlier version.
      const exported = /regles_categorisation|export/i.test(filename);
      const outdated = exported && /ancien|old/i.test(filename);
      return {
        filename,
        champion: c.champion,
        rule_count: fileCount,
        rules_digest: digest,
        rules,
        diff: rulesDiff(catRulesOf(doc), rules, kept),
        macro_categories: [...new Set(rules.map((r) => String(r['macro_category'])))].sort(),
        criteria_columns: [],
        mode,
        result_count: rules.length,
        source_version: exported ? (outdated ? 'v001' : c.champion) : null,
        source_outdated: outdated,
      };
    }),
  },
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/categorization-rules\/export$/,
    handle: withControl((c, { body }) => {
      if (c.control_id !== CATEGORIZATION) return fail(422, 'Seul le contrôle de catégorisation exporte ses règles.');
      const rules = catRulesOf(rulesDoc(c, body['version']) ?? {});
      const wanted = Array.isArray(body['rule_ids']) ? new Set((body['rule_ids'] as unknown[]).map(Number)) : null;
      const unknown = wanted ? [...wanted].filter((id) => !rules.some((r) => Number(r['rule_id']) === id)) : [];
      if (unknown.length) return fail(422, `Règle(s) absente(s) de la version championne : ${unknown.join(', ')}. Rechargez la page.`);
      const selected = rules.filter((r) => !wanted || wanted.has(Number(r['rule_id'])));
      if (!selected.length) return fail(422, 'Aucune règle à exporter.');
      // Not a real workbook: the mock only proves the download; the columns are those of the back end.
      const lines = selected.map((r) => [r['rule_id'], r['enabled'] === false ? 'Non' : 'Oui', r['macro_category'], r['submacro_category']].join('\t'));
      const header = ['Rule_ID', 'Active', 'Macro_Category', 'Submacro_Category'].join('\t');
      return new Blob([[header, ...lines].join('\n')], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
    }),
  },
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/categorization-rules\/import$/,
    handle: withControl((c, { body }) => {
      if (c.control_id !== CATEGORIZATION) return fail(422, 'Seul le contrôle de catégorisation importe un fichier de mapping.');
      const doc = championDoc(c);
      if (!doc) return fail(422, "Ce contrôle n'a pas de version champion.");
      const { rules, digest } = importedMapping(doc, body['mode']);
      if (body['rules_digest'] !== digest)
        return fail(409, "Le fichier ne donne plus les règles de l'aperçu : relancez l'aperçu avant d'importer.");
      if (body['make_champion'] && !['manager', 'admin'].includes(String(MOCK_USER.role)))
        return fail(403, 'Seul un manager ou un administrateur peut promouvoir les règles importées.');
      const next = withCatRules(doc, rules);
      ((next['data_transformation'] as Json)['params'] as Json)['rules_source'] = 'inline';
      return saveVersion(c, next, !!body['make_champion']);
    }),
  },
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/toggle-categorization-rules$/,
    handle: withControl((c, { body }) => {
      if (body['make_champion'] && !canPromoteRules()) return fail(403, PROMOTION_RESERVED);
      const doc = rulesDoc(c, body['base_version']);
      if (!doc) return fail(409, 'The control has no champion version');
      const enabled = new Set((body['enabled_rule_ids'] as number[]) ?? []);
      const rules = catRulesOf(doc).map((r) => ({ ...r, enabled: enabled.has(Number(r['rule_id'])) }));
      return saveVersion(c, withCatRules(doc, rules), !!body['make_champion']);
    }),
  },
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/upsert-categorization-rule$/,
    handle: withControl((c, { body }) => {
      const doc = championDoc(c);
      if (!doc) return fail(409, 'The control has no champion version');
      const r = body['rule'] as Json | undefined;
      if (!r || !Number.isInteger(r['rule_id']) || !r['macro_category'] || !Array.isArray(r['conditions']) || !r['conditions'].length)
        return fail(422, 'rule_id, macro_category and at least one condition are required');
      const rules = catRulesOf(doc).filter((x) => x['rule_id'] !== r['rule_id']);
      rules.push(r);
      rules.sort((a, b) => Number(a['rule_id']) - Number(b['rule_id']));
      return saveVersion(c, withCatRules(doc, rules), !!body['make_champion']);
    }),
  },
  {
    method: 'DELETE',
    path: /^\/controls\/([^/]+)\/categorization-rules\/(\d+)$/,
    handle: withControl((c, { params: [, ruleId], query }) => {
      if (query.get('make_champion') === 'true' && !canPromoteRules()) return fail(403, PROMOTION_RESERVED);
      const doc = rulesDoc(c, query.get('base_version'));
      if (!doc) return fail(409, 'The control has no champion version');
      const rules = catRulesOf(doc);
      if (!rules.some((r) => r['rule_id'] === Number(ruleId))) return fail(404, `Rule ${ruleId} not found`);
      return saveVersion(c, withCatRules(doc, rules.filter((r) => r['rule_id'] !== Number(ruleId))), query.get('make_champion') === 'true');
    }),
  },
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/validate-categorization-rules$/,
    handle: withControl((c, { query }) => {
      const rules = catRulesOf(rulesDoc(c, query.get('version')) ?? {}).filter((r) => r['enabled'] !== false);
      const rule_columns = conditionColumns(rules);
      const sample = 500;
      const matched = Math.min(sample, rules.length * 61);
      return {
        rule_columns,
        od_columns: OD_COLUMNS,
        columns_ok: rule_columns.filter((x) => OD_COLUMNS.includes(x)),
        columns_missing: rule_columns.filter((x) => !OD_COLUMNS.includes(x)),
        columns_unused: OD_COLUMNS.filter((x) => !rule_columns.includes(x)),
        dry_run: {
          sample_size: sample,
          matched,
          missing_count: sample - matched,
          conflicts: rules.some((r) => r['rule_id'] === 3) && rules.some((r) => r['rule_id'] === 4) ? 3 : 0,
          coverage_pct: Math.round((matched / sample) * 1000) / 10,
          by_macro: rules.reduce<Record<string, number>>((acc, r) => ({ ...acc, [String(r['macro_category'])]: (acc[String(r['macro_category'])] ?? 0) + 61 }), {}),
        },
        sample_rows: [],
      };
    }),
  },

  // ---- Occurrences ----
  {
    method: 'GET',
    path: /^\/controls\/([^/]+)\/occurrences$/,
    handle: withControl((c, { query }) => occurrences(c, Math.min(Number(query.get('limit') ?? 24) || 24, 60))),
  },

  // ---- Dispositions ----
  {
    method: 'GET',
    path: /^\/controls\/([^/]+)\/dispositions$/,
    handle: withControl((c, { query }) =>
      DISPOSITIONS.filter((d) => d.control_id === c.control_id && (query.get('include_revoked') === 'true' || !d.revoked_at)),
    ),
  },
  {
    method: 'DELETE',
    path: /^\/dispositions\/([^/]+)$/,
    handle: ({ params: [id] }) => {
      const d = DISPOSITIONS.find((x) => x.disposition_id === id);
      if (!d) return fail(404, `Disposition '${id}' not found`);
      if (d.revoked_at) return fail(409, 'Disposition already revoked');
      d.revoked_at = nowIso();
      return reply(204, null);
    },
  },

  // ---- Evidence ----
  {
    method: 'GET',
    path: /^\/controls\/([^/]+)\/evidence$/,
    handle: withControl((c) => {
      const files = evidenceOf(c.control_id).map(publicEvidence);
      return { files, total_size: files.reduce((n, f) => n + f.size, 0) };
    }),
  },
  {
    method: 'POST',
    path: /^\/controls\/([^/]+)\/evidence$/,
    handle: withControl((c, { body }) => {
      const file = body instanceof FormData ? body.get('file') : null;
      if (!(file instanceof File)) return fail(422, 'file is required');
      const ext = file.name.split('.').pop()?.toLowerCase() ?? '';
      if (!EVIDENCE_TYPES.has(ext)) return fail(422, `Unsupported format '.${ext}' (accepted: .xlsx, .xlsm, .csv, .pdf)`);
      if (file.size > MAX_EVIDENCE_BYTES) return fail(413, 'File exceeds 25 MB');
      const entry: StoredEvidence = { name: file.name, size: file.size, modified_at: nowIso(), content_type: ext, blob: file };
      EVIDENCE.set(c.control_id, [entry, ...evidenceOf(c.control_id).filter((f) => f.name !== file.name)]);
      return reply(201, publicEvidence(entry));
    }),
  },
  {
    method: 'GET',
    path: /^\/controls\/([^/]+)\/evidence\/([^/]+)\/text$/,
    handle: withControl((c, { params: [, name] }) =>
      evidenceOf(c.control_id).some((f) => f.name === name)
        ? { name, text: `Contenu de ${name} : la section 2F1 est reprise par un nouveau responsable à compter du 01/12.`, truncated: false }
        : fail(404, `File '${name}' not found`),
    ),
  },
  {
    method: 'GET',
    path: /^\/controls\/([^/]+)\/evidence\/([^/]+)$/,
    handle: withControl((c, { params: [, name] }) => evidenceOf(c.control_id).find((f) => f.name === name)?.blob ?? fail(404, `File '${name}' not found`)),
  },
  {
    method: 'DELETE',
    path: /^\/controls\/([^/]+)\/evidence\/([^/]+)$/,
    handle: withControl((c, { params: [, name] }) => {
      const files = evidenceOf(c.control_id);
      if (!files.some((f) => f.name === name)) return fail(404, `File '${name}' not found`);
      EVIDENCE.set(c.control_id, files.filter((f) => f.name !== name));
      return reply(204, null);
    }),
  },
];
