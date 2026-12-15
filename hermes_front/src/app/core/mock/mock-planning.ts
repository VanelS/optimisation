import {
  SSColumnKind,
  SSDataPage,
  SSKpi,
  SSResultsMeta,
  SSRow,
  SSRowDiagnostic,
  SSRuleDiag,
  SSViewMeta,
} from '../../features/controls/section-setting-results/section-setting.models';
import { ControlVersionResponse, HistoryEvent, HistoryResponse, PlanningStep } from '../models';
import { MOCK_CONTROLS, MOCK_EXECUTIONS, MOCK_PEOPLE, MOCK_TODAY } from './fixtures';
import { MockReply, MockRoute, fail } from './mock-types';

/** Mock routes owned by the planning area (planning, history, section-setting results/reporting). Shared data: ./fixtures.ts (read-only import). */

// ---------------------------------------------------------------- deterministic randomness
function hash(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619);
  return h >>> 0;
}
function rng(seed: number): () => number {
  let a = seed;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
function shuffle<T>(list: T[], rand: () => number): T[] {
  for (let i = list.length - 1; i > 0; i--) {
    const j = Math.floor(rand() * (i + 1));
    [list[i], list[j]] = [list[j], list[i]];
  }
  return list;
}
const expand = <T>(counts: [T, number][]): T[] => counts.flatMap(([v, n]) => Array<T>(n).fill(v));

const PEOPLE_NAMES = ['Camille Durand', 'Léa Bernard', 'Marc Petit', 'Nadia Benali'];
const personName = (email: string | null | undefined) =>
  PEOPLE_NAMES[Math.max(0, MOCK_PEOPLE.indexOf(email ?? ''))] ?? PEOPLE_NAMES[0];

// ---------------------------------------------------------------- planning
function savePlanning(id: string, body: { risk_level?: unknown; planning?: { steps?: PlanningStep[] } | null; make_champion?: boolean }) {
  const control = MOCK_CONTROLS.find((c) => c.control_id === id);
  if (!control) return fail(404, `contrôle inconnu : '${id}'`);
  for (const s of body?.planning?.steps ?? []) {
    if (!s.name?.trim()) return fail(422, 'Le nom de l’étape est obligatoire');
    if (s.start_date && s.end_date && s.start_date > s.end_date)
      return fail(422, `La date de début (${s.start_date}) doit être antérieure ou égale à la date de fin (${s.end_date})`);
  }
  if ('risk_level' in body) control.risk_level = (body.risk_level ?? null) as typeof control.risk_level;
  if ('planning' in body) control.planning = (body.planning ?? null) as typeof control.planning;
  const next = Math.max(0, ...control.versions.map((v) => Number(v.slice(1)) || 0)) + 1;
  const version = `v${String(next).padStart(3, '0')}`;
  const champion = body.make_champion !== false;
  control.versions = [...control.versions, version];
  if (champion) control.champion = version;
  historyOf(id).unshift(
    event(id, 0, 'planning_updated', 'Version de contrôle créée', 'user', 'succeeded', new Date(), { version }),
  );
  const res: ControlVersionResponse = { control_id: id, version, is_champion: champion };
  return res;
}

// ---------------------------------------------------------------- history
const HISTORY = new Map<string, HistoryEvent[]>();
const HISTORY_PAGE = 50;
const USER_ACTIONS: [string, string][] = [
  ['version_created', 'Version de contrôle créée'],
  ['champion_changed', 'Version champion modifiée'],
  ['rules_updated', 'Règles du contrôle mises à jour'],
  ['source_validated', 'Fichier source validé'],
  ['dry_run', 'Contrôle de compatibilité exécuté'],
  ['evidence_uploaded', 'Pièce justificative ajoutée'],
  ['disposition_created', 'Jugement enregistré'],
  ['export_excel', 'Export Excel fourni'],
  ['artifact_downloaded', 'Artefact fourni'],
  ['input_imported', 'Fichier importé'],
];

function event(
  controlId: string,
  n: number,
  action: string,
  description: string,
  origin: 'user' | 'system',
  result: string,
  at: Date,
  opts: { run?: string | null; version?: string | null; author?: string; metadata?: HistoryEvent['metadata'] } = {},
): HistoryEvent {
  const id = `evt-${hash(`${controlId}:${action}:${at.getTime()}:${n}`).toString(16)}`;
  return {
    event_id: id,
    correlation_id: `cor-${id.slice(4)}`,
    control_id: controlId,
    run_id: opts.run ?? null,
    parent_run_id: null,
    control_version: opts.version ?? null,
    action_type: action,
    occurred_at: at.toISOString(),
    author: origin === 'system' ? 'Système Hermes' : (opts.author ?? PEOPLE_NAMES[n % PEOPLE_NAMES.length]),
    origin,
    result,
    description,
    metadata: opts.metadata ?? {},
    provenance: origin === 'system' ? 'scheduler' : 'api',
  };
}

function historyOf(controlId: string): HistoryEvent[] {
  let list = HISTORY.get(controlId);
  if (list) return list;
  const control = MOCK_CONTROLS.find((c) => c.control_id === controlId);
  const version = control?.champion ?? null;
  const rand = rng(hash(controlId));
  list = MOCK_EXECUTIONS.filter((e) => e.control_id === controlId).flatMap((e, i) => {
    const at = new Date(e.started_at ?? MOCK_TODAY);
    const result = e.status === 'running' ? 'submitted' : e.status;
    const launch = event(controlId, i, 'execution', 'Exécution du contrôle lancée', 'user', result, at, {
      run: e.run_id,
      version: e.control_version,
      author: personName(e.launched_by),
    });
    return e.status === 'succeeded'
      ? [launch, event(controlId, i, 'export_excel', 'Rapport Excel généré', 'system', 'succeeded', new Date(at.getTime() + 60_000), { run: e.run_id, version: e.control_version })]
      : [launch];
  });
  for (let i = 0; i < 48; i++) {
    const [action, description] = USER_ACTIONS[Math.floor(rand() * USER_ACTIONS.length)];
    const at = new Date(MOCK_TODAY.getTime() - (i + 1) * 31 * 3600_000 - Math.floor(rand() * 3600_000));
    list.push(event(controlId, i, action, description, 'user', rand() < 0.08 ? 'failed' : 'succeeded', at, { version }));
  }
  if (controlId === 'section_setting') {
    // Same metadata as the back end: before/after rows of a settings change, and a decision with its reason.
    const hoursAgo = (h: number) => new Date(MOCK_TODAY.getTime() - h * 3600_000);
    const before = { Section: '2F1', Service: 'CMF', Comment: 'CMF - 2F1', Mode: 'Force', Active: 'True' };
    list.push(
      event(controlId, 1, 'reference_tables_updated', 'Paramétrage modifié : 1 ligne(s)', 'user', 'succeeded', hoursAgo(5), {
        version,
        metadata: {
          base_version: 'v002',
          n_changes: 1,
          reason: 'Courriel du métier du 08/12 : la section 2F1 passe en CMFR',
          changes: [
            {
              sheet: 'DefaultService_BU_Section',
              change: 'changed',
              key: 'Section = 2F1',
              before,
              after: { ...before, Service: 'CMFR', Comment: 'CMFR - 2F1' },
              columns: ['Service', 'Comment'],
            },
          ],
        },
      }),
      event(controlId, 2, 'disposition_created', 'Disposition créée', 'user', 'succeeded', hoursAgo(9), {
        version,
        run: '01M7PZE8RK2A',
        metadata: {
          identity_key: 'PA10058',
          rule_name: 'service',
          judgment: 'accepted',
          reason_category: 'authorised_exception',
          reason: 'Exception validée par le responsable : section en cours de transfert',
        },
      }),
    );
  }
  list.sort((a, b) => b.occurred_at.localeCompare(a.occurred_at));
  HISTORY.set(controlId, list);
  return list;
}

function historyPage(
  controlId: string,
  cursor: string | null,
  section: string | null,
  actions: string | null,
): HistoryResponse | MockReply {
  if (!MOCK_CONTROLS.some((c) => c.control_id === controlId)) return fail(404, `contrôle inconnu : '${controlId}'`);
  const offset = cursor ? Number(/^o(\d+)$/.exec(cursor)?.[1] ?? NaN) : 0;
  if (!Number.isInteger(offset)) return fail(422, 'curseur invalide');
  const needle = section?.trim() ? JSON.stringify(section.trim()).toUpperCase() : null;
  const kinds = actions?.split(',').filter(Boolean) ?? [];
  const all = historyOf(controlId).filter(
    (e) =>
      (!needle || JSON.stringify(e.metadata).toUpperCase().includes(needle)) && (!kinds.length || kinds.includes(e.action_type)),
  );
  const end = offset + HISTORY_PAGE;
  return {
    events: all.slice(offset, end),
    next_cursor: end < all.length ? `o${end}` : null,
    coverage_start: null,
    coverage_warning: 'PARTIAL_COVERAGE',
  };
}

// ---------------------------------------------------------------- section setting
const SERVICES: [string, number][] = [
  ['HP', 1384],
  ['CMFR', 963],
  ['CMF', 764],
  ['PnL-BS-NY CMFR', 430],
  ['PnL-BS-EMEA', 338],
  ['PnL-BS-PA CMF', 338],
  ['PnL-BS-NY CMF', 314],
  ['PnL-BS-PA CMFR', 226],
  ['PnL-BS-PA', 205],
  ['PnL-BS-NY', 67],
  ['PnL-BS-EMEA NR', 28],
  ['PnL-BS-EMEA R', 17],
  ['PnL BS-EMEA', 5],
];
const AREAS: [string, number, string, string][] = [
  ['Paris', 3128, 'PA', 'HERMES BANK SA'],
  ['NewYork', 1118, 'NY', 'HERMES NY BRANCH'],
  ['Asie', 833, 'AS', 'HERMES ASIA LTD'],
];
const REFERENCE_RUN = '01M7PZE8RK2A';
const DESKS = ['Equity Derivatives', 'Fixed Income', 'Structured Credit', 'FX Options', 'Rates Trading', 'Commodities', 'Treasury', 'Securities Lending'];
const MANAGERS = ['H. Tanaka', 'L. Moreau', 'S. Kowalski', 'A. Fontaine', 'R. Okafor', 'J. Lindqvist', 'M. Haddad', 'E. Rossi'];
const RULES: [string, string][] = [
  ['service', 'Cohérence service'],
  ['unit_mgr', 'Unit Manager FDI'],
  ['section_mgr', 'Section Manager FDI'],
  ['mgr_hierarchy', 'Cohérence hiérarchique'],
  ['financing', 'Financing tick'],
  ['unit_mgr_authorized', 'Unit Manager liste autorisée'],
  ['books_coherency', 'Cohérence section/sous-section'],
];
const KO_ODDS: Record<string, number> = { service: 0.45, unit_mgr: 0.35, section_mgr: 0.3 };

interface Sec {
  code: string;
  label: string;
  type: string;
  service: string;
  serviceExpected: string;
  unitMgr: string;
  unitMgrExpected: string;
  secMgr: string;
  secMgrExpected: string;
  entity: string;
  area: string;
  financing: string;
  status: 'OK' | 'KO' | 'PENDING';
  rules: SSRuleDiag[];
}
interface Dataset {
  date: string;
  secs: Sec[];
  rows: Map<string, SSRow[]>;
}

const DATASETS = new Map<string, Dataset>();

/** Service counts: the reference run matches the screenshots; other runs vary by a few percent. */
function serviceCounts(runId: string): [string, number][] {
  if (runId === REFERENCE_RUN) return SERVICES;
  const rand = rng(hash(runId));
  return SERVICES.map(([s, n]) => [s, Math.max(1, Math.round(n * (0.93 + rand() * 0.14)))]);
}

function datasetFor(runId: string, date: string, ok: number, ko: number, pending: number): Dataset {
  const cached = DATASETS.get(runId);
  if (cached) return cached;
  const rand = rng(hash(`ss:${runId}`));
  const services = shuffle(expand(serviceCounts(runId)), rand);
  const total = services.length;
  const scale = (n: number) => Math.round((total * n) / (ok + ko + pending || 1));
  const [nOk, nPending] = ok + ko + pending ? [scale(ok), scale(pending)] : [total, 0];
  const statuses = shuffle(
    expand<Sec['status']>([['OK', nOk], ['PENDING', nPending], ['KO', total - nOk - nPending]]),
    rand,
  );
  const paris = Math.round((total * AREAS[0][1]) / 5079);
  const ny = Math.round((total * AREAS[1][1]) / 5079);
  const pick = <T>(list: readonly T[]) => list[Math.floor(rand() * list.length)];

  const secs = services.map((service, i): Sec => {
    const area = AREAS[i < paris ? 0 : i < paris + ny ? 1 : 2];
    const status = statuses[i];
    const ko = new Set<string>();
    if (status === 'KO') {
      for (const [id] of RULES) if (rand() < (KO_ODDS[id] ?? 0.08)) ko.add(id);
      if (!ko.size) ko.add(pick(['service', 'unit_mgr', 'section_mgr']));
    }
    const pendingRule = status === 'PENDING' ? pick(['mgr_hierarchy', 'unit_mgr_authorized']) : null;
    const unitMgr = pick(MANAGERS);
    const secMgr = pick(MANAGERS);
    const other = (value: string, list: readonly string[]) =>
      list.find((x) => x !== value && rand() < 0.5) ?? list.find((x) => x !== value)!;
    const s: Sec = {
      code: `${area[2]}${String(10000 + i * 3 + Math.floor(rand() * 3))}`,
      label: `${pick(DESKS)} ${area[0]} ${1 + (i % 40)}`,
      type: pick(['Trading', 'Banking', 'Hedge']),
      service,
      serviceExpected: ko.has('service') ? other(service, SERVICES.map((x) => x[0])) : service,
      unitMgr,
      unitMgrExpected: ko.has('unit_mgr') ? other(unitMgr, MANAGERS) : unitMgr,
      secMgr,
      secMgrExpected: ko.has('section_mgr') ? other(secMgr, MANAGERS) : secMgr,
      entity: area[3],
      area: area[0],
      financing: rand() < 0.3 ? 'Y' : 'N',
      status,
      rules: [],
    };
    const detail: Record<string, string> = {
      service: `Service ${s.service} ≠ service attendu ${s.serviceExpected}`,
      unit_mgr: `Unit manager ${s.unitMgr} hors périmètre FDI (attendu ${s.unitMgrExpected})`,
      section_mgr: `Section manager ${s.secMgr} ≠ ${s.secMgrExpected}`,
      mgr_hierarchy: 'Hiérarchie unit / section manager incohérente',
      financing: 'Financing tick absent pour un service financé',
      unit_mgr_authorized: 'Unit manager absent de la liste autorisée',
      books_coherency: 'Sous-sections incohérentes avec la section',
    };
    const actual: Record<string, string> = { service: s.service, unit_mgr: s.unitMgr, section_mgr: s.secMgr, mgr_hierarchy: s.unitMgr, financing: s.financing, unit_mgr_authorized: s.unitMgr, books_coherency: s.code };
    const expected: Record<string, string> = { service: s.serviceExpected, unit_mgr: s.unitMgrExpected, section_mgr: s.secMgrExpected, mgr_hierarchy: s.unitMgrExpected, unit_mgr_authorized: '(FDI Paris list)' };
    // Which settings rule decided the expected service: one section in four has its own rule.
    const level = pick(['section', 'bu5', 'bu3', 'bu2', 'entity_prefix'] as const);
    const order = { KO: 0, PENDING: 1, OK: 2 };
    s.rules = RULES.map(([id, label]) => {
      const st = ko.has(id) ? 'KO' : pendingRule === id ? 'PENDING' : 'OK';
      return {
        rule_id: id,
        label,
        status: st,
        detail: st === 'KO' ? detail[id] : st === 'PENDING' ? 'Référentiel manager indisponible — vérification en attente' : '',
        actual: actual[id] ?? '',
        expected: expected[id] ?? '',
        ...(id === 'service' && {
          applied_rule: level === 'section' ? `${s.serviceExpected} - ${s.code}` : `Default: ${s.serviceExpected}`,
          is_default: level !== 'section',
          default_level: level === 'section' ? '' : level,
        }),
      };
    }).sort((a, b) => order[a.status as keyof typeof order] - order[b.status as keyof typeof order]);
    return s;
  });
  const ds: Dataset = { date, secs, rows: new Map() };
  DATASETS.set(runId, ds);
  return ds;
}

const ruleStatus = (s: Sec, id: string) => s.rules.find((r) => r.rule_id === id)?.status ?? 'OK';
const check = (s: Sec, id: string): boolean | string => {
  const st = ruleStatus(s, id);
  return st === 'PENDING' ? 'PENDING' : st === 'OK';
};
const koIn = (s: Sec, ...ids: string[]) => s.rules.filter((r) => ids.includes(r.rule_id) && r.status !== 'OK');

function countBy(secs: Sec[], key: (s: Sec) => string): [string, number][] {
  const m = new Map<string, number>();
  for (const s of secs) m.set(key(s), (m.get(key(s)) ?? 0) + 1);
  return [...m.entries()].sort((a, b) => b[1] - a[1]);
}

interface ViewDef {
  key: string;
  label: string;
  group: 'families' | 'overview' | 'anomalies' | 'controls' | 'reporting';
  kinds?: Record<string, SSColumnKind>;
  /** Former names specific to this view, over OLD_NAMES. */
  old?: Record<string, string>;
  pinned: string;
  sort: (date: string) => string;
  dir: 'asc' | 'desc';
  cols: (date: string) => string[];
  build: (ds: Dataset) => unknown[][];
}
const GROUP_LABELS = { families: 'Familles de contrôle', overview: "Vue d'ensemble", anomalies: 'Anomalies', controls: 'Contrôles', reporting: 'Reporting' };
const bySection = () => 'Section';
/** Displayed name → former technical column, as `_with_sources` in section_setting_excel.py. */
const OLD_NAMES: Record<string, string> = {
  Section: 'section_code',
  'Section label': 'section_label',
  'Section type': 'section_type',
  'Accounting entity': 'accounting_entity',
  Area: 'area',
  Localization: 'area',
  Statut: 'section_status',
  'Section status': 'section_status',
  Service: 'service_actual',
  'Service actuel': 'service_actual',
  'Expected service': 'service_expected',
  Service_attendu: 'service_expected',
  'Service attendu': 'service_expected',
  Raison: 'service_expected_comment',
  'Unit manager': 'unit_mgr_actual',
  'Unit Manager actuel': 'unit_mgr_actual',
  UnitMgr_attendu: 'unit_mgr_expected',
  'Section manager': 'section_mgr_actual',
  'Section Manager actuel': 'section_mgr_actual',
  SecMgr_attendu: 'section_mgr_expected',
  Financing: 'financing',
  Desactivated: 'desactivated',
};

/** Sub-rules of the service check: [suffix of the displayed name, suffix of the cs_* column]. */
const CS_RULES = [
  ['EntityRule', 'entity'],
  ['SectionTypeRule', 'section_type'],
  ['SectionDesactivatedRule', 'desact'],
  ['SectionDefaultRule', 'sec_def'],
  ['SectionLabelDefaultRule', 'sec_lbl_def'],
  ['BU5DefaultRule', 'bu5_def'],
  ['BU3DefaultRule', 'bu3_def'],
  ['BU2DefaultRule', 'bu2_def'],
] as const;
/** Check columns of the control views, [displayed name, technical column]: the col_mapping lists of section_setting_excel.py. */
type Named = [name: string, column: string][];
const CS_CHECKS: Named = [
  ['Check_Service_Global', 'cs_check_service_global'],
  ['Check_Comment_Global', 'cs_check_comment_global'],
  ...CS_RULES.flatMap(([name, col]): Named => [
    [`Check_Service_${name}`, `cs_check_service_${col}`],
    [`Check_Comment_${name}`, `cs_check_comment_${col}`],
  ]),
];
const CM_CHECKS: Named = [
  ['Check_UnitManager_IsFDI', 'ctrl_cm_unit_mgr_fdi_ok'],
  ['Check_SectionManagerIsFDI', 'ctrl_cm_sec_mgr_fdi_ok'],
  ['Check_UnitManagerCoherency_AccordingSectionManager', 'ctrl_cm_hierarchy_ok'],
  ['Check_Operationnal_responsibility', 'ctrl_cm_op_resp_ok'],
  ['Check_UnitManager', 'ctrl_cm_non_fdi_unit_ok'],
  ['Check_SectionManager', 'ctrl_cm_non_fdi_sec_ok'],
  ['Check_Global', 'ctrl_cm_global_ok'],
];
const FIN_CHECKS: Named = [
  ['Check_Financing_Synthesis', 'ctrl_fin_synthesis_ok'],
  ['Check_Service_Financing', 'ctrl_fin_service_ok'],
  ['Check_FinancingTick_BU3', 'ctrl_fin_bu3_ok'],
  ['Check_Global', 'ctrl_financing_ok'],
];
const names = (list: Named) => list.map(([name]) => name);
const columns = (list: Named) => list.map(([, column]) => column);
// Values in the order of the lists above. A KO service fails on one sub-rule, picked from the section code.
const csChecks = (s: Sec) => {
  const service = check(s, 'service');
  const failing = hash(s.code) % CS_RULES.length;
  return [service, true, ...CS_RULES.flatMap((_, i) => [service !== false || i !== failing, true])];
};
const cmChecks = (s: Sec) => {
  const v = [check(s, 'unit_mgr'), check(s, 'section_mgr'), check(s, 'mgr_hierarchy'), true, check(s, 'unit_mgr_authorized'), true];
  return [...v, v.includes(false) ? false : v.includes('PENDING') ? 'PENDING' : true];
};
const finChecks = (s: Sec) => [check(s, 'financing'), true, true, check(s, 'financing')];

/** Same shape as CONTROL_FAMILIES / _build_family_view in section_setting_excel.py. */
const RULE_EN: Record<string, string> = {
  service: 'Service coherency',
  unit_mgr: 'Unit Manager FDI',
  section_mgr: 'Section Manager FDI',
  mgr_hierarchy: 'Manager hierarchy coherency',
  financing: 'Financing tick',
  unit_mgr_authorized: 'Unit Manager authorized list',
  books_coherency: 'Section/sub-section coherency',
};
const FAMILIES: [key: string, label: string, rules: string[]][] = [
  ['books', 'Book Control', ['books_coherency']],
  ['service', 'Service Control', ['service']],
  ['manager', 'Manager Control', ['unit_mgr', 'section_mgr', 'mgr_hierarchy', 'unit_mgr_authorized']],
  ['financing', 'Financing Control', ['financing']],
];
const familyStatus = (s: Sec, rules: string[]) => {
  const st = rules.map((id) => ruleStatus(s, id));
  return st.includes('KO') ? 'KO' : st.includes('PENDING') ? 'PENDING' : 'OK';
};
const FAMILY_VIEWS: ViewDef[] = FAMILIES.map(([key, label, rules]) => ({
  key: `family_${key}`,
  label,
  group: 'families',
  pinned: 'Section',
  sort: () => 'Global result',
  dir: 'asc',
  cols: () => ['Global result', 'Section', 'Section label', 'Accounting entity', 'Section status', ...rules.map((id) => RULE_EN[id]), 'KO reason', 'Service', 'Expected service'],
  kinds: {
    'Global result': 'result',
    Section: 'id',
    'Section label': 'id',
    'Accounting entity': 'id',
    'Section status': 'check',
    ...Object.fromEntries(rules.map((id) => [RULE_EN[id], 'check'])),
    'KO reason': 'computed',
    Service: 'source',
    'Expected service': 'computed',
  },
  old: {
    ...Object.fromEntries(rules.map((id) => [RULE_EN[id], `ctrl_${id}_status`])),
    ...(rules.length === 1 && { 'KO reason': `ctrl_${rules[0]}_detail` }),
  },
  build: (ds) =>
    ds.secs.map((s) => [
      familyStatus(s, rules),
      s.code,
      s.label,
      s.entity,
      familyStatus(
        s,
        s.rules.map((r) => r.rule_id),
      ),
      ...rules.map((id) => ruleStatus(s, id)),
      koIn(s, ...rules).map((r) => r.detail).join('; '),
      s.service,
      s.serviceExpected,
    ]),
}));

const VIEWS: ViewDef[] = [
  ...FAMILY_VIEWS,
  {
    key: 'analysis_base',
    label: 'Analysis Base',
    group: 'overview',
    pinned: 'Section',
    sort: bySection,
    dir: 'asc',
    cols: () => ['Section', 'Statut', 'Section label', 'Section type', 'Service', 'Service_attendu', 'Unit manager', 'UnitMgr_attendu', 'Section manager', 'SecMgr_attendu', 'Accounting entity', 'Area', 'Financing', 'Desactivated'],
    build: (ds) => ds.secs.map((s) => [s.code, s.status, s.label, s.type, s.service, s.serviceExpected, s.unitMgr, s.unitMgrExpected, s.secMgr, s.secMgrExpected, s.entity, s.area, s.financing, false]),
  },
  {
    // Every column of the run under its technical name, as the former "Lines" screen.
    key: 'all_columns',
    label: 'All columns',
    group: 'overview',
    pinned: 'Section',
    sort: bySection,
    dir: 'asc',
    cols: () => [
      'Section', 'section_label', 'section_type', 'accounting_entity', 'area', 'service_actual', 'service_expected',
      'unit_mgr_actual', 'unit_mgr_expected', 'section_mgr_actual', 'section_mgr_expected', 'financing', 'section_status',
      ...RULES.flatMap(([id]) => [`ctrl_${id}_status`, `ctrl_${id}_ok`, `ctrl_${id}_detail`]),
      ...columns(CS_CHECKS), ...columns(CM_CHECKS), ...columns(FIN_CHECKS).slice(0, 3),
    ],
    build: (ds) =>
      ds.secs.map((s) => [
        s.code, s.label, s.type, s.entity, s.area, s.service, s.serviceExpected,
        s.unitMgr, s.unitMgrExpected, s.secMgr, s.secMgrExpected, s.financing, s.status,
        ...RULES.flatMap(([id]) => [ruleStatus(s, id), check(s, id), s.rules.find((r) => r.rule_id === id)?.detail ?? '']),
        ...csChecks(s), ...cmChecks(s), ...finChecks(s).slice(0, 3),
      ]),
  },
  {
    key: 'anomalies_service',
    label: 'Anomalies_Service',
    group: 'anomalies',
    pinned: 'Section',
    sort: bySection,
    dir: 'asc',
    cols: () => ['Section', 'Section label', 'Service actuel', 'Service attendu', 'Raison', 'Accounting entity', 'Area', 'Section type'],
    build: (ds) =>
      ds.secs.filter((s) => ruleStatus(s, 'service') === 'KO').map((s) => [s.code, s.label, s.service, s.serviceExpected, 'Dérivation BU3 / périmètre', s.entity, s.area, s.type]),
  },
  {
    key: 'anomalies_unit_mgr',
    label: 'Anomalies_UnitMgr',
    group: 'anomalies',
    pinned: 'Section',
    sort: bySection,
    dir: 'asc',
    cols: () => ['Section', 'Section label', 'Service', 'Unit Manager actuel', 'UnitMgr_attendu', 'Accounting entity', 'Area', 'Check_FDI', 'Detail_FDI', 'Check_Liste_Autorisée', 'Detail_Liste_Autorisée'],
    old: {
      Check_FDI: 'ctrl_unit_mgr_ok',
      Detail_FDI: 'ctrl_unit_mgr_detail',
      Check_Liste_Autorisée: 'ctrl_unit_mgr_authorized_ok',
      Detail_Liste_Autorisée: 'ctrl_unit_mgr_authorized_detail',
    },
    build: (ds) =>
      ds.secs.filter((s) => ruleStatus(s, 'unit_mgr') === 'KO').map((s) => [s.code, s.label, s.service, s.unitMgr, s.unitMgrExpected, s.entity, s.area, false, koIn(s, 'unit_mgr')[0]?.detail ?? '', check(s, 'unit_mgr_authorized'), koIn(s, 'unit_mgr_authorized')[0]?.detail ?? '']),
  },
  {
    key: 'anomalies_sec_mgr',
    label: 'Anomalies_SecMgr',
    group: 'anomalies',
    pinned: 'Section',
    sort: bySection,
    dir: 'asc',
    cols: () => ['Section', 'Section label', 'Service', 'Section Manager actuel', 'SecMgr_attendu', 'Accounting entity', 'Area', 'Check_FDI', 'Anomalie'],
    old: { Check_FDI: 'ctrl_section_mgr_ok', Anomalie: 'ctrl_section_mgr_detail' },
    build: (ds) =>
      ds.secs.filter((s) => ruleStatus(s, 'section_mgr') === 'KO').map((s) => [s.code, s.label, s.service, s.secMgr, s.secMgrExpected, s.entity, s.area, false, koIn(s, 'section_mgr')[0]?.detail ?? '']),
  },
  {
    key: 'reporting_service',
    label: 'Reporting_Service',
    group: 'reporting',
    pinned: 'Service',
    sort: (d) => d,
    dir: 'desc',
    cols: (d) => ['Service', d, 'Sum of Weight %', 'Sum of FDI/Total Weight %'],
    build: (ds) => {
      const total = ds.secs.length;
      return [...countBy(ds.secs, (s) => s.service).map(([k, n]) => [k, n, n / total, 0]), ['Total', total, 1, 1]];
    },
  },
  {
    key: 'reporting_carto_ccc',
    label: 'Reporting_Carto_CCC',
    group: 'reporting',
    pinned: 'Localization',
    sort: (d) => d,
    dir: 'desc',
    cols: (d) => ['Localization', d, 'Sum of Weight %'],
    build: (ds) => {
      const total = ds.secs.length;
      return [...countBy(ds.secs, (s) => s.area).map(([k, n]) => [k, n, n / total]), ['Grand Total', total, 1]];
    },
  },
  {
    key: 'service_stats',
    label: 'Service_Stats',
    group: 'reporting',
    pinned: 'Service',
    sort: (d) => d,
    dir: 'desc',
    cols: (d) => ['Service', 'Accounting entity', 'Area', d, 'Total_Current_Section', 'Weight %'],
    build: (ds) => {
      const total = ds.secs.length;
      return countBy(ds.secs, (s) => `${s.service}|${s.entity}|${s.area}`).map(([k, n]) => [...k.split('|'), n, total, n / total]);
    },
  },
  {
    key: 'control_service',
    label: 'Control_Service',
    group: 'controls',
    pinned: 'Section',
    sort: () => 'Check_Service_Global',
    dir: 'asc',
    cols: () => ['Section', 'Section label', 'Service', 'Service_attendu', ...names(CS_CHECKS), 'Area'],
    old: Object.fromEntries(CS_CHECKS),
    build: (ds) => ds.secs.map((s) => [s.code, s.label, s.service, s.serviceExpected, ...csChecks(s), s.area]),
  },
  {
    key: 'control_manager',
    label: 'Control_Manager',
    group: 'controls',
    pinned: 'Section',
    sort: bySection,
    dir: 'asc',
    cols: () => ['Section', 'Service', 'Unit manager', 'Section manager', ...names(CM_CHECKS)],
    old: Object.fromEntries(CM_CHECKS),
    build: (ds) => ds.secs.map((s) => [s.code, s.service, s.unitMgr, s.secMgr, ...cmChecks(s)]),
  },
  {
    key: 'control_financing',
    label: 'Control_FinancingTick_Service',
    group: 'controls',
    pinned: 'Section',
    sort: bySection,
    dir: 'asc',
    cols: () => ['Section', 'Service', 'Financing', ...names(FIN_CHECKS)],
    old: Object.fromEntries(FIN_CHECKS),
    build: (ds) => ds.secs.map((s) => [s.code, s.service, s.financing, ...finChecks(s)]),
  },
  {
    key: 'control_books',
    label: 'Control_SectionBooksCoherency',
    group: 'controls',
    pinned: 'Section',
    sort: bySection,
    dir: 'asc',
    cols: () => ['Section', 'Section label', 'Section type', 'Service', 'Unit manager', 'Section manager', 'Area', 'Check_Global', 'Problem_Description'],
    old: { Check_Global: 'ctrl_books_coherency_ok', Problem_Description: 'ctrl_books_coherency_detail' },
    build: (ds) =>
      ds.secs.map((s) => [s.code, s.label, s.type, s.service, s.unitMgr, s.secMgr, s.area, check(s, 'books_coherency'), koIn(s, 'books_coherency')[0]?.detail ?? '']),
  },
];

function rowsOf(ds: Dataset, v: ViewDef): SSRow[] {
  let rows = ds.rows.get(v.key);
  if (!rows) {
    const cols = v.cols(ds.date);
    rows = v.build(ds).map((vals) => Object.fromEntries(cols.map((c, i) => [c, vals[i]])) as SSRow);
    ds.rows.set(v.key, rows);
  }
  return rows;
}

/** Same checks as _ss_validate_run: unknown → 404, not succeeded → 409, other control → 422. */
function runDataset(runId: string): Dataset | MockReply {
  const run = MOCK_EXECUTIONS.find((e) => e.run_id === runId);
  if (!run) return fail(404, `exécution inconnue : ${runId}`);
  if (run.status !== 'succeeded') return fail(409, `run ${runId} n'est pas exploitable (statut : ${run.status})`);
  if (run.control_id !== 'section_setting')
    return fail(422, `ce endpoint est réservé au contrôle section_setting (reçu : ${run.control_id})`);
  return datasetFor(runId, (run.started_at ?? '').slice(0, 10), run.n_ok ?? 0, run.n_ko ?? 0, run.n_pending ?? 0);
}

function kpiOf(ds: Dataset): SSKpi {
  const count = (key: string) => rowsOf(ds, VIEWS.find((v) => v.key === key)!).length;
  const total = ds.secs.length;
  const anomSvc = count('anomalies_service');
  return {
    total_sections: total,
    total_anomalies_service: anomSvc,
    total_anomalies_unit_mgr: count('anomalies_unit_mgr'),
    total_anomalies_sec_mgr: count('anomalies_sec_mgr'),
    conformity_pct: total ? Math.round((ds.secs.filter((s) => s.status === 'OK').length / total) * 1000) / 10 : 100,
    n_ok: ds.secs.filter((s) => s.status === 'OK').length,
    n_ko: ds.secs.filter((s) => s.status === 'KO').length,
    n_pending: ds.secs.filter((s) => s.status === 'PENDING').length,
  };
}

function ssMeta(runId: string): SSResultsMeta | MockReply {
  const ds = runDataset(runId);
  if (ds instanceof MockReply) return ds;
  const kpi = kpiOf(ds);
  const views: SSViewMeta[] = VIEWS.map((v) => {
    const rows = rowsOf(ds, v);
    const sections = v.pinned === 'Section' ? new Set(rows.map((r) => r['Section'])).size : null;
    return {
      key: v.key,
      label: v.label,
      group: v.group,
      group_label: GROUP_LABELS[v.group],
      columns: v.cols(ds.date).map((name) => ({
        name,
        sortable: true,
        filterable: true,
        kind: v.kinds?.[name] ?? null,
        source: v.old?.[name] ?? OLD_NAMES[name] ?? null,
      })),
      pinned_column: v.pinned,
      default_sort_column: v.sort(ds.date),
      default_sort_direction: v.dir,
      row_count: rows.length,
      unique_sections: sections,
      kpi,
    };
  });
  return {
    groups: (['families', 'overview', 'anomalies', 'controls', 'reporting'] as const).map((g) => {
      const vs = views.filter((v) => v.group === g);
      return {
        key: g,
        label: GROUP_LABELS[g],
        views: vs,
        total_rows: vs.reduce((n, v) => n + v.row_count, 0),
        unique_sections: g === 'reporting' ? null : kpi.total_sections,
        kpi,
      };
    }),
    kpi,
    default_view: 'family_books',
    families: FAMILIES.map(([key, label, rules]) => {
      const st = ds.secs.map((s) => familyStatus(s, rules));
      const n = (status: string) => st.filter((x) => x === status).length;
      return {
        key,
        label,
        view_key: `family_${key}`,
        total: st.length,
        n_ok: n('OK'),
        n_ko: n('KO'),
        n_pending: n('PENDING'),
        reasons: rules
          .map((id) => ({ label: RULE_EN[id], count: ds.secs.filter((s) => ruleStatus(s, id) === 'KO').length }))
          .filter((r) => r.count)
          .sort((a, b) => b.count - a.count),
        rule_counts: rules.map((id) => ({
          rule_id: id,
          label: RULE_EN[id],
          n_ko: ds.secs.filter((s) => ruleStatus(s, id) === 'KO').length,
        })),
      };
    }),
  };
}

function ssData(runId: string, viewKey: string, q: { get(name: string): string | null }): SSDataPage | MockReply {
  const ds = runDataset(runId);
  if (ds instanceof MockReply) return ds;
  const v = VIEWS.find((x) => x.key === viewKey);
  if (!v) return fail(422, `vue '${viewKey}' inconnue ; vues disponibles : ${VIEWS.map((x) => x.key).join(', ')}`);
  const limit = Number(q.get('limit') ?? 50);
  const offset = Number(q.get('offset') ?? 0);
  if (!Number.isInteger(limit) || limit < 1 || limit > 200 || !Number.isInteger(offset) || offset < 0)
    return fail(422, 'limit/offset invalides');
  const cols = v.cols(ds.date);
  let rows = rowsOf(ds, v);
  const exact = q.get('exact') === 'true';
  const matches = (cell: unknown, needle: string) => {
    const text = String(cell).trim().toLowerCase();
    return exact ? text === needle : text.includes(needle);
  };

  const rawFilters = q.get('filters');
  if (rawFilters?.trim()) {
    let filters: unknown;
    try {
      filters = JSON.parse(rawFilters);
    } catch {
      return fail(422, "paramètre 'filters' : JSON invalide");
    }
    if (!filters || typeof filters !== 'object' || Array.isArray(filters)) return fail(422, "paramètre 'filters' : objet attendu");
    for (const [col, value] of Object.entries(filters)) {
      if (!cols.includes(col) || typeof value !== 'string' || !value.trim()) continue;
      const needle = value.trim().toLowerCase();
      rows = rows.filter((r) => matches(r[col], needle));
    }
  }
  const koRules = (q.get('ko_rules') ?? '').split(',').map((id) => RULE_EN[id]).filter((col) => cols.includes(col));
  if (koRules.length) rows = rows.filter((r) => koRules.some((col) => r[col] === 'KO'));
  const keys = q.get('keys')?.split(',').filter(Boolean);
  if (keys && v.pinned) rows = rows.filter((r) => keys.includes(String(r[v.pinned!])));
  const search = q.get('search')?.trim().toLowerCase();
  if (search) rows = rows.filter((r) => cols.some((c) => matches(r[c], search)));

  const sort = q.get('sort') || v.sort(ds.date);
  const desc = (q.get('direction') || v.dir) === 'desc';
  if (!cols.includes(sort)) return fail(422, `colonne de tri '${sort}' non autorisée`);
  rows = [...rows].sort((a, b) => {
    const x = a[sort];
    const y = b[sort];
    const c = typeof x === 'number' && typeof y === 'number' ? x - y : String(x ?? '').localeCompare(String(y ?? ''));
    return desc ? -c : c;
  });

  const page = rows.slice(offset, offset + limit);
  const diagnostics: Record<string, SSRowDiagnostic> = {};
  if (v.pinned === 'Section') {
    const byCode = new Map(ds.secs.map((s) => [s.code, s]));
    for (const r of page) {
      const s = byCode.get(String(r['Section']));
      if (!s) continue;
      diagnostics[s.code] = {
        section_code: s.code,
        section_status: s.status,
        rules: s.rules,
        n_ko: s.rules.filter((x) => x.status === 'KO').length,
        n_pending: s.rules.filter((x) => x.status === 'PENDING').length,
        n_ok: s.rules.filter((x) => x.status === 'OK').length,
      };
    }
  }
  return { view_key: v.key, columns: cols, pinned_column: v.pinned, total: rows.length, limit, offset, rows: page, diagnostics };
}

/** Same rows as the page, unpaginated, as the back end's semicolon CSV. */
function ssExport(runId: string, viewKey: string, q: { get(name: string): string | null }): Blob | MockReply {
  const all = { get: (name: string) => (name === 'limit' ? '200' : name === 'offset' ? '0' : q.get(name)) };
  const first = ssData(runId, viewKey, all);
  if (first instanceof MockReply) return first;
  const rows = [...first.rows];
  for (let offset = 200; offset < first.total; offset += 200) {
    const next = ssData(runId, viewKey, { get: (name) => (name === 'offset' ? String(offset) : all.get(name)) });
    if (!(next instanceof MockReply)) rows.push(...next.rows);
  }
  const lines = [first.columns, ...rows.map((r) => first.columns.map((c) => String(r[c] ?? '')))];
  return new Blob(['\uFEFF' + lines.map((l) => l.join(';')).join('\n')], { type: 'text/csv' });
}

function ssReporting(runId: string) {
  const ds = runDataset(runId);
  if (ds instanceof MockReply) return ds;
  const view = (key: string) => rowsOf(ds, VIEWS.find((v) => v.key === key)!);
  return {
    run_id: runId,
    run_date: ds.date,
    reporting_service: view('reporting_service'),
    reporting_carto_ccc: view('reporting_carto_ccc'),
  };
}

export const planningMocks: MockRoute[] = [
  { method: 'PUT', path: /^\/controls\/([^/]+)\/planning$/, handle: ({ params: [id], body }) => savePlanning(id, body ?? {}) },
  {
    method: 'GET',
    path: /^\/controls\/([^/]+)\/history$/,
    handle: ({ params: [id], query }) => historyPage(id, query.get('cursor'), query.get('section'), query.get('actions')),
  },
  {
    method: 'GET',
    path: /^\/executions\/([^/]+)\/section-setting-results$/,
    handle: ({ params: [runId] }) => ssMeta(runId),
  },
  {
    method: 'GET',
    path: /^\/executions\/([^/]+)\/section-setting-results\/([^/]+)$/,
    handle: ({ params: [runId, viewKey], query }) => ssData(runId, viewKey, query),
  },
  {
    method: 'GET',
    path: /^\/executions\/([^/]+)\/section-setting-results\/([^/]+)\/export$/,
    handle: ({ params: [runId, viewKey], query }) => ssExport(runId, viewKey, query),
  },
  {
    method: 'GET',
    path: /^\/executions\/([^/]+)\/section-setting-reporting$/,
    handle: ({ params: [runId] }) => ssReporting(runId),
  },
];
