import { RiskLevel } from '../../core/models';
import { Criticality, Frequency, WizardControlDefinition, WizardSource } from '../models/controle.model';
import { identityCandidates } from './wizard-rules';

const RISK: Record<Criticality, RiskLevel> = { low: 'bas', medium: 'moyen', high: 'élevé', critical: 'critique' };

type SourceJson =
  | { mode: 'xlsx'; sheet: string | null; cell_range: string | null; required: true }
  | { mode: 'bdd'; connection_ref: string; sql_ref: string; required: true };

/** Body of `definition` for POST /api/controls (validated by the back end's ControlParams, extra keys forbidden). */
export type ControlJson = {
  control_id: string;
  label: string;
  description: string;
  owner: string;
  created_at: string;
  section_code: string;
  periodicity: Frequency;
  risk_level: RiskLevel;
  /** Free-form block: wizard inputs that have no dedicated field in ControlParams. */
  procedure: {
    family: string;
    scheduling: { active: boolean; frequency: Frequency; due_offset_days: number; due_in_business_days: boolean };
    actions: Record<string, string>[];
    business_spec?: string;
    sql_query?: string;
    source_details: Record<string, { label: string; file: string; mapping: Record<string, string>; query?: string }>;
  };
  data_ingestion: { sources: Record<string, SourceJson> };
  data_transformation: { engine: 'sql'; sql_ref: string } | { engine: 'none' };
  process_control: { identity_columns: string[]; default_status: 'ok'; rules: [] };
  action: {
    action: boolean;
    create_report: boolean;
    format: 'pdf' | null;
    template_id: string | null;
    send: boolean;
    send_target: string | null;
  };
};

function sourceJson(s: WizardSource): SourceJson {
  // A database source has no registered query on the back end yet: the alias names it, the SQL is kept in procedure.
  return s.mode === 'xlsx'
    ? { mode: 'xlsx', sheet: s.sheet, cell_range: s.cellRange, required: true }
    : { mode: 'bdd', connection_ref: s.fileName, sql_ref: s.alias, required: true };
}

/** Wizard state → control document. Call only when every step is valid. */
export function toControlJson(def: WizardControlDefinition, now: Date = new Date()): ControlJson {
  const n = def.naming;
  const frequency = n.frequency as Frequency;
  const pdf = def.actions.find((a) => a.type === 'pdf_report');
  const emails = def.actions.filter((a) => a.type === 'email').map((a) => a.config['recipients']?.trim() ?? '');
  const columns = identityCandidates(def.sources);
  const spec = def.logic.businessSpec.trim();
  const sql = def.logic.sql.trim();

  return {
    control_id: n.controlId,
    label: n.name.trim(),
    description: n.description.trim(),
    owner: n.owner.trim(),
    created_at: now.toISOString(),
    section_code: n.code,
    periodicity: frequency,
    risk_level: RISK[n.criticality as Criticality],
    procedure: {
      family: n.family,
      scheduling: {
        active: def.scheduling.active,
        frequency,
        due_offset_days: def.scheduling.dueOffsetDays,
        due_in_business_days: def.scheduling.dueInBusinessDays,
      },
      actions: def.actions.map((a) => ({
        type: a.type,
        trigger: a.trigger,
        ...Object.fromEntries(Object.entries(a.config).map(([k, v]) => [k, v.trim()])),
      })),
      ...(spec ? { business_spec: spec } : {}),
      ...(sql && def.logic.sqlRef ? { sql_query: sql } : {}),
      source_details: Object.fromEntries(
        def.sources.map((s) => [
          s.alias,
          { label: s.label, file: s.fileName, mapping: s.mapping, ...(s.sql ? { query: s.sql } : {}) },
        ]),
      ),
    },
    data_ingestion: { sources: Object.fromEntries(def.sources.map((s) => [s.alias, sourceJson(s)])) },
    data_transformation: def.logic.sqlRef ? { engine: 'sql', sql_ref: def.logic.sqlRef } : { engine: 'none' },
    process_control: {
      identity_columns: def.logic.identityColumns.filter((c) => columns.includes(c)),
      default_status: 'ok',
      rules: [],
    },
    action: {
      action: def.actions.length > 0,
      create_report: !!pdf,
      format: pdf ? 'pdf' : null,
      template_id: pdf?.config['template_id']?.trim() || null,
      send: emails.length > 0,
      send_target: emails.length ? emails.join(', ') : null,
    },
  };
}
