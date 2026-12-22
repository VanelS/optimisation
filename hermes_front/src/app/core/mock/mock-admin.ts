import { emptyDefinition } from '../../controle-creation/models/controle.model';
import { HttpParams } from '@angular/common/http';
import { UserProfileRecord } from '../models';
import { AdminOverview, PromotionRole } from '../../features/admin/admin-console.service';
import { MOCK_CONTROLS, MOCK_EXECUTIONS, MOCK_PEOPLE, MOCK_USER } from './fixtures';
import { MockRoute, fail, reply } from './mock-types';

/** Mock routes owned by the admin area: session drafts, user profiles, ML administration, admin console. */

type Obj = Record<string, unknown>;
const DAY = 86_400_000;
const iso = (offsetMs = 0) => new Date(Date.now() + offsetMs).toISOString();
// Fake "encryption": base64 of the JSON payload, enough to exercise the encrypt/decrypt round trip.
const b64 = (s: string) => btoa(String.fromCharCode(...new TextEncoder().encode(s)));
const unb64 = (s: string) => new TextDecoder().decode(Uint8Array.from(atob(s), (c) => c.charCodeAt(0)));

// ---------------- Session drafts ----------------

interface Envelope {
  draft_id: string;
  draft_type: string;
  schema_version: number;
  label: string | null;
  created_at: string;
  updated_at: string;
  expires_at: string;
  key_version: string;
  nonce: string;
  ciphertext: string;
  aad: string;
}

let draftSeq = 3;
function envelope(
  id: string,
  type: string,
  version: number,
  label: string | null,
  payload: unknown,
  ageMs = 0,
): Envelope {
  return {
    draft_id: id,
    draft_type: type,
    schema_version: version,
    label,
    created_at: iso(-ageMs),
    updated_at: iso(-ageMs),
    expires_at: iso(7 * DAY - ageMs),
    key_version: 'mock-v1',
    nonce: b64(id),
    ciphertext: b64(JSON.stringify(payload)),
    aad: b64(`${id}:${MOCK_USER.sub}:${type}:${version}`),
  };
}

const drafts: Envelope[] = [
  envelope(
    'drf-Qm9zc2EtMDAx',
    'control-creation',
    1,
    'Suspense accounts ageing — new control',
    {
      currentStep: 0,
      definition: {
        ...emptyDefinition(),
        naming: {
          ...emptyDefinition().naming,
          name: 'Suspense accounts ageing',
          code: 'SUS-AGE01',
          controlId: 'suspense_accounts_ageing',
          family: 'reconciliation',
          criticality: 'high',
          frequency: 'monthly',
        },
      },
    },
    25 * 60_000,
  ),
  envelope(
    'drf-Q3RybC0wMDI',
    'control-detail',
    1,
    'Manual entries categorization — rules',
    { controlId: 'manual_entries_categorization', tab: 'rules', controlDate: '2026-11-30', selectedVersion: null },
    3 * 3_600_000,
  ),
  envelope('drf-RGlzcC0wMDM', 'disposition', 1, null, { runId: 'MA-0042', rows: 12 }, DAY + 2 * 3_600_000),
];

const summary = ({ key_version, nonce, ciphertext, aad, ...rest }: Envelope) => rest;

const sessionRoutes: MockRoute[] = [
  {
    method: 'GET',
    path: /^\/session\/drafts$/,
    handle: () => ({
      drafts: [...drafts].sort((a, b) => b.updated_at.localeCompare(a.updated_at)).map(summary),
    }),
  },
  {
    method: 'POST',
    path: /^\/session\/drafts\/encrypt$/,
    handle: ({ body }) => {
      const b = (body ?? {}) as Obj;
      if (typeof b['draft_type'] !== 'string' || typeof b['schema_version'] !== 'number')
        return fail(422, 'draft_type and schema_version are required');
      const env = envelope(
        `drf-mock-${++draftSeq}`,
        b['draft_type'],
        b['schema_version'],
        typeof b['label'] === 'string' ? b['label'] : null,
        b['payload'] ?? {},
      );
      // One draft per type, as on the server.
      const same = drafts.findIndex((d) => d.draft_type === env.draft_type);
      if (same >= 0) drafts.splice(same, 1);
      drafts.push(env);
      return env;
    },
  },
  {
    method: 'POST',
    path: /^\/session\/drafts\/decrypt$/,
    handle: ({ body }) => {
      const env = ((body ?? {}) as { envelope?: Partial<Envelope> }).envelope;
      if (!env?.ciphertext || !env.expires_at) return fail(400, 'Draft unavailable');
      if (Date.parse(env.expires_at) <= Date.now()) return fail(400, 'Draft unavailable');
      try {
        return { payload: JSON.parse(unb64(env.ciphertext)) };
      } catch {
        return fail(400, 'Draft unavailable');
      }
    },
  },
  {
    method: 'GET',
    path: /^\/session\/drafts\/([^/]+)$/,
    handle: ({ params: [id] }) => drafts.find((d) => d.draft_id === id) ?? fail(404, 'Draft unavailable'),
  },
  {
    method: 'DELETE',
    path: /^\/session\/drafts\/([^/]+)$/,
    handle: ({ params: [id] }) => {
      const i = drafts.findIndex((d) => d.draft_id === id);
      if (i >= 0) drafts.splice(i, 1);
      return { status: 'deleted' };
    },
  },
];

// ---------------- User profiles ----------------

let profileSeq = 6;
const profiles: UserProfileRecord[] = [
  { id: 1, email: MOCK_PEOPLE[1], profile: 'ccc', granted_by: MOCK_USER.sub!, granted_at: iso(-40 * DAY) },
  { id: 2, email: MOCK_PEOPLE[1], profile: 'datr', granted_by: MOCK_USER.sub!, granted_at: iso(-12 * DAY) },
  { id: 3, email: MOCK_PEOPLE[2], profile: 'ccc', granted_by: MOCK_USER.sub!, granted_at: iso(-31 * DAY) },
  { id: 4, email: MOCK_PEOPLE[3], profile: 'datr', granted_by: 'u-0007', granted_at: iso(-5 * DAY) },
  { id: 5, email: MOCK_USER.email!, profile: 'ccc', granted_by: 'u-0007', granted_at: iso(-90 * DAY) },
  { id: 6, email: MOCK_USER.email!, profile: 'datr', granted_by: 'u-0007', granted_at: iso(-90 * DAY) },
];
const byEmail = (a: UserProfileRecord, b: UserProfileRecord) =>
  a.email.localeCompare(b.email) || a.profile.localeCompare(b.profile);

const profileRoutes: MockRoute[] = [
  { method: 'GET', path: /^\/admin\/user-profiles$/, handle: () => [...profiles].sort(byEmail) },
  {
    method: 'PUT',
    path: /^\/admin\/user-profiles$/,
    handle: ({ body }) => {
      const { email, profile } = (body ?? {}) as { email?: string; profile?: string };
      const normalized = (email ?? '').trim().toLowerCase();
      if (!normalized.includes('@') || normalized.length > 320 || (profile !== 'ccc' && profile !== 'datr'))
        return fail(422, { code: 'user_profile_invalid' });
      if (profiles.some((p) => p.email === normalized && p.profile === profile))
        return fail(409, { code: 'profile_already_granted' });
      const row: UserProfileRecord = {
        id: ++profileSeq,
        email: normalized,
        profile,
        granted_by: MOCK_USER.sub!,
        granted_at: iso(),
      };
      profiles.push(row);
      return reply(201, row);
    },
  },
  {
    method: 'DELETE',
    path: /^\/admin\/user-profiles\/(\d+)$/,
    handle: ({ params: [id] }) => {
      const i = profiles.findIndex((p) => String(p.id) === id);
      if (i < 0) return fail(404, { code: 'user_profile_not_found' });
      profiles.splice(i, 1);
      return reply(204, null);
    },
  },
];

// ---------------- ML administration ----------------

const FEATURES = [
  'Ledger_Group',
  'Accounting_Entry_Comment',
  'PCI',
  'eMatch_Product',
  'Accounting_Application',
  'Accounting_Event_Code',
  'RDJ_Product_Code',
  'Management_Application',
  'Section',
  'BU3_BU5_ShortName',
  'Mnemo_External_Party_FM',
];
const sha = (seed: string) => {
  let h = 2166136261;
  for (const ch of seed) h = Math.imul(h ^ ch.charCodeAt(0), 16777619) >>> 0;
  return Array.from({ length: 8 }, (_, i) => ((h * (i + 7)) >>> 0).toString(16).padStart(8, '0')).join('');
};
const qnum = (v: string | null, fallback: number) =>
  v !== null && /^\d+$/.test(v) ? Number(v) : fallback;
const page = (items: unknown[], query: HttpParams) => {
  const limit = qnum(query.get('limit'), 50);
  const offset = qnum(query.get('offset'), 0);
  return { items: items.slice(offset, offset + limit), total: items.length, limit, offset };
};

const datasets: Obj[] = [
  {
    dataset_id: 'ds-2026-10-full',
    kind: 'full',
    label: 'October 2026 — attested categorization',
    rows: 4812,
    documents: 1290,
    snapshot_sha256: sha('ds-2026-10-full'),
    taxonomy_version: 'tx-2026.2',
    created_at: iso(-48 * DAY),
    created_by: MOCK_PEOPLE[1],
  },
  {
    dataset_id: 'ds-2026-11-full',
    kind: 'full',
    label: 'November 2026 — attested categorization',
    rows: 5236,
    documents: 1402,
    snapshot_sha256: sha('ds-2026-11-full'),
    taxonomy_version: 'tx-2026.3',
    created_at: iso(-18 * DAY),
    created_by: MOCK_PEOPLE[1],
  },
];
const campaign = (period: string, rows: number, ageDays: number): Obj => ({
  campaign_id: `MA-${period}`,
  label: 'manual_entries_categorization',
  period,
  rows,
  created_at: iso(-ageDays * DAY),
});
const campaigns: Obj[] = [campaign('2026-10', 6120, 40), campaign('2026-11', 6488, 10)];

const LIMITS = [
  'No campaign input adapter; complete independently attested imports only',
  'Scores uncalibrated; unsupported classes may remain undetectable without a macro constraint',
  'Single period does not establish temporal generalization; small test supports are descriptive',
];
function model(id: string, datasetId: string, jobId: string, ageMs: number, f1: number): Obj {
  const test = {
    rows: 962,
    documents: 258,
    couple_accuracy: f1 + 0.04,
    couple_macro_f1: f1,
    macro_f1: f1 + 0.07,
    top_k_recall: Math.min(0.99, f1 + 0.13),
    abstention: 0.06,
    classes: [
      { couple: '["Charges","Frais généraux"]', rows: 214, documents: 61, recall: f1 + 0.08 },
      { couple: '["Charges","Personnel"]', rows: 168, documents: 44, recall: f1 + 0.05 },
      { couple: '["Produits","Commissions"]', rows: 141, documents: 37, recall: f1 - 0.02 },
      { couple: '["Bilan","Comptes d\'attente"]', rows: 77, documents: 21, recall: f1 - 0.21 },
      { couple: '["Bilan","Provisions"]', rows: 52, documents: 15, recall: f1 - 0.12 },
    ],
  };
  return {
    model_id: id,
    dataset_id: datasetId,
    job_id: jobId,
    created_at: iso(-ageMs),
    mode: ageMs > 20 * DAY ? 'category' : 'tfidf',
    features: FEATURES,
    metrics: test,
    model_sha256: sha(id),
    report_sha256: sha(`${id}-report`),
    report: { test, limits: LIMITS },
  };
}
const models: Obj[] = [
  model('m-2026-10-a', 'ds-2026-10-full', 'job-0001', 45 * DAY, 0.74),
  model('m-2026-11-a', 'ds-2026-11-full', 'job-0002', 16 * DAY, 0.79),
];

interface MockJob extends Obj {
  job_id: string;
  status: string;
  polls: number;
}
let jobSeq = 2;
const doneJob = (id: string, datasetId: string, modelId: string, ageDays: number): MockJob => ({
  job_id: id,
  dataset_id: datasetId,
  seed: 17,
  status: 'succeeded',
  progress: 1,
  model_id: modelId,
  error: null,
  created_at: iso(-ageDays * DAY - 3_600_000),
  started_at: iso(-ageDays * DAY - 3_500_000),
  ended_at: iso(-ageDays * DAY),
  polls: 9,
});
const jobs: MockJob[] = [
  doneJob('job-0002', 'ds-2026-11-full', 'm-2026-11-a', 16),
  doneJob('job-0001', 'ds-2026-10-full', 'm-2026-10-a', 45),
];
const publicJob = ({ polls, ...job }: MockJob) => job;

/** Each poll of a fresh job moves it forward: queued → running (25 % steps) → succeeded. */
function advance(job: MockJob): void {
  if (job.status !== 'queued' && job.status !== 'running') return;
  job.polls++;
  if (job.polls === 1) {
    job.status = 'running';
    job['started_at'] = iso();
  }
  job['progress'] = Math.min(1, job.polls * 0.25);
  if (job.polls >= 4) {
    const id = `m-${new Date().toISOString().slice(0, 10)}-${job.job_id.slice(-4)}`;
    models.unshift(model(id, String(job['dataset_id']), job.job_id, 0, 0.8 + (Number(job['seed']) % 7) / 100));
    Object.assign(job, { status: 'succeeded', progress: 1, model_id: id, ended_at: iso() });
  }
}

let deployment: Obj = {
  mode: 'shadow',
  model_id: 'm-2026-11-a',
  version: 2,
  status: 'ready',
  updated_at: iso(-14 * DAY),
  updated_by: MOCK_PEOPLE[0],
};
const event = (version: number, modelId: string, ageDays: number): Obj => ({
  version,
  action: 'promote',
  mode: 'shadow',
  model_id: modelId,
  actor: MOCK_PEOPLE[0],
  at: iso(-ageDays * DAY),
});
const history: Obj[] = [event(2, 'm-2026-11-a', 14), event(1, 'm-2026-10-a', 44)];

function deploy(action: string, mode: unknown, modelId: unknown, expected: unknown): unknown {
  if (expected !== null && expected !== undefined && expected !== deployment['version'])
    return fail(409, {
      code: 'deployment_version_conflict',
      message: 'The deployment changed meanwhile; reload it.',
    });
  const version = Number(deployment['version'] ?? 0) + 1;
  const updated_by = MOCK_USER.email;
  deployment = { mode, model_id: modelId, version, status: 'ready', updated_at: iso(), updated_by };
  history.unshift({ version, action, mode, model_id: modelId, actor: MOCK_USER.email, at: iso() });
  return deployment;
}

function records(payload: unknown): Obj[] {
  const rows = Array.isArray(payload) ? payload : ((payload as Obj | null)?.['records'] as unknown);
  return Array.isArray(rows) ? rows.filter((r): r is Obj => !!r && typeof r === 'object') : [];
}

const ML = '\\/admin\\/categorization-ml';
const ml = (rest: string) => new RegExp(`^${ML}${rest}$`);

const mlRoutes: MockRoute[] = [
  { method: 'GET', path: ml('\\/datasets'), handle: ({ query }) => page(datasets, query) },
  { method: 'GET', path: ml('\\/campaigns'), handle: ({ query }) => page(campaigns, query) },
  {
    method: 'POST',
    path: ml('\\/datasets\\/preview'),
    handle: ({ body }) => {
      const b = (body ?? {}) as Obj;
      const rows = records(b['payload']);
      if (!rows.length)
        return fail(422, { code: 'empty_import', message: 'Expected an array or {"records": [...]}' });
      const columns = Object.keys(rows[0]);
      const features = columns.filter((c) => FEATURES.includes(c) || /^[A-Z]/.test(c));
      const docs = new Set(rows.map((r) => r['document'] ?? r['row_id']));
      const couples = new Set(rows.map((r) => `${r['macro']}/${r['submacro']}`));
      const warnings: string[] = [];
      if (rows.length < 200) warnings.push('Small dataset: test metrics will be descriptive only');
      if (b['kind'] === 'labels' && !columns.includes('label_attestation'))
        warnings.push('label_attestation column missing: labels cannot be attested');
      return {
        kind: b['kind'],
        rows: rows.length,
        documents: docs.size,
        couples: b['kind'] === 'campaigns' ? null : couples.size,
        excluded: rows.filter((r) => !r['macro']).length,
        duplicates: 0,
        features,
        warnings,
        snapshot_sha256: sha(JSON.stringify(rows.slice(0, 50))),
      };
    },
  },
  ...(['import', 'campaigns', 'labels'] as const).map(
    (kind): MockRoute => ({
      method: 'POST',
      path: ml(`\\/datasets\\/${kind}`),
      handle: ({ body }) => {
        const rows = records((body as Obj | null)?.['payload']);
        if (!rows.length) return fail(422, { code: 'empty_import' });
        const datasetKind = kind === 'import' ? 'full' : kind;
        const id = `ds-${iso().slice(0, 10)}-${datasetKind}-${datasets.length + 1}`;
        const ds = {
          dataset_id: id,
          kind: datasetKind,
          label: null,
          rows: rows.length,
          documents: new Set(rows.map((r) => r['document'] ?? r['row_id'])).size,
          snapshot_sha256: sha(id),
          taxonomy_version: 'tx-2026.3',
          created_at: iso(),
          created_by: MOCK_USER.email,
        };
        datasets.unshift(ds);
        if (kind === 'campaigns')
          campaigns.unshift({
            campaign_id: `MA-import-${datasets.length}`,
            label: 'imported attestations',
            period: null,
            rows: rows.length,
            created_at: iso(),
          });
        return reply(201, ds);
      },
    }),
  ),
  { method: 'GET', path: ml('\\/jobs'), handle: ({ query }) => page(jobs.map(publicJob), query) },
  {
    method: 'POST',
    path: ml('\\/jobs'),
    handle: ({ body }) => {
      const { dataset_id, seed } = (body ?? {}) as { dataset_id?: string; seed?: number };
      if (!datasets.some((d) => d['dataset_id'] === dataset_id)) return fail(404, { code: 'dataset_not_found' });
      if (!Number.isInteger(seed) || seed! < 0) return fail(422, { code: 'invalid_seed' });
      const job: MockJob = {
        job_id: `job-${String(++jobSeq).padStart(4, '0')}`,
        dataset_id,
        seed,
        status: 'queued',
        progress: 0,
        model_id: null,
        error: null,
        created_at: iso(),
        started_at: null,
        ended_at: null,
        polls: 0,
      };
      jobs.unshift(job);
      return reply(202, publicJob(job));
    },
  },
  {
    method: 'GET',
    path: ml('\\/jobs\\/([^/]+)'),
    handle: ({ params: [id] }) => {
      const job = jobs.find((j) => j.job_id === id);
      if (!job) return fail(404, { code: 'job_not_found' });
      advance(job);
      return publicJob(job);
    },
  },
  {
    method: 'GET',
    path: ml('\\/models'),
    handle: ({ query }) => page(models.map(({ report, ...m }) => m), query),
  },
  {
    method: 'GET',
    path: ml('\\/models\\/([^/]+)'),
    handle: ({ params: [id] }) =>
      models.find((m) => m['model_id'] === id) ?? fail(404, { code: 'model_not_found' }),
  },
  {
    method: 'POST',
    path: ml('\\/comparisons'),
    handle: ({ body }) => {
      const { baseline_model_id: a, candidate_model_id: b } = (body ?? {}) as Obj;
      const base = models.find((m) => m['model_id'] === a);
      const cand = models.find((m) => m['model_id'] === b);
      if (!base || !cand) return fail(404, { code: 'model_not_found' });
      const metric = (m: Obj, k: string) => Number((m['metrics'] as Obj)[k]);
      const keys = ['couple_accuracy', 'couple_macro_f1', 'macro_f1', 'top_k_recall', 'abstention'];
      return {
        format: 'hermes-model-comparison-v1',
        baseline: { model_id: a, dataset_id: base['dataset_id'], model_sha256: base['model_sha256'] },
        candidate: { model_id: b, dataset_id: cand['dataset_id'], model_sha256: cand['model_sha256'] },
        metrics: Object.fromEntries(
          keys.map((k) => {
            const [x, y] = [metric(base, k), metric(cand, k)];
            return [k, { baseline: x, candidate: y, delta: +(y - x).toFixed(4) }];
          }),
        ),
        same_test_partition: base['dataset_id'] === cand['dataset_id'],
        limits: [
          'Different test partitions are not directly comparable',
          'No significance test on small supports',
        ],
        report_sha256: sha(`${a}:${b}`),
      };
    },
  },
  { method: 'GET', path: ml('\\/deployment'), handle: () => deployment },
  {
    method: 'GET',
    path: ml('\\/deployment\\/history'),
    handle: ({ query }) => history.slice(0, qnum(query.get('limit'), 20)),
  },
  {
    method: 'POST',
    path: ml('\\/deployment\\/promote'),
    handle: ({ body }) => {
      const { model_id, mode, expected_version } = (body ?? {}) as Obj;
      if (!models.some((m) => m['model_id'] === model_id)) return fail(404, { code: 'model_not_found' });
      if (mode !== 'shadow' && mode !== 'assist') return fail(422, { code: 'invalid_mode' });
      return deploy('promote', mode, model_id, expected_version);
    },
  },
  {
    method: 'POST',
    path: ml('\\/deployment\\/rollback'),
    handle: ({ body }) => {
      const previous = history.find((h) => h['model_id'] !== deployment['model_id']);
      if (!previous) return fail(409, { code: 'nothing_to_roll_back' });
      const expected = (body as Obj | null)?.['expected_version'];
      return deploy('rollback', previous['mode'], previous['model_id'], expected);
    },
  },
  {
    method: 'GET',
    path: ml('\\/taxonomy\\/([^/]+)'),
    handle: ({ params: [version] }) => ({
      version,
      macros: [
        { macro: 'Charges', submacros: ['Frais généraux', 'Personnel'] },
        { macro: 'Produits', submacros: ['Commissions'] },
        { macro: 'Bilan', submacros: ["Comptes d'attente", 'Provisions'] },
      ],
    }),
  },
  {
    method: 'GET',
    path: ml('\\/metrics\\/drift'),
    handle: ({ query }) => {
      const campaign = query.get('campaign_id');
      const baseline = query.get('baseline_campaign_id');
      const minSupport = qnum(query.get('min_support'), 30);
      if (!campaigns.some((c) => c['campaign_id'] === campaign)) return fail(404, { code: 'campaign_not_found' });
      if (baseline && baseline === campaign) return fail(422, { code: 'baseline_equals_campaign' });
      const seed = parseInt(sha(`${campaign}:${baseline}`).slice(0, 6), 16);
      const features = Object.fromEntries(
        FEATURES.map((f, i) => {
          if (f === 'Accounting_Entry_Comment')
            return [f, { status: 'cardinality_unmeasured', categories: 1840, unknown_rate: null, psi: null }];
          const counts = { A: 120 + i, B: 80 - i, C: minSupport };
          return [
            f,
            baseline
              ? {
                  status: 'exploratory',
                  counts,
                  unknown_rate: ((seed >> (i + 3)) % 9) / 100,
                  psi: ((seed >> i) % 37) / 100,
                }
              : { status: 'reference_absent', counts, unknown_rate: null, psi: null },
          ];
        }),
      );
      return {
        scope: { taxonomy_sha256: sha('tx'), features_sha256: sha('features'), rules_sha256: sha('rules') },
        rows: 6488,
        reference_rows: baseline ? 6120 : null,
        abstention: 0.071,
        reference_abstention: baseline ? 0.064 : null,
        features,
        limits: [
          'Exploratory smoothed categorical PSI; no universal threshold, alert or automatic retraining',
          'Small row/document support and missing reference prevent robust drift conclusions',
        ],
        report_sha256: sha(`drift:${campaign}:${baseline}`),
      };
    },
  },
];

// ---------------- Admin console ----------------

const day = (offset: number) => iso(-offset * DAY).slice(0, 10);
const consoleState: AdminOverview = {
  controls: MOCK_CONTROLS.map((c, i) => ({
    control_id: c.control_id,
    label: c.label,
    champion: c.champion ?? null,
    enabled: i !== MOCK_CONTROLS.length - 1,
  })),
  models: [
    { key: 'gpt-5.6-sol', label: 'GPT 5.6 Sol', model_id: 'gw-gpt-56-sol', builtin: true, configured: true, enabled: true },
    {
      key: 'claude-sonnet-4.6',
      label: 'Claude Sonnet 4.6',
      model_id: 'gw-claude-sonnet-46',
      builtin: true,
      configured: true,
      enabled: true,
    },
    { key: 'gemini-3.5-flash', label: 'Gemini 3.5 Flash', model_id: 'gw-gemini-35-flash', builtin: false, configured: true, enabled: false },
  ],
  default_model: 'gpt-5.6-sol',
  switches: { llm: true, assistant: true, assistant_chat: true, assistant_confirmation: false },
  llm_mode: 'gateway',
  llm_environment: 'dev',
  pipeline_model: 'gemini-3.5-flash',
  budget_per_run_eur: 1,
  budget_per_day_eur: 5,
  spent_today_eur: 0.412,
  spend: [
    { day: day(0), model: 'gemini-3.5-flash', calls: 184, tokens_in: 412_300, tokens_out: 38_900, cost_eur: 0.412 },
    { day: day(1), model: 'gemini-3.5-flash', calls: 402, tokens_in: 902_100, tokens_out: 81_250, cost_eur: 0.897 },
    { day: day(1), model: 'gpt-5.6-sol', calls: 12, tokens_in: 30_400, tokens_out: 6_100, cost_eur: 0.204 },
    { day: day(3), model: 'gemini-3.5-flash', calls: 96, tokens_in: 210_700, tokens_out: 19_300, cost_eur: 0.208 },
  ],
  running: MOCK_EXECUTIONS.filter((e) => e.status === 'running').map((e, i) => ({
    run_id: e.run_id,
    control_id: e.control_id,
    launched_by_name: e.launched_by ?? null,
    started_at: e.started_at ?? null,
    current_node: 'Transformation',
    last_heartbeat_at: iso(i ? -40 * 60_000 : -20_000),
    is_stalled: i > 0,
  })),
  schedules: MOCK_CONTROLS.slice(0, 3).map((c, i) => ({
    control_id: c.control_id,
    frequency: i ? 'quarterly' : 'monthly',
    active: i !== 2,
    default_owner_name: MOCK_PEOPLE[i],
    updated_at: iso(-(i + 2) * DAY),
    updated_by: MOCK_PEOPLE[0],
  })),
  admins: [MOCK_PEOPLE[0], MOCK_PEOPLE[3]],
  promotion: { roles: ['controller', 'manager', 'admin'], changes: [] },
  logs: ['StartExecution', 'CreateControlVersion', 'Login', 'ExportExcel'].map((action, i) => ({
    email: MOCK_PEOPLE[i % MOCK_PEOPLE.length],
    action,
    action_start_time: iso(-(i + 1) * 17 * 60_000),
    duration_ms: 30 + i * 210,
    description: JSON.stringify({ app_name: 'HERMES', status: 'Submitted', control_id: MOCK_CONTROLS[0].control_id }),
  })),
};

const modelsState = () => ({
  models: consoleState.models.map((m) => ({ ...m })),
  default_model: consoleState.default_model,
});

const consoleRoutes: MockRoute[] = [
  {
    method: 'POST',
    path: /^\/admin\/models$/,
    handle: ({ body }) => {
      const { label = '', model_id = '' } = (body ?? {}) as { label?: string; model_id?: string };
      const key = label
        .toLowerCase()
        .replace(/[^a-z0-9._-]+/g, '-')
        .replace(/^[-._]+|[-._]+$/g, '');
      if (!key || !model_id || /\s/.test(model_id)) return fail(422, { code: 'model_invalid' });
      if (consoleState.models.some((m) => m.key === key || m.model_id === model_id))
        return fail(409, { code: 'model_exists' });
      consoleState.models.push({ key, label: label.trim(), model_id, builtin: false, configured: true, enabled: false });
      return reply(201, modelsState());
    },
  },
  {
    method: 'DELETE',
    path: /^\/admin\/models\/([^/]+)$/,
    handle: ({ params: [key] }) => {
      const i = consoleState.models.findIndex((m) => m.key === key);
      if (i < 0) return fail(404, { code: 'model_not_found' });
      if (consoleState.models[i].builtin) return fail(409, { code: 'model_builtin' });
      consoleState.models.splice(i, 1);
      return modelsState();
    },
  },
  { method: 'GET', path: /^\/admin\/overview$/, handle: () => consoleState },
  {
    method: 'PUT',
    path: /^\/admin\/promotion-roles$/,
    handle: ({ body }) => {
      const roles = ((body ?? {}) as { roles?: PromotionRole[] }).roles ?? [];
      if (!roles.includes('admin')) return fail(422, 'Un administrateur garde toujours le droit de promouvoir.');
      const change = { at: new Date().toISOString(), by: MOCK_PEOPLE[0], roles };
      consoleState.promotion = { roles, changes: [...(consoleState.promotion?.changes ?? []), change].slice(-20) };
      return consoleState.promotion;
    },
  },
  {
    method: 'GET',
    path: /^\/admin\/models\/available$/,
    handle: () => ({
      source: 'known',
      models: [
        { model_id: 'claude-haiku-4-5', label: 'Claude Haiku 4.5' },
        { model_id: 'claude-sonnet-4-6', label: 'Claude Sonnet 4.6' },
        { model_id: 'gemini-3.5-flash', label: 'Gemini 3.5 Flash' },
        { model_id: 'gemini-3.5-flash-lite', label: 'Gemini 3.5 Flash Lite' },
        { model_id: 'gpt-5.6-sol', label: 'GPT 5.6 Sol' },
      ],
    }),
  },
  {
    method: 'GET',
    path: /^\/admin\/gateway-health$/,
    handle: () => ({ mode: consoleState.llm_mode, ok: true, detail: null, latency_ms: 142 }),
  },
  {
    method: 'PUT',
    path: /^\/admin\/controls\/([^/]+)$/,
    handle: ({ params: [id], body }) => {
      const control = consoleState.controls.find((c) => c.control_id === id);
      if (!control) return fail(404, { code: 'control_not_found' });
      control.enabled = !!(body as { enabled?: boolean })?.enabled;
      return { ...control };
    },
  },
  {
    method: 'PUT',
    path: /^\/admin\/models$/,
    handle: ({ body }) => {
      const { enabled = [], default_model = '' } = (body ?? {}) as { enabled?: string[]; default_model?: string };
      const known = consoleState.models.map((m) => m.key);
      if (
        enabled.some((k) => !known.includes(k)) ||
        !known.includes(default_model) ||
        (enabled.length && !enabled.includes(default_model))
      )
        return fail(422, { code: 'models_invalid' });
      consoleState.models.forEach((m) => (m.enabled = enabled.includes(m.key)));
      consoleState.default_model = default_model;
      return modelsState();
    },
  },
];

export const adminMocks: MockRoute[] = [...sessionRoutes, ...profileRoutes, ...mlRoutes, ...consoleRoutes];
