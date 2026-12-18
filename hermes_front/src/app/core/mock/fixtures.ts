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
 * The seven checks of the real OD generation (od_data_generation.py, `_controls`, after EasyMorph Module 2),
 * on the columns it writes: "Missing" marks a lookup that failed.
 */
export const MOCK_OD_RULES: MockJudgeRule[] = [
  {
    name: 'section_not_treated',
    status: 'ko',
    enabled: true,
    all_of: [{ column: 'Section_T_NT', op: 'ne', value: 'T' }],
    description: {
      fr: 'Signale une écriture dont la section n’est pas marquée « T » (traitée) dans les périmètres, ou dont la section est introuvable (« Missing »).',
      en: 'Flags an entry whose section is not marked "T" (treated) in the perimeters, or whose section cannot be found ("Missing").',
    },
  },
  {
    name: 'pci_not_standard',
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
    name: 'entry_type_missing',
    status: 'ko',
    enabled: true,
    all_of: [{ column: 'Entry_Type', op: 'eq', value: 'Missing' }],
    description: {
      fr: 'Signale une écriture dont le type (manuelle, automatique…) ne peut pas être déduit de sa typologie d’écriture.',
      en: 'Flags an entry whose type (manual, automatic…) cannot be derived from its writing typology.',
    },
  },
  {
    name: 'department_missing',
    status: 'ko',
    enabled: true,
    all_of: [{ column: 'Department', op: 'eq', value: 'Missing' }],
    description: {
      fr: 'Signale une écriture dont l’auteur est introuvable dans l’annuaire : son département est donc inconnu.',
      en: 'Flags an entry whose author is not found in the directory, so their department is unknown.',
    },
  },
  {
    name: 'bu_missing',
    status: 'ko',
    enabled: true,
    all_of: [{ column: 'BU3_BU5_ShortName', op: 'eq', value: 'Missing' }],
    description: {
      fr: 'Signale une écriture dont la section n’a pas de BU3 / BU5 (unité métier) dans les périmètres.',
      en: 'Flags an entry whose section has no BU3 / BU5 business unit in the perimeters.',
    },
  },
  {
    name: 'app_description_missing',
    status: 'ko',
    enabled: true,
    all_of: [{ column: 'Management_Application_Description', op: 'eq', value: 'Missing' }],
    description: {
      fr: 'Signale une écriture dont l’application de gestion n’a pas de description dans le mapping des applications.',
      en: 'Flags an entry whose management application has no description in the application mapping.',
    },
  },
  {
    name: 'operator_is_validator',
    status: 'ko',
    enabled: true,
    any_of: [
      { column: 'Validator_ID', op: 'col_eq', other_column: 'Operator_ID' },
      { column: 'Validator_ID', op: 'is_null' },
    ],
    description: {
      fr: 'Signale une écriture validée par la personne qui l’a saisie, ou sans validateur : le principe des quatre yeux n’est pas respecté.',
      en: 'Flags an entry validated by the person who entered it, or with no validator: the four-eyes principle is not met.',
    },
  },
];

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
    source_names: ['synthese_od', 'mapping_categorization'],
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
    source_names: [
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
    ],
    // Optional by design in the back (optional_sources.py): the generation runs without the directories.
    optional_source_names: ['directory_windows', 'directory_people'],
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
  status: 'succeeded' | 'failed' | 'running',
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
    ...opts,
  };
}

const SS_ERR =
  'MlflowException: (sqlite3.OperationalError) disk I/O error (Background on this error at: https://sqlalche.me/e/21/e3q8)';

export const MOCK_EXECUTIONS: ExecutionSummary[] = [
  exec('manual_entries_categorization', 'v004', '2026-12-09T15:06:00', 'running', { run_id: '01M9EXCAT001', duration_s: null }),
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
    // Started by the OD run 01M97XTCGK64 (« Lancer la catégorisation à la suite »).
    transform_metrics: { chained_from: { run_id: '01M97XTCGK64', sha256: '9f2c4e1a7b3d5f6081a2c3e4d5f60718293a4b5c6d7e8f9012a3b4c5d6e7f809' } },
  }),
  exec('manual_entries_categorization', 'v004', '2026-12-09T09:24:00', 'succeeded', { n_ok: 489, n_ko: 0, n_pending: 37, duration_s: 407 }),
  exec('manual_entries_categorization', 'v004', '2026-12-08T12:24:00', 'failed'),
  exec('manual_entries_categorization', 'v004', '2026-12-08T10:28:00', 'failed'),
  exec('od_data_generation', 'v003', '2026-12-07T12:22:00', 'succeeded', {
    run_id: '01M97XTCGK64',
    n_ok: 206028,
    n_ko: 12775,
    n_pending: 0,
    duration_s: 406,
    transform_metrics: { chain: { status: 'launched', run_id: '01M9EXCAT005', control_id: 'manual_entries_categorization', version: 'v004' } },
  }),
  exec('manual_entries_categorization', 'v004', '2026-12-07T10:54:00', 'failed'),
  exec('od_data_generation', 'v003', '2026-12-07T10:37:00', 'succeeded', {
    n_ok: 0,
    n_ko: 134617,
    n_pending: 0,
    duration_s: 500,
    transform_metrics: {
      chain: { status: 'refused', error: "Fichiers supprimés depuis le lancement de l'OD : ['synthese_od_q1']." },
    },
  }),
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
