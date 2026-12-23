/**
 * Shared mock data (fictional people). Arrays are mutable on purpose: mock handlers
 * may push/splice to simulate writes for the lifetime of the page.
 */
import { ControlSummary, ExecutionSummary, MeResponse } from '../models';

export const MOCK_TODAY = new Date('2026-12-09T15:10:00');

export const MOCK_USER: MeResponse = {
  sub: 'u-0001',
  email: 'camille.durand@hermes.local',
  name: 'Camille Durand',
  given_name: 'Camille',
  family_name: 'Durand',
  role: 'admin',
  profiles: ['ccc', 'datr'],
  can_switch_view: true,
  'MyCompany-PrflFedrIden': ['NXIH1-ASHTAG_FINSAIGHT_HERMES_ADMIN'],
};

export const MOCK_PEOPLE = [
  'camille.durand@hermes.local',
  'lea.bernard@hermes.local',
  'marc.petit@hermes.local',
  'nadia.benali@hermes.local',
];

/** Business description of the OD generation, written from od_data_generation.py (`build`, `_business_mask`, `_controls`). */
export const MOCK_OD_DESCRIPTION =
  'Génère chaque mois la Synthèse OD à partir de l’extraction des écritures manuelles OD, en reprenant le projet EasyMorph de génération des données OD.\n\nEnrichissement : chaque écriture reçoit la classification PCI et la typologie de son compte (exceptions PCI comprises), le statut traité / non traité de sa section et sa BU3 / BU5 (périmètres, sections exclues, exceptions de section), son type d’écriture, le département de son auteur (annuaires), la description de son application de gestion et, s’ils existent, les détails de correction eMatch. Une valeur introuvable est marquée « Missing ».\n\nPérimètre de la synthèse : écritures non automatiques, sur des sections traitées, hors comptes exclus du PCI et hors codes normatifs INT et LOC, sur des comptes de résultat (PnL) ou de typologie STANDARD, toutes entités confondues (le filtre par liste d’entités est désactivé par défaut). La Synthèse OD alimente ensuite la catégorisation des écritures manuelles.\n\nArrêts : la génération s’arrête si une source obligatoire manque, si une clé d’écriture apparaît en double après le filtre métier ou si la synthèse est vide.\n\nContrôles produits : section non traitée, PCI non conforme, type d’écriture manquant, département manquant, BU3 / BU5 manquante, description d’application manquante, opérateur identique au validateur (principe des quatre yeux).';

/** A judge rule as the control document stores it (process_control.rules). */
export interface MockJudgeRule {
  name: string;
  status: 'ko' | 'pending' | 'ok';
  enabled: boolean;
  all_of?: { column: string; op: string; value?: unknown; other_column?: string }[];
  any_of?: { column: string; op: string; value?: unknown; other_column?: string }[];
  /** What the rule does, in words, per UI language (Rule.description of the back). */
  description: { fr: string; en: string };
}

/**
 * The six rules of the real definition (od_data_generation v002), on the columns the OD generation writes:
 * "Missing" marks a lookup that failed. All of them stop a fused run (status `ko`).
 */
export const MOCK_OD_RULES: MockJudgeRule[] = [
  {
    name: 'section_non_referencee',
    status: 'ko',
    enabled: true,
    any_of: [{ column: 'Section_T_NT', op: 'ne', value: 'T' }],
    description: {
      fr: 'Signale une écriture dont la section est introuvable dans les périmètres, ou n’y a pas de service (« Missing »).',
      en: 'Flags an entry whose section cannot be found in the perimeters, or has no service there ("Missing").',
    },
  },
  {
    name: 'pci_manquant',
    status: 'ko',
    enabled: true,
    any_of: [
      { column: 'PCI_Classification', op: 'eq', value: 'Missing' },
      { column: 'Is_PCI_Excluded', op: 'eq', value: 'Missing' },
      { column: 'Account_Typology', op: 'ne', value: 'STANDARD' },
    ],
    description: {
      fr: 'Signale une écriture dont le compte n’a pas de classification PCI, pas de statut d’exclusion PCI, ou une typologie autre que STANDARD.',
      en: 'Flags an entry whose account has no PCI classification, no PCI exclusion status, or a typology other than STANDARD.',
    },
  },
  {
    name: 'type_entree_manquant',
    status: 'ko',
    enabled: true,
    any_of: [{ column: 'Entry_Type', op: 'eq', value: 'Missing' }],
    description: {
      fr: 'Signale une écriture dont le type (manuelle, automatique…) ne peut pas être déduit de son application comptable.',
      en: 'Flags an entry whose type (manual, automatic…) cannot be derived from its accounting application.',
    },
  },
  {
    name: 'departement_manquant',
    status: 'ko',
    enabled: true,
    any_of: [{ column: 'Department', op: 'eq', value: 'Missing' }],
    description: {
      fr: 'Signale une écriture manuelle dont l’opérateur est introuvable dans le mapping des opérateurs : son département est donc inconnu.',
      en: 'Flags a manual entry whose operator is not found in the operator mapping, so their department is unknown.',
    },
  },
  {
    name: 'bu_manquante',
    status: 'ko',
    enabled: true,
    any_of: [{ column: 'BU3_BU5_ShortName', op: 'eq', value: 'Missing' }],
    description: {
      fr: 'Signale une écriture dont la section n’a pas de BU agrégée : BU absente des périmètres ou du mapping des BU.',
      en: 'Flags an entry whose section has no aggregated BU: BU missing from the perimeters or from the BU mapping.',
    },
  },
  {
    name: 'description_application_manquante',
    status: 'ko',
    enabled: true,
    any_of: [{ column: 'Management_Application_Description', op: 'eq', value: 'Missing' }],
    description: {
      fr: 'Signale une écriture dont l’application de gestion n’a pas de description dans le mapping des applications.',
      en: 'Flags an entry whose management application has no description in the application mapping.',
    },
  },
];

type MockOrigin = {
  code: string;
  rule?: string;
  source: string;
  source_column: string;
  key_column: string;
  n_rows: number;
  n_values: number;
  values: { value: string; n_rows: number; found?: string }[];
};
const origin = (
  code: string,
  source: string,
  source_column: string,
  key_column: string,
  values: [string, number, string?][],
  more: [number, number] = [0, 0],
  rule?: string,
): MockOrigin => ({
  code,
  ...(rule ? { rule } : {}),
  source,
  source_column,
  key_column,
  n_rows: values.reduce((sum, [, rows]) => sum + rows, 0) + more[1],
  n_values: values.length + more[0],
  values: values.map(([value, n_rows, found]) => ({ value, n_rows, ...(found ? { found } : {}) })),
});
const column = (...origins: MockOrigin[]) => ({ n_rows: origins.reduce((sum, o) => sum + o.n_rows, 0), origins });

/**
 * Where the anomalies of the OD enrichment come from (`transform_metrics.anomaly_origins` of the back), by enriched
 * column: the file to act on, the lookup that found nothing, and the values concerned.
 */
export const MOCK_ANOMALY_ORIGINS = {
  version: 1,
  columns: {
    Section_T_NT: column(
      origin('key_absent', 'perimeters', 'Section', 'Section', [['K41', 14], ['Z07', 6]]),
      origin('value_empty', 'perimeters', 'Service', 'Section', [['B22', 4]]),
    ),
    PCI_Classification: column(
      origin(
        'key_absent',
        'accounts',
        'Code',
        'PCI',
        [['60512000', 31], ['70611400', 12], ['60650010', 9], ['61320000', 7], ['70880200', 5], ['60110900', 4], ['62260000', 3], ['70410300', 3], ['60640000', 2], ['61560100', 2]],
        [4, 5],
      ),
      origin('processing_rule', 'mapping_pci_exception', 'PCI_Classification', 'PCI', [['56610000', 11]], [0, 0], 'pci_566'),
    ),
    Is_PCI_Excluded: column(
      origin('processing_rule', 'mapping_pci_exception', 'Exception_root_cause', 'PCI', [['70230000', 8]], [0, 0], 'ift_outstanding'),
    ),
    Account_Typology: column(origin('business_value', 'accounts', 'Accounts type', 'PCI', [['60110000', 9, 'TECHNIQUE'], ['70990000', 3, 'DECLARATIF']])),
    Entry_Type: column(origin('key_format', 'mapping_app_passage', 'Accounting_Application', 'Accounting_Application', [['sap-gl', 6]])),
    Department: column(
      origin('key_absent', 'mapping_user_department', 'ID_Letter / ID_Number', 'Operator_ID', [['dmartin', 9], ['a04512', 5], ['lpetit', 2]]),
      origin('value_empty', 'mapping_user_department', 'Department', 'Operator_ID', [['sroux', 3]]),
    ),
    BU3_BU5_ShortName: column(origin('key_absent', 'mapping_bu_agr', 'BU3_BU5_FullName', 'BU3_BU5', [['Global Credit Solutions', 7]])),
    Management_Application_Description: column(
      origin('value_empty', 'mapping_app_description', 'Management_Application_Description', 'Management_Application', [['APP-REC', 4]]),
    ),
    // Names of the people: looked up by identifier in the user file. Checks "to review": they block nothing.
    Operator_Name: column(origin('key_absent', 'mapping_user_department', 'ID_Letter / ID_Number', 'Operator_ID', [['jdurand', 11], ['mleroy', 7]])),
    Validator_Name: column(origin('key_absent', 'mapping_user_department', 'ID_Letter / ID_Number', 'Validator_ID', [['pmartin', 40], ['sbenali', 17]])),
  },
};

/**
 * Coherence checks the OD enrichment declares, as its metrics list them (`coherence_checks`): the blocking ones
 * first, then those to review. `blocking: false` gives an enrichment where only the checks to review found entries.
 */
export const mockCoherenceChecks = (blocking = true) =>
  (
    [
      ['pci_missing', ['PCI_Classification'], 'ko', 92],
      ['typology_missing', ['Account_Typology'], 'ko', 0],
      ['department_missing', ['Department'], 'ko', 31],
      ['bu_missing', ['BU3_BU5_ShortName'], 'ko', 12],
      ['section_not_t', ['Section_T_NT'], 'ko', 24],
      ['entry_type_missing', ['Entry_Type'], 'ko', 3],
      ['pci_exclusion_missing', ['Is_PCI_Excluded'], 'ko', 0],
      ['typology_not_standard', ['Account_Typology'], 'pending', 12],
      ['operator_name_missing', ['Operator_Name'], 'pending', 18],
      ['validator_name_missing', ['Validator_Name'], 'pending', 57],
      ['four_eyes', ['Operator_ID', 'Validator_ID'], 'pending', 9],
      ['app_description_missing', ['Management_Application_Description'], 'pending', 4],
    ] as const
  ).map(([key, columns, status, n_rows]) => ({ key, columns: [...columns], status, n_rows: status === 'ko' && !blocking ? 0 : n_rows }));

/** Filter report of an enrichment that kept `kept` entries (`filter_report`): each entry counted at its first filter. */
export const mockFilterReport = (kept: number) => {
  const removed: [string, number][] = [
    ['empty_rows', 2],
    ['section_nt', 3104],
    ['entry_type_auto', 9210],
    ['pci_excluded', 412],
    ['account_typology', 268],
    ['normative_code', 77],
  ];
  const start = kept + removed.reduce((sum, [, n]) => sum + n, 0);
  let remaining = start;
  return { start, filters: removed.map(([key, n]) => ({ key, removed: n, remaining: (remaining -= n) })), final: kept };
};

/**
 * Gate of a fused run halted after its enrichment (`fusion.gate`): stopped on its KO, or with none for the choice of
 * the steps alone. In the demo no ML model decides on the server: that step cannot be chosen.
 */
export const mockGate = (ko: number) => ({
  reason: ko > 0 ? 'ko' : 'choice',
  ko,
  escalated: [] as string[],
  available: { rules_pass1: true, rules_pass2: true, q1: true, ml: false, ai: true, preexisting: true },
});

/** The same origins for a run with `factor` times more anomalies. */
const scaledOrigins = (factor: number) => ({
  ...MOCK_ANOMALY_ORIGINS,
  columns: Object.fromEntries(
    Object.entries(MOCK_ANOMALY_ORIGINS.columns).map(([name, { n_rows, origins }]) => [
      name,
      {
        n_rows: n_rows * factor,
        origins: origins.map((o) => ({ ...o, n_rows: o.n_rows * factor, values: o.values.map((v) => ({ ...v, n_rows: v.n_rows * factor })) })),
      },
    ]),
  ),
});

/** Files dropped for the sources of the OD generation, as the back records them on the run. */
export const MOCK_OD_FILES: Record<string, string> = {
  entries_od: 'inputs/2026-12/OD_cumul_2026-12.csv',
  accounts: 'inputs/2026-12/eMatch_List_of_accounts_2026-12.xlsx',
  perimeters: 'inputs/2026-12/eMatch_List_of_perimeters_2026-12.xlsx',
  mapping_pci_exception: 'inputs/2026-12/Mapping_PCI_Exception.xlsx',
  mapping_bu_agr: 'inputs/2026-12/Mapping_BU_AGR.xlsx',
  mapping_app_passage: 'inputs/2026-12/Mapping_APP_Passage.xlsx',
  mapping_user_department: 'inputs/2026-12/Mapping_User_Departement.xlsx',
  mapping_app_description: 'inputs/2026-12/Mapping_APP_Description.xlsx',
};

/** Sources of the OD generation; the fused categorization asks for them too (its enrichment phase). */
export const MOCK_OD_SOURCES = [
  'entries_od',
  'accounts',
  'accounting_entities',
  'perimeters',
  'excluded_sections',
  'fx_rates',
  'ematch_correction_details',
  'directory_windows',
  'directory_people',
  'mapping_pci_exception',
  'mapping_section_exception',
  'mapping_bu_agr',
  'mapping_app_passage',
  'mapping_user_department',
  'mapping_app_description',
];
export const MOCK_OD_OPTIONAL_SOURCES = ['directory_windows', 'directory_people'];

export const MOCK_CONTROLS: ControlSummary[] = [
  {
    control_id: 'section_setting',
    label: 'Section Setting Controls — Service, Managers, Financing (SEC-C02/C03)',
    champion: 'v003',
    versions: ['v001', 'v002', 'v003'],
    source_names: ['perimeters', 'rpg_fdi', 'setting'],
    last_execution: { run_id: '01M91320GJDR7Q', status: 'failed', started_at: '2026-12-04T18:53:00' },
    manager: 'H. Tanaka',
    section_code: 'SEC-C02',
    kure_status: null,
    periodicity: 'monthly',
    risk_level: null,
    planning: { steps: [] },
    description:
      'Contrôle le paramétrage eMatch des sections : cohérence section/sous-section, dérivation du service attendu (HP, CMF, CMFR, PnL-BS-*), vérification des Unit/Section managers (FDI/RPG, HP, non-FDI), et cohérence du financing tick.',
    owner: 'fdi-datr@hermes.local',
    created_at: '2026-08-11T12:00:00',
    category: 'SEC-C02',
  },
  {
    control_id: 'manual_entries_categorization',
    label: 'Manual Entries Categorization — Synthèse PNL & CRS (ME-001)',
    champion: 'v004',
    versions: ['v001', 'v002', 'v003', 'v004'],
    // Fused control: the sources of its enrichment (the OD generation), then its own, without the synthesis
    // the enrichment writes (controls API of the back, `_fused_launch_fields`).
    source_names: [...MOCK_OD_SOURCES, 'synthese_od_q1', 'mapping_categorization'],
    optional_source_names: [...MOCK_OD_OPTIONAL_SOURCES, 'synthese_od_q1', 'mapping_categorization'],
    last_execution: { run_id: '01M9EXCAT001', status: 'failed', started_at: '2026-12-09T15:06:00' },
    section_code: 'ME-001',
    periodicity: 'monthly',
    owner: 'ccc-team@hermes.local',
    created_at: '2026-07-01T09:00:00',
  },
  {
    control_id: 'od_data_generation',
    label: 'Génération et enrichissement des entrées manuelles OD',
    champion: 'v003',
    versions: ['v001', 'v002', 'v003'],
    source_names: [...MOCK_OD_SOURCES],
    // Optional by design in the back (optional_sources.py): the generation runs without the directories.
    optional_source_names: [...MOCK_OD_OPTIONAL_SOURCES],
    last_execution: { run_id: '01M97XTCGK64', status: 'succeeded', started_at: '2026-12-07T12:22:00' },
    periodicity: 'monthly',
    owner: 'ccc-team@hermes.local',
    created_at: '2026-05-14T09:00:00',
    description: MOCK_OD_DESCRIPTION,
  },
];

let seq = 0;
function runId(prefix: string): string {
  seq++;
  return `01M${prefix}${String(seq).padStart(4, '0')}${'QXRT'[seq % 4]}`;
}

function exec(
  control_id: string,
  version: string,
  started: string,
  status: 'succeeded' | 'failed' | 'running' | 'halted',
  opts: Partial<ExecutionSummary> = {},
): ExecutionSummary {
  const ok = opts.n_ok ?? null;
  const ko = opts.n_ko ?? null;
  const pending = opts.n_pending ?? null;
  return {
    run_id: opts.run_id ?? runId(control_id.slice(0, 2).toUpperCase()),
    control_id,
    control_version: version,
    control_date: started.slice(0, 10),
    launched_by: opts.launched_by ?? MOCK_PEOPLE[seq % MOCK_PEOPLE.length],
    launched_by_name: null,
    status,
    sources: {},
    status_counts: status === 'succeeded' ? { ok: ok ?? 0, ko: ko ?? 0, pending: pending ?? 0 } : {},
    n_rows: status === 'succeeded' ? (ok ?? 0) + (ko ?? 0) + (pending ?? 0) : null,
    n_ok: ok,
    n_ko: ko,
    n_pending: pending,
    n_new_ko: opts.n_new_ko ?? (status === 'succeeded' ? ko : null),
    duration_s: opts.duration_s ?? null,
    send_status: status === 'succeeded' ? 'skipped · simulated' : null,
    report_format: null,
    // The OD generation writes its results as CSV only (no Excel workbook).
    excel_available: status === 'succeeded' && control_id !== 'od_data_generation',
    started_at: started,
    ended_at: status === 'running' ? null : started,
    error:
      status === 'failed'
        ? (opts.error ?? 'Categorization execution failed; see audit stage and diagnostics.')
        : null,
    audit_available: status !== 'running',
    // A finished OD generation says where its anomalies come from, and which files were dropped for its sources.
    ...(control_id === 'od_data_generation' && status === 'succeeded'
      ? { transform_metrics: { anomaly_origins: scaledOrigins(Math.max(1, Math.round((ko ?? 0) / 162))) }, sources: MOCK_OD_FILES }
      : {}),
    ...opts,
  };
}

const SS_ERR =
  'MlflowException: (sqlite3.OperationalError) disk I/O error (Background on this error at: https://sqlalche.me/e/21/e3q8)';

/** Enrichment result of a fused run, as the back writes it in `transform_metrics.enrichment`. */
const enrichment = (ok: number, ko: number, pending: number) => ({
  control_id: 'od_data_generation',
  control_version: 'v003',
  status_counts: { ok, ko, pending },
  n_rows: ok + ko + pending,
  // The rules of the enrichment version that ran: those at the `ko` status are the coherence checks that stop the run.
  rules: MOCK_OD_RULES.map(({ name, status, enabled }) => ({ name, status, enabled })),
  // What the OD generation itself reported, kept whole: where its anomalies come from, its declared checks and
  // what each of its filters removed.
  transform_metrics: {
    anomaly_origins: MOCK_ANOMALY_ORIGINS,
    coherence_checks: mockCoherenceChecks(ko > 0),
    filter_report: mockFilterReport(ok + ko + pending),
  },
  duration_s: 412,
});
/**
 * What the campaign summary of a run with chosen steps adds, as far as the execution page reads it: the filters of
 * the categorization from the `rows` entries it read down to the `kept` ones it judged, and what became of the
 * proposals of pass 2.
 */
export const mockChosenCampaign = (rows: number, kept: number) => {
  const blank = Math.min(20, rows - kept);
  const notFdi = rows - kept - blank;
  return {
    filters: {
      start: rows,
      filters: [
        { key: 'not_fdi', removed: notFdi, remaining: rows - notFdi },
        { key: 'blank_key', removed: blank, remaining: rows - notFdi - blank },
      ],
      final: rows - notFdi - blank,
    },
    // `replaced` is keyed by the origin of the step that replaced, as the engine writes it: Q1, ML, AI.
    steps: [{ id: 'rules_pass2', details: { selected: true, proposed: 214, kept: 151, replaced: { AI: 22, Q1: 41 } } }],
  };
};
const fusion = (phase: 'enrichment' | 'categorization', more: Record<string, unknown> = {}) => ({
  enrichment_control_id: 'od_data_generation',
  enrichment_version: 'v003',
  phase,
  frozen_sources: {},
  ...more,
});

export const MOCK_EXECUTIONS: ExecutionSummary[] = [
  exec('manual_entries_categorization', 'v004', '2026-12-09T15:06:00', 'running', { run_id: '01M9EXCAT001', duration_s: null }),
  // Fused runs (enrichment then categorization in one execution): each stops after its enrichment, where the
  // categorization steps are chosen. The first has 162 entries that fail the coherence checks: the page offers to
  // rerun with other sources or to continue anyway.
  exec('manual_entries_categorization', 'v004', '2026-12-09T14:02:00', 'halted', {
    run_id: '01M9FUSED001',
    duration_s: 412,
    send_status: null,
    sources: MOCK_OD_FILES,
    transform_metrics: { fusion: fusion('enrichment', { gate: mockGate(162) }), enrichment: enrichment(4820, 162, 0) },
  }),
  // This one has no coherence KO, only checks to review: it waits for the choice of the steps alone. Its entries
  // are all counted OK: the rules of the demo are all KO rules, and its rule synthesis would count a pending entry
  // as a KO of one of them. The checks to review come from the declared checks of the enrichment.
  exec('manual_entries_categorization', 'v004', '2026-12-09T13:20:00', 'halted', {
    run_id: '01M9FUSED003',
    duration_s: 398,
    send_status: null,
    sources: MOCK_OD_FILES,
    transform_metrics: { fusion: fusion('enrichment', { gate: mockGate(0) }), enrichment: enrichment(4982, 0, 0) },
  }),
  // The second was resumed despite 38 coherence KO, and went to the end of its categorization.
  exec('manual_entries_categorization', 'v004', '2026-12-09T12:10:00', 'succeeded', {
    run_id: '01M9FUSED002',
    n_ok: 1493,
    n_ko: 204,
    n_pending: 31,
    duration_s: 1108,
    transform_metrics: {
      fusion: fusion('categorization', {
        accepted: { by: 'u-0002', by_name: 'Léa Bernard', at: '2026-12-09T12:19:00', ko: 38 },
        steps: {
          selection: { rules_pass1: true, rules_pass2: true, q1: true, ml: false, ai: true, preexisting: false },
          by: 'u-0002',
          by_name: 'Léa Bernard',
          at: '2026-12-09T12:19:00',
        },
      }),
      enrichment: enrichment(5010, 38, 0),
      campaign_summary: mockChosenCampaign(5048, 1493 + 204 + 31),
    },
  }),
  exec('manual_entries_categorization', 'v004', '2026-12-09T11:21:00', 'succeeded', { n_ok: 1658, n_ko: 43664, n_pending: 73, duration_s: 1343 }),
  exec('manual_entries_categorization', 'v004', '2026-12-09T11:12:00', 'failed', { duration_s: 188 }),
  exec('manual_entries_categorization', 'v004', '2026-12-09T10:34:00', 'failed'),
  // Its perimeter workbook could not be written (mock-executions.ts): the detail page offers to regenerate it.
  exec('manual_entries_categorization', 'v004', '2026-12-09T10:30:00', 'succeeded', {
    run_id: '01M9EXCAT005',
    n_ok: 450,
    n_ko: 76,
    n_pending: 0,
    duration_s: 11,
    excel_available: false,
  }),
  exec('manual_entries_categorization', 'v004', '2026-12-09T09:24:00', 'succeeded', { n_ok: 489, n_ko: 0, n_pending: 37, duration_s: 407 }),
  exec('manual_entries_categorization', 'v004', '2026-12-08T12:24:00', 'failed'),
  exec('manual_entries_categorization', 'v004', '2026-12-08T10:28:00', 'failed'),
  exec('od_data_generation', 'v003', '2026-12-07T12:22:00', 'succeeded', { run_id: '01M97XTCGK64', n_ok: 206028, n_ko: 12775, n_pending: 0, duration_s: 406 }),
  exec('manual_entries_categorization', 'v004', '2026-12-07T10:54:00', 'failed'),
  exec('od_data_generation', 'v003', '2026-12-07T10:37:00', 'succeeded', { n_ok: 0, n_ko: 134617, n_pending: 0, duration_s: 500 }),
  exec('section_setting', 'v003', '2026-12-04T18:53:00', 'failed', { run_id: '01M91320GJDR7Q', error: SS_ERR, duration_s: 0.4 }),
  exec('section_setting', 'v003', '2026-12-04T18:53:00', 'failed', { error: SS_ERR, duration_s: 0.3 }),
  exec('section_setting', 'v003', '2026-11-18T10:22:00', 'succeeded', { run_id: '01M7PZE8RK2A', n_ok: 909, n_ko: 3935, n_pending: 235, duration_s: 44 }),
  exec('section_setting', 'v003', '2026-10-26T17:44:00', 'succeeded', { n_ok: 909, n_ko: 3935, n_pending: 235, duration_s: 42 }),
  exec('section_setting', 'v003', '2026-10-15T15:51:00', 'succeeded', { n_ok: 554, n_ko: 3998, n_pending: 527, duration_s: 30 }),
  exec('section_setting', 'v002', '2026-10-15T14:52:00', 'succeeded', { n_ok: 554, n_ko: 3998, n_pending: 527, duration_s: 31 }),
  exec('section_setting', 'v002', '2026-09-30T15:42:00', 'succeeded', { n_ok: 554, n_ko: 3998, n_pending: 527, duration_s: 35, launched_by: null }),
  exec('section_setting', 'v002', '2026-09-30T14:50:00', 'succeeded', { n_ok: 554, n_ko: 3998, n_pending: 527, duration_s: 31, launched_by: null }),
  exec('section_setting', 'v001', '2026-09-10T14:20:00', 'succeeded', { n_ok: 1097, n_ko: 3778, n_pending: 133, duration_s: 23, launched_by: null }),
  exec('section_setting', 'v001', '2026-08-28T18:03:00', 'succeeded', { n_ok: 1136, n_ko: 3793, n_pending: 150, duration_s: 27, launched_by: null }),
];
