import { Dataset } from '../../loader/models/sources.model';
import { emptyDefinition } from '../models/controle.model';
import {
  actionErrors,
  identityCandidates,
  isWizardDraft,
  logicErrors,
  namingErrors,
  sourceAlias,
  stepValidity,
  suggestCode,
  suggestControlId,
  toWizardSources,
  shouldSyncSources,
} from './wizard-rules';

describe('wizard rules', () => {
  it('requires the naming fields and checks code / id formats', () => {
    const n = emptyDefinition().naming;
    expect(namingErrors(n)).toEqual({
      name: 'required',
      code: 'required',
      controlId: 'required',
      family: 'required',
      criticality: 'required',
      frequency: 'required',
      owner: 'required',
    });
    const ok = {
      ...n,
      name: 'X',
      code: 'UC-012',
      controlId: 'section_parameterization',
      family: 'referential' as const,
      criticality: 'low' as const,
      frequency: 'monthly' as const,
      owner: 'Léa BERNARD',
    };
    expect(namingErrors(ok)).toEqual({});
    expect(namingErrors({ ...ok, code: 'uc-012' }).code).toBe('pattern');
    expect(namingErrors({ ...ok, code: 'U-012' }).code).toBe('pattern');
    expect(namingErrors({ ...ok, controlId: '1abc' }).controlId).toBe('pattern');
    expect(namingErrors({ ...ok, controlId: 'a-b' }).controlId).toBe('pattern');
    expect(namingErrors({ ...ok, controlId: 'a'.repeat(65) }).controlId).toBe('maxlength');
    expect(namingErrors({ ...ok, description: 'x'.repeat(501) }).description).toBe('maxlength');
  });

  it('suggests a code and an identifier from the name', () => {
    expect(suggestCode('JV3 position reconciliation')).toBe('JPR-001');
    expect(suggestCode('Réconciliation')).toBe('RE-001');
    expect(suggestCode('a b c d e f g h')).toBe('ABCDEF-001');
    expect(suggestCode('')).toBe('');
    expect(suggestCode('42')).toBe('');
    expect(suggestControlId('Réconciliation JV3 — positions!')).toBe('reconciliation_jv3_positions');
    expect(suggestControlId('012 sections')).toBe('c_012_sections');
    expect(suggestControlId('   ')).toBe('');
    for (const name of ['JV3 position reconciliation', 'Contrôle 012 — Paramétrage']) {
      expect(namingErrors({ ...emptyDefinition().naming, code: suggestCode(name) }).code).toBeUndefined();
      expect(namingErrors({ ...emptyDefinition().naming, controlId: suggestControlId(name) }).controlId).toBeUndefined();
    }
  });

  it('turns datasets into sources with unique back-end aliases', () => {
    const ds = (name: string): Dataset => ({
      id: name,
      kind: 'excel',
      name,
      fileName: 'f.xlsx',
      workbookId: null,
      databaseId: null,
      sheet: 'S',
      range: 'A1:B3',
      sql: null,
      cols: [{ name: 'Section', type: 'texte' }, { name: 'control_status', type: 'texte' }],
      mapping: {},
      rows: [['a', 'b'], ['c', 'd']],
      rowCount: 2,
      descriptorId: null,
    });
    const sources = toWizardSources([ds('Book managers'), ds('book managers'), ds('***')]);
    expect(sources.map((s) => s.alias)).toEqual(['book_managers', 'book_managers_2', 'source']);
    expect(sources[0].mode).toBe('xlsx');
    expect(identityCandidates(sources)).toEqual(['Section']);
    expect(sourceAlias('-FX rates-')).toBe('fx_rates');
  });

  it('needs generated SQL for several sources and at least one identity column', () => {
    const def = emptyDefinition();
    def.sources = toWizardSources([]);
    expect(logicErrors(def)).toEqual(['identity_required']);
    def.sources = [{ alias: 'a' }, { alias: 'b' }] as typeof def.sources;
    expect(logicErrors(def)).toEqual(['sql_required', 'identity_required']);
    def.logic = { ...def.logic, sqlRef: 'x@v001', identityColumns: ['k'] };
    expect(logicErrors(def)).toEqual([]);
  });

  it('validates action configs from the field table', () => {
    expect(actionErrors({ id: '1', type: 'email', trigger: 'on_ko', config: { recipients: '' } })).toEqual({
      recipients: 'required',
    });
    expect(actionErrors({ id: '1', type: 'email', trigger: 'on_ko', config: { recipients: 'a@x.fr, nope' } })).toEqual({
      recipients: 'pattern',
    });
    expect(actionErrors({ id: '1', type: 'email', trigger: 'on_ko', config: { recipients: 'a@x.fr; b@y.com' } })).toEqual({});
    expect(actionErrors({ id: '1', type: 'webhook', trigger: 'on_ko', config: { url: 'http://x.fr' } })).toEqual({
      url: 'pattern',
    });
    expect(actionErrors({ id: '1', type: 'ticket', trigger: 'always', config: { queue: 'FIN', priority: 'medium' } })).toEqual({});
  });

  it('derives step validity once', () => {
    const def = emptyDefinition();
    expect(stepValidity(def)).toEqual([false, false, false, true]);
    def.scheduling = { active: true, dueOffsetDays: 40, dueInBusinessDays: false };
    expect(stepValidity(def)[3]).toBe(false);
  });

  it('accepts only well-formed drafts', () => {
    expect(isWizardDraft({ currentStep: 1, definition: emptyDefinition() })).toBe(true);
    expect(isWizardDraft({ currentStep: 4, definition: emptyDefinition() })).toBe(false);
    expect(isWizardDraft({ currentStep: 0 })).toBe(false);
    expect(isWizardDraft(null)).toBe(false);
    const bad = emptyDefinition();
    expect(isWizardDraft({ currentStep: 0, definition: { ...bad, naming: { ...bad.naming, family: 'x' } } })).toBe(false);
    expect(isWizardDraft({ currentStep: 0, definition: { ...bad, actions: [{ id: 'a', type: 'fax', trigger: 'on_ko', config: {} }] } })).toBe(false);
    expect(isWizardDraft({ currentStep: 0, definition: { ...bad, logic: { ...bad.logic, identityColumns: [1] } } })).toBe(false);
  });
});

describe('shouldSyncSources', () => {
  it('leaves restored wizard sources alone while no dataset was ever loaded', () => {
    expect(shouldSyncSources(0, false)).toBe(false);
  });
  it('syncs when datasets exist, and when the last dataset is removed', () => {
    expect(shouldSyncSources(2, false)).toBe(true);
    expect(shouldSyncSources(0, true)).toBe(true);
  });
});
