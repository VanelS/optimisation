import { WizardControlDefinition, WizardSource, emptyDefinition } from '../models/controle.model';
import { toControlJson } from './control-serializer';
import { stepValidity } from './wizard-rules';

const xlsx = (alias: string, cols: string[]): WizardSource => ({
  alias,
  label: alias,
  mode: 'xlsx',
  fileName: 'JV3_Matisse_2026-05.xlsx',
  sheet: 'JV',
  cellRange: 'A4:H42',
  sql: null,
  columns: cols.map((name) => ({ name, type: 'texte' })),
  mapping: Object.fromEntries(cols.map((c) => [c, c.toLowerCase()])),
  sample: [],
  rowCount: 38,
});

function filled(): WizardControlDefinition {
  const def = emptyDefinition();
  def.naming = {
    name: '  JV3 position reconciliation ',
    code: 'JPR-001',
    controlId: 'jv3_position_reconciliation',
    description: 'Monthly check',
    family: 'reconciliation',
    criticality: 'high',
    frequency: 'quarterly',
    owner: 'Camille DURAND',
  };
  def.sources = [xlsx('jv', ['Pièce', 'Compte'])];
  def.logic = { businessSpec: 'Flag unmatched entries', sql: '', sqlRef: null, identityColumns: ['Pièce', 'gone'] };
  def.actions = [
    { id: 'a1', type: 'email', trigger: 'on_ko', config: { recipients: ' a@x.fr; b@x.fr ', subject: 'KO' } },
    { id: 'a2', type: 'pdf_report', trigger: 'always', config: { template_id: 'monthly_pack' } },
    { id: 'a3', type: 'webhook', trigger: 'on_ko', config: { url: 'https://hooks.example/x' } },
  ];
  def.scheduling = { active: true, dueOffsetDays: 3, dueInBusinessDays: true };
  return def;
}

describe('toControlJson', () => {
  const now = new Date('2026-12-09T15:10:00Z');

  it('keeps every wizard input: code, family, criticality, frequency, scheduling, action configs', () => {
    const def = filled();
    expect(stepValidity(def)).toEqual([true, true, true, true]);
    const json = toControlJson(def, now);
    expect(json.control_id).toBe('jv3_position_reconciliation');
    expect(json.label).toBe('JV3 position reconciliation');
    expect(json.created_at).toBe('2026-12-09T15:10:00.000Z');
    expect(json.section_code).toBe('JPR-001');
    expect(json.periodicity).toBe('quarterly');
    expect(json.risk_level).toBe('élevé');
    expect(json.procedure.family).toBe('reconciliation');
    expect(json.procedure.scheduling).toEqual({
      active: true,
      frequency: 'quarterly',
      due_offset_days: 3,
      due_in_business_days: true,
    });
    expect(json.procedure.actions).toEqual([
      { type: 'email', trigger: 'on_ko', recipients: 'a@x.fr; b@x.fr', subject: 'KO' },
      { type: 'pdf_report', trigger: 'always', template_id: 'monthly_pack' },
      { type: 'webhook', trigger: 'on_ko', url: 'https://hooks.example/x' },
    ]);
    expect(json.procedure.business_spec).toBe('Flag unmatched entries');
  });

  it('maps actions onto the ActionParams block the back end validates', () => {
    expect(toControlJson(filled(), now).action).toEqual({
      action: true,
      create_report: true,
      format: 'pdf',
      template_id: 'monthly_pack',
      send: true,
      send_target: 'a@x.fr; b@x.fr',
    });
    const none = filled();
    none.actions = [];
    expect(toControlJson(none, now).action).toEqual({
      action: false,
      create_report: false,
      format: null,
      template_id: null,
      send: false,
      send_target: null,
    });
  });

  it('builds sources, engine and identity columns', () => {
    const json = toControlJson(filled(), now);
    expect(json.data_ingestion.sources).toEqual({
      jv: { mode: 'xlsx', sheet: 'JV', cell_range: 'A4:H42', required: true },
    });
    expect(json.data_transformation).toEqual({ engine: 'none' });
    // stale identity column (no longer in any source) is dropped
    expect(json.process_control).toEqual({ identity_columns: ['Pièce'], default_status: 'ok', rules: [] });
    expect(json.procedure.source_details['jv']).toEqual({
      label: 'jv',
      file: 'JV3_Matisse_2026-05.xlsx',
      mapping: { Pièce: 'pièce', Compte: 'compte' },
    });
    expect(json.procedure.sql_query).toBeUndefined();
  });

  it('uses the SQL engine with the generated reference, and bdd sources keep their query', () => {
    const def = filled();
    def.sources.push({ ...xlsx('ref', ['Compte']), mode: 'bdd', sheet: null, cellRange: null, sql: 'SELECT * FROM comptes', fileName: 'ref.sqlite' });
    def.logic = { ...def.logic, sql: 'SELECT 1', sqlRef: 'jv3_position_reconciliation@v001' };
    const json = toControlJson(def, now);
    expect(json.data_transformation).toEqual({ engine: 'sql', sql_ref: 'jv3_position_reconciliation@v001' });
    expect(json.data_ingestion.sources['ref']).toEqual({
      mode: 'bdd',
      connection_ref: 'ref.sqlite',
      sql_ref: 'ref',
      required: true,
    });
    expect(json.procedure.source_details['ref'].query).toBe('SELECT * FROM comptes');
    expect(json.procedure.sql_query).toBe('SELECT 1');
  });

  it('only emits keys the back end accepts at the top level', () => {
    const allowed = new Set([
      'control_id', 'label', 'description', 'owner', 'created_at', 'manager', 'section_code', 'kure_status',
      'procedure', 'periodicity', 'risk_level', 'planning', 'data_ingestion', 'data_transformation',
      'process_control', 'action',
    ]);
    expect(Object.keys(toControlJson(filled(), now)).filter((k) => !allowed.has(k))).toEqual([]);
  });
});
