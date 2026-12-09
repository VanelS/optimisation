import { Dataset } from '../../loader/models/sources.model';
import {
  ACTION_FIELDS,
  ACTION_TYPES,
  CRITICALITIES,
  FAMILIES,
  FREQUENCIES,
  StepNaming,
  WIZARD_STEPS,
  WizardAction,
  WizardControlDefinition,
  WizardDraft,
  WizardScheduling,
  WizardSource,
} from '../models/controle.model';

/** Single source of truth for wizard validation: the steps display these errors, the service derives validity. */

export const CODE_PATTERN = /^[A-Z]{2,6}-[A-Z0-9]{3,10}$/;
export const CONTROL_ID_PATTERN = /^[a-z][a-z0-9_]*$/;
export const NAME_MAX = 200;
export const DESCRIPTION_MAX = 500;
export const CONTROL_ID_MAX = 64;
export const SPEC_MIN = 10;
/** Columns set by Hermes itself (config_control.RESERVED_COLUMNS): never identity columns. */
export const RESERVED_COLUMNS: readonly string[] = [
  '_source_name',
  '_source_sheet',
  '_source_row',
  '_source_rows',
  'identity_key',
  'control_status',
  'control_rule',
  'control_detail',
];

export type FieldError = 'required' | 'pattern' | 'maxlength';
export type NamingErrors = Partial<Record<keyof StepNaming, FieldError>>;
export type LogicError = 'sql_required' | 'identity_required';

const REQUIRED_NAMING: readonly (keyof StepNaming)[] = [
  'name',
  'code',
  'controlId',
  'family',
  'criticality',
  'frequency',
  'owner',
];

export function namingErrors(n: StepNaming): NamingErrors {
  const e: NamingErrors = {};
  for (const k of REQUIRED_NAMING) if (!n[k].trim()) e[k] = 'required';
  if (n.name.length > NAME_MAX) e.name = 'maxlength';
  if (!e.code && !CODE_PATTERN.test(n.code)) e.code = 'pattern';
  if (!e.controlId && !CONTROL_ID_PATTERN.test(n.controlId)) e.controlId = 'pattern';
  if (n.controlId.length > CONTROL_ID_MAX) e.controlId = 'maxlength';
  if (n.description.length > DESCRIPTION_MAX) e.description = 'maxlength';
  return e;
}

const deaccent = (s: string) => s.normalize('NFD').replace(/[̀-ͯ]/g, '');

/** 'JV3 position reconciliation' → 'JPR-001' (word initials, 2–6 letters). */
export function suggestCode(name: string): string {
  const words = deaccent(name).toUpperCase().split(/[^A-Z0-9]+/).filter(Boolean);
  const letters = words.map((w) => w.replace(/[^A-Z]/g, ''));
  let prefix = letters.map((w) => w[0] ?? '').join('').slice(0, 6);
  if (prefix.length < 2) prefix = letters.join('').slice(0, 2);
  return prefix.length >= 2 ? `${prefix}-001` : '';
}

/** 'Réconciliation JV3 — positions' → 'reconciliation_jv3_positions'. */
export function suggestControlId(name: string): string {
  let id = deaccent(name).toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '');
  if (/^\d/.test(id)) id = `c_${id}`;
  return id.slice(0, CONTROL_ID_MAX).replace(/_+$/, '');
}

/** Back-end source key: ^[a-z0-9][a-z0-9_-]{0,63}$. */
export function sourceAlias(label: string): string {
  const slug = deaccent(label).toLowerCase().replace(/[^a-z0-9_-]+/g, '_').replace(/^[_-]+|[_-]+$/g, '');
  return slug.slice(0, 64) || 'source';
}

/** Validated loader datasets → wizard sources, with unique aliases. */
export function toWizardSources(datasets: readonly Dataset[]): WizardSource[] {
  const used = new Set<string>();
  return datasets.map((d) => {
    const base = sourceAlias(d.name);
    let alias = base;
    for (let n = 2; used.has(alias); n++) alias = `${base.slice(0, 60)}_${n}`;
    used.add(alias);
    return {
      alias,
      label: d.name,
      mode: d.kind === 'excel' ? 'xlsx' : 'bdd',
      fileName: d.fileName,
      sheet: d.sheet,
      cellRange: d.range,
      sql: d.sql,
      columns: d.cols,
      mapping: d.mapping,
      sample: d.rows.slice(0, 5),
      rowCount: d.rowCount,
    };
  });
}

/** Column names usable as identity columns, in source order, without duplicates or reserved names. */
export function identityCandidates(sources: readonly WizardSource[]): string[] {
  const names = sources.flatMap((s) => s.columns.map((c) => c.name));
  return [...new Set(names)].filter((n) => !RESERVED_COLUMNS.includes(n));
}

export function logicErrors(def: WizardControlDefinition): LogicError[] {
  const out: LogicError[] = [];
  // engine 'none' reads a single source as is; several sources need a registered SQL query.
  if (def.sources.length > 1 && !def.logic.sqlRef) out.push('sql_required');
  if (!def.logic.identityColumns.length) out.push('identity_required');
  return out;
}

export function actionErrors(a: WizardAction): Record<string, FieldError> {
  const out: Record<string, FieldError> = {};
  for (const f of ACTION_FIELDS[a.type]) {
    const v = (a.config[f.key] ?? '').trim();
    if (f.required && !v) out[f.key] = 'required';
    else if (v && f.pattern && !f.pattern.test(v)) out[f.key] = 'pattern';
  }
  return out;
}

export function schedulingValid(s: WizardScheduling): boolean {
  return !s.active || (Number.isInteger(s.dueOffsetDays) && s.dueOffsetDays >= 0 && s.dueOffsetDays <= 31);
}

export function stepValidity(def: WizardControlDefinition): boolean[] {
  return [
    Object.keys(namingErrors(def.naming)).length === 0,
    def.sources.length > 0,
    logicErrors(def).length === 0,
    def.actions.every((a) => Object.keys(actionErrors(a)).length === 0) && schedulingValid(def.scheduling),
  ];
}

// ---------- Draft shape check ----------
const isObj = (x: unknown): x is Record<string, unknown> => typeof x === 'object' && x !== null && !Array.isArray(x);
const isStr = (x: unknown): x is string => typeof x === 'string';
const isStrOrNull = (x: unknown) => x === null || isStr(x);
const allStr = (o: unknown, keys: readonly string[]) => isObj(o) && keys.every((k) => isStr(o[k]));
const oneOf = (v: unknown, values: readonly string[]) => v === '' || values.includes(v as string);

function isNaming(n: unknown): boolean {
  return (
    allStr(n, ['name', 'code', 'controlId', 'description', 'family', 'criticality', 'frequency', 'owner']) &&
    isObj(n) &&
    oneOf(n['family'], FAMILIES) &&
    oneOf(n['criticality'], CRITICALITIES) &&
    oneOf(n['frequency'], FREQUENCIES)
  );
}

function isSource(s: unknown): boolean {
  return (
    isObj(s) &&
    allStr(s, ['alias', 'label', 'fileName']) &&
    (s['mode'] === 'xlsx' || s['mode'] === 'bdd') &&
    ['sheet', 'cellRange', 'sql'].every((k) => isStrOrNull(s[k])) &&
    Array.isArray(s['columns']) &&
    s['columns'].every((c: unknown) => isObj(c) && isStr(c['name'])) &&
    isObj(s['mapping']) &&
    Array.isArray(s['sample']) &&
    typeof s['rowCount'] === 'number'
  );
}

function isAction(a: unknown): boolean {
  return (
    isObj(a) &&
    isStr(a['id']) &&
    ACTION_TYPES.includes(a['type'] as WizardAction['type']) &&
    (a['trigger'] === 'on_ko' || a['trigger'] === 'always') &&
    isObj(a['config']) &&
    Object.values(a['config']).every(isStr)
  );
}

export function isWizardDraft(x: unknown): x is WizardDraft {
  if (!isObj(x) || !Number.isInteger(x['currentStep'])) return false;
  const step = x['currentStep'] as number;
  const d = x['definition'];
  if (step < 0 || step >= WIZARD_STEPS || !isObj(d)) return false;
  const logic = d['logic'];
  const sched = d['scheduling'];
  return (
    isNaming(d['naming']) &&
    Array.isArray(d['sources']) &&
    d['sources'].every(isSource) &&
    isObj(logic) &&
    allStr(logic, ['businessSpec', 'sql']) &&
    isStrOrNull(logic['sqlRef']) &&
    Array.isArray(logic['identityColumns']) &&
    logic['identityColumns'].every(isStr) &&
    Array.isArray(d['actions']) &&
    d['actions'].every(isAction) &&
    isObj(sched) &&
    typeof sched['active'] === 'boolean' &&
    typeof sched['dueOffsetDays'] === 'number' &&
    typeof sched['dueInBusinessDays'] === 'boolean'
  );
}

/**
 * Datasets drive the wizard sources, except before any dataset was loaded: then the wizard keeps
 * what it has (e.g. a resumed draft), so an empty store cannot wipe sources and identity columns.
 */
export function shouldSyncSources(datasetCount: number, hadDatasets: boolean): boolean {
  return datasetCount > 0 || hadDatasets;
}
