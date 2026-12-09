import { ControlSummary, RiskLevel } from '../models';
import { MOCK_CONTROLS, MOCK_TODAY } from './fixtures';
import { MockRoute, fail, reply } from './mock-types';

/** Mock routes owned by the wizard area: POST /controls (create) and POST /ai/sql-gen. */

const IDENTIFIER = /^[a-z0-9][a-z0-9_-]{0,63}$/;
const TOP_LEVEL = new Set([
  'control_id', 'label', 'description', 'owner', 'created_at', 'manager', 'section_code', 'kure_status',
  'procedure', 'periodicity', 'risk_level', 'planning', 'data_ingestion', 'data_transformation',
  'process_control', 'action',
]);
const PERIODICITIES = ['monthly', 'quarterly', 'semi-annual', 'annual'];
const RISKS: RiskLevel[] = ['bas', 'moyen', 'élevé', 'critique'];

type Obj = Record<string, unknown>;
const isObj = (x: unknown): x is Obj => typeof x === 'object' && x !== null && !Array.isArray(x);

/** The subset of ControlParams checks that a wizard bug could break (422 detail, like the back end). */
function validateDefinition(def: Obj): string | null {
  const extra = Object.keys(def).filter((k) => !TOP_LEVEL.has(k));
  if (extra.length) return `${extra[0]} : Extra inputs are not permitted`;
  if (typeof def['label'] !== 'string' || !def['label'].trim()) return 'label : String should have at least 1 character';
  if (def['periodicity'] != null && !PERIODICITIES.includes(def['periodicity'] as string)) return 'periodicity : invalid value';
  if (def['risk_level'] != null && !RISKS.includes(def['risk_level'] as RiskLevel)) return 'risk_level : invalid value';
  const ingestion = def['data_ingestion'];
  const sources = isObj(ingestion) && isObj(ingestion['sources']) ? ingestion['sources'] : null;
  if (!sources || !Object.keys(sources).length) return 'data_ingestion.sources : au moins une source est requise';
  for (const [name, s] of Object.entries(sources)) {
    if (!IDENTIFIER.test(name) || !isObj(s)) return `data_ingestion.sources.${name} : identifiant invalide`;
    if (s['mode'] === 'xlsx' && (!s['sheet'] || !s['cell_range'])) return `une source xlsx exige sheet et cell_range (${name})`;
    if (s['mode'] === 'bdd' && (!s['connection_ref'] || !s['sql_ref'])) return 'une source bdd exige connection_ref et sql_ref';
  }
  const tr = def['data_transformation'];
  if (!isObj(tr)) return 'data_transformation : champ requis';
  if (tr['engine'] === 'sql' && !tr['sql_ref']) return "engine='sql' exige sql_ref";
  if (tr['engine'] === 'none' && Object.keys(sources).length > 1) {
    return "engine='none' est refusé avec plusieurs sources : sans transformation, il n'y a pas de règle pour décider quoi faire de la seconde.";
  }
  if (!isObj(def['process_control'])) return 'process_control : champ requis';
  const action = def['action'];
  if (isObj(action) && action['create_report'] && (!action['action'] || !action['format'] || !action['template_id'])) {
    return 'create_report=true exige action=true, format et template_id';
  }
  return null;
}

function createControl(body: unknown) {
  if (!isObj(body) || typeof body['control_id'] !== 'string' || !isObj(body['definition'])) {
    return fail(422, [{ loc: ['body'], msg: 'control_id et definition sont requis', type: 'missing' }]);
  }
  const id = body['control_id'];
  const def = body['definition'];
  if (!IDENTIFIER.test(id)) {
    return fail(422, `control_id invalide : '${id}'. Attendu : minuscules, chiffres, tiret ou souligné, 1 à 64 caractères.`);
  }
  if (MOCK_CONTROLS.some((c) => c.control_id === id)) return fail(409, `${id} existe déjà : passer par POST /versions.`);
  const error = validateDefinition(def);
  if (error) return fail(422, error);

  const sources = (def['data_ingestion'] as { sources: Record<string, Obj> }).sources;
  const summary: ControlSummary = {
    control_id: id,
    label: def['label'] as string,
    champion: 'v001',
    versions: ['v001'],
    source_names: Object.keys(sources),
    optional_source_names: [],
    last_execution: null,
    manager: null,
    section_code: (def['section_code'] as string | undefined) ?? null,
    kure_status: null,
    periodicity: (def['periodicity'] as string | undefined) ?? null,
    source_modes: Object.fromEntries(Object.entries(sources).map(([k, s]) => [k, String(s['mode'] ?? 'xlsx')])),
    source_sheets: Object.fromEntries(Object.entries(sources).map(([k, s]) => [k, (s['sheet'] as string | null) ?? null])),
    risk_level: (def['risk_level'] as RiskLevel | undefined) ?? null,
    planning: null,
    description: def['description'] ?? '',
    owner: def['owner'] ?? '',
    created_at: def['created_at'] ?? MOCK_TODAY.toISOString(),
  };
  MOCK_CONTROLS.push(summary);
  return reply(201, { control_id: id, version: 'v001', is_champion: true });
}

interface SourceMeta {
  alias: string;
  columns: { name: string; type?: string }[];
}

/** A plausible SQLite query from the spec words and the sources' columns (stands in for the LLM). */
function generateSql(spec: string, sources: SourceMeta[], identity: string[]): string {
  const q = (name: string) => (/^[a-z_][a-z0-9_]*$/.test(name) ? name : `"${name.replace(/"/g, '""')}"`);
  const [main, ...others] = sources;
  const keys = identity.length ? identity : main.columns.slice(0, 1).map((c) => c.name);
  const lines = [`-- ${spec.replace(/\s+/g, ' ').slice(0, 160)}`, `-- Sources: ${sources.map((s) => s.alias).join(', ')}`];
  const picked = main.columns.slice(0, 8).map((c) => `       m.${q(c.name)}`);
  const joins: string[] = [];
  const checks: string[] = [];
  others.forEach((o, i) => {
    const alias = `s${i + 1}`;
    const common = o.columns.find((c) => main.columns.some((m) => m.name.toLowerCase() === c.name.toLowerCase()));
    const key = common?.name ?? o.columns[0]?.name;
    if (!key) return;
    joins.push(`LEFT JOIN ${q(o.alias)} AS ${alias}\n       ON ${alias}.${q(key)} = m.${q(common ? key : keys[0])}`);
    picked.push(`       CASE WHEN ${alias}.${q(key)} IS NULL THEN 'missing in ${o.alias}' END AS gap_${o.alias}`);
    checks.push(`${alias}.${q(key)} IS NULL`);
  });
  const numeric = main.columns.find((c) => c.type === 'float' || c.type === 'int');
  if (/[ée]cart|gap|differen|threshold|seuil|mismatch/i.test(spec) && numeric) checks.push(`ABS(m.${q(numeric.name)}) > 0.01`);
  if (/missing|manquant|vide|empty|blank/i.test(spec)) {
    main.columns.slice(1, 3).forEach((c) => checks.push(`COALESCE(TRIM(m.${q(c.name)}), '') = ''`));
  }
  return [
    ...lines,
    'SELECT ' + picked.join(',\n').trimStart(),
    `FROM   ${q(main.alias)} AS m`,
    ...joins,
    ...(checks.length ? [`WHERE  ${checks.join('\n   OR  ')}`] : []),
    `ORDER BY ${keys.map((k) => `m.${q(k)}`).join(', ')};`,
  ].join('\n');
}

let sqlSeq = 0;

export const wizardMocks: MockRoute[] = [
  { method: 'POST', path: /^\/controls$/, handle: ({ body }) => createControl(body) },
  {
    method: 'POST',
    path: /^\/ai\/sql-gen$/,
    handle: ({ body }) => {
      const b = isObj(body) ? body : {};
      const spec = typeof b['business_spec'] === 'string' ? b['business_spec'] : '';
      const sources = Array.isArray(b['sources']) ? (b['sources'] as SourceMeta[]) : [];
      if (spec.trim().length < 10) {
        return fail(422, [{ loc: ['body', 'business_spec'], msg: 'String should have at least 10 characters', type: 'string_too_short' }]);
      }
      if (!sources.length || !sources.every((s) => isObj(s) && Array.isArray(s.columns))) {
        return fail(422, [{ loc: ['body', 'sources'], msg: 'List should have at least 1 item after validation', type: 'too_short' }]);
      }
      const controlId = typeof b['control_id'] === 'string' && b['control_id'] ? b['control_id'] : 'control';
      const identity = Array.isArray(b['identity_columns']) ? (b['identity_columns'] as string[]) : [];
      sqlSeq++;
      return reply(201, {
        id: `00000000-0000-4000-8000-${String(sqlSeq).padStart(12, '0')}`,
        sql_query: generateSql(spec, sources, identity),
        sql_ref: `${controlId.toLowerCase().replace(/[^a-z0-9]+/g, '_')}@v001`,
        is_stub: true,
        generated_at: new Date().toISOString(),
      });
    },
  },
];
