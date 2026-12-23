import { ExecutionDetail } from '../../../core/models';
import {
  AnomalyOrigin,
  blockingOrigins,
  causesByFile,
  hasOrigins,
  originText,
  originsByFile,
  originsView,
  reviewOrigins,
  ruleOrigins,
  splitCauses,
  withoutCause,
} from './anomaly-origins';

const ORIGINS = {
  version: 1,
  columns: {
    PCI_Classification: {
      n_rows: 142,
      origins: [
        {
          code: 'key_absent',
          source: 'accounts',
          source_column: 'Code',
          key_column: 'PCI',
          n_rows: 120,
          n_values: 12,
          values: [
            { value: '60512000', n_rows: 100 },
            { value: '70611000', n_rows: 15 },
          ],
        },
        {
          code: 'processing_rule',
          rule: 'pci_566',
          source: 'mapping_pci_exception',
          source_column: 'PCI_Classification',
          key_column: 'PCI',
          n_rows: 22,
          n_values: 1,
          values: [{ value: '56600000', n_rows: 22 }],
        },
      ],
    },
    Account_Typology: {
      n_rows: 40,
      origins: [
        {
          code: 'business_value',
          source: 'accounts',
          source_column: 'Accounts type',
          key_column: 'PCI',
          n_rows: 40,
          n_values: 1,
          values: [{ value: '60110000', n_rows: 40, found: 'TECHNIQUE' }],
        },
      ],
    },
    Entry_Type: {
      n_rows: 3,
      origins: [{ code: 'key_format', source: 'mapping_app_passage', source_column: 'Accounting_Application', key_column: 'Accounting_Application', n_rows: 3, n_values: 1, values: [{ value: 'sap', n_rows: 3 }] }],
    },
  },
};

const SOURCES = { accounts: 'inputs/2026-12/Comptes_2026-12.xlsx', entries_od: 'C:\\depot\\OD_decembre.csv' };

const run = (status: string, transform_metrics: Record<string, unknown> | null, sources: Record<string, string> = SOURCES): ExecutionDetail =>
  ({ run_id: 'R1', control_id: 'od_data_generation', status, transform_metrics, sources }) as unknown as ExecutionDetail;

const odRun = run('succeeded', { control_counts: { pci: 142 }, anomaly_origins: ORIGINS });
const haltedFused = run('halted', {
  fusion: { phase: 'enrichment' },
  enrichment: { status_counts: { ko: 142 }, n_rows: 4982, transform_metrics: { anomaly_origins: ORIGINS } },
});

describe('ruleOrigins', () => {
  it('reads the origins of an OD run launched on its own', () => {
    const [absent, byRule] = ruleOrigins(odRun, ['PCI_Classification']);

    expect(absent).toEqual({
      column: 'PCI_Classification',
      code: 'key_absent',
      rule: null,
      source: 'accounts',
      file: 'Comptes_2026-12.xlsx',
      sourceColumn: 'Code',
      keyColumn: 'PCI',
      rows: 120,
      valueCount: 12,
      values: [
        { value: '60512000', rows: 100, found: null },
        { value: '70611000', rows: 15, found: null },
      ],
      more: 10,
      owner: 'business',
    });
    expect([byRule.code, byRule.rule, byRule.file, byRule.more]).toEqual(['processing_rule', 'pci_566', null, 0]);
  });

  it('reads the origins of a halted fused run in the metrics of its enrichment', () => {
    expect(ruleOrigins(haltedFused, ['PCI_Classification']).map((origin) => origin.code)).toEqual(['key_absent', 'processing_rule']);
    expect(hasOrigins(haltedFused)).toBe(true);
  });

  it('shows no enrichment origin once a fused run has reached its categorization', () => {
    const resumed = run('succeeded', {
      fusion: { phase: 'categorization' },
      enrichment: { status_counts: { ko: 142 }, transform_metrics: { anomaly_origins: ORIGINS } },
    });

    expect(ruleOrigins(resumed, ['PCI_Classification'])).toEqual([]);
    expect(hasOrigins(resumed)).toBe(false);
  });

  it('gives nothing for a run without origins, or a rule whose columns have none', () => {
    expect(ruleOrigins(run('succeeded', { control_counts: {} }), ['PCI_Classification'])).toEqual([]);
    expect(ruleOrigins(run('succeeded', null), ['PCI_Classification'])).toEqual([]);
    expect(ruleOrigins(null, ['PCI_Classification'])).toEqual([]);
    expect(ruleOrigins(odRun, undefined)).toEqual([]);
    expect(ruleOrigins(odRun, ['Custom_Column'])).toEqual([]);
    expect(ruleOrigins(run('succeeded', { anomaly_origins: { columns: { X: { origins: 'broken' } } } }), ['X'])).toEqual([]);
    expect(hasOrigins(run('succeeded', { anomaly_origins: { version: 1, columns: {} } }))).toBe(false);
    expect(hasOrigins(odRun)).toBe(true);
  });

  it('joins the origins of every column a rule tests, biggest first', () => {
    const origins = ruleOrigins(odRun, ['Account_Typology', 'PCI_Classification', 'PCI_Classification']);

    expect(origins.map((origin) => [origin.column, origin.rows])).toEqual([
      ['PCI_Classification', 120],
      ['Account_Typology', 40],
      ['PCI_Classification', 22],
    ]);
    expect(origins[1].values).toEqual([{ value: '60110000', rows: 40, found: 'TECHNIQUE' }]);
  });

  it('names the file dropped for the source, whatever the path separators', () => {
    const absentKey = { ...ORIGINS.columns.Entry_Type.origins[0], code: 'key_empty', source: 'entries_od' };
    const exec = run('succeeded', { anomaly_origins: { columns: { Entry_Type: { origins: [absentKey] } } } });

    expect(ruleOrigins(exec, ['Entry_Type'])[0].file).toBe('OD_decembre.csv');
  });

  it('says who acts: the team on the gaps of the processing, nobody on a finding, the business on its files', () => {
    const format = ORIGINS.columns.Entry_Type.origins[0];
    const origins = ['unexplained', 'validator_empty', 'same_operator', 'value_empty'].map((code) => ({ ...format, code }));
    const exec = run('succeeded', { anomaly_origins: { columns: { Entry_Type: { origins: [format, ...origins] } } } });

    expect(ruleOrigins(exec, ['Entry_Type']).map((origin) => origin.owner)).toEqual(['team', 'team', 'check', 'check', 'business']);
    expect(ruleOrigins(odRun, ['Account_Typology'])[0].owner).toBe('check');
    expect(ruleOrigins(odRun, ['PCI_Classification']).map((origin) => origin.owner)).toEqual(['business', 'business']);
  });
});

describe('originsByFile', () => {
  const rules = [
    { rule_name: 'pci_manquant', columns: ['PCI_Classification', 'Account_Typology'] },
    { rule_name: 'pci_bis', columns: ['PCI_Classification'] },
    { rule_name: 'type_entree_manquant', columns: ['Entry_Type'] },
    { rule_name: 'departement_manquant', columns: ['Department'] },
  ];

  it('groups the causes of the KO checks by file, biggest first, each cause once with the checks it explains', () => {
    const files = originsByFile(odRun, rules);

    expect(files.map((group) => [group.source, group.file])).toEqual([
      ['accounts', 'Comptes_2026-12.xlsx'],
      ['mapping_pci_exception', null],
      ['mapping_app_passage', null],
    ]);
    expect(files[0].origins.map((origin) => [origin.code, origin.rows, origin.checks])).toEqual([
      ['key_absent', 120, ['pci_manquant', 'pci_bis']],
      ['business_value', 40, ['pci_manquant']],
    ]);
    expect(files[1].origins.map((origin) => origin.checks)).toEqual([['pci_manquant', 'pci_bis']]);
    expect(files[2].origins.map((origin) => origin.checks)).toEqual([['type_entree_manquant']]);
  });

  it('has nothing to group when the run says no origin, or once a fused run is past its enrichment', () => {
    expect(originsByFile(run('succeeded', { control_counts: {} }), rules)).toEqual([]);
    expect(originsByFile(run('running', { fusion: { phase: 'categorization' }, enrichment: { transform_metrics: { anomaly_origins: ORIGINS } } }), rules)).toEqual([]);
    expect(originsByFile(haltedFused, rules).length).toBe(3);
  });
});

describe('originText', () => {
  const [absent, byRule] = ruleOrigins(odRun, ['PCI_Classification']);

  it('gives the translation keys of a cause, with what its sentences name', () => {
    expect(originText(absent)).toEqual({
      line: 'EXECUTIONS.ORIGINS.KEY_ABSENT.LINE',
      operation: 'EXECUTIONS.ORIGINS.KEY_ABSENT.OPERATION',
      note: null,
      params: { source: 'accounts', sourceColumn: 'Code', keyColumn: 'PCI', column: 'PCI_Classification' },
    });
  });

  it('has its own sentences for each rule of the processing', () => {
    expect(originText(byRule).line).toBe('EXECUTIONS.ORIGINS.PROCESSING_RULE.PCI_566.LINE');
    expect(originText({ ...byRule, rule: 'a_rule_added_later' }).line).toBe('EXECUTIONS.ORIGINS.PROCESSING_RULE.OTHER.LINE');
  });

  it('falls back on the unexplained sentences for a cause it does not know', () => {
    expect(originText({ ...absent, code: 'a_cause_added_later' }).line).toBe('EXECUTIONS.ORIGINS.UNEXPLAINED.LINE');
  });

  it('adds what to know about the column, when its value is not read as such in the entries', () => {
    expect(originText({ ...absent, column: 'Section_T_NT' }).note).toBe('EXECUTIONS.ORIGINS.NOTE.SECTION_T_NT');
    expect(originText({ ...absent, column: 'Department' }).note).toBe('EXECUTIONS.ORIGINS.NOTE.DEPARTMENT');
  });
});

describe('originsView', () => {
  it('lists by file, the view of the one who corrects, unless the user chose by check, whatever the storage holds', () => {
    expect(originsView('file')).toBe('file');
    expect(originsView('check')).toBe('check');
    expect(originsView(null)).toBe('file');
    expect(originsView({ view: 'check' })).toBe('file');
  });
});

describe('splitCauses', () => {
  const cause = (rows: number, review = false): AnomalyOrigin => ({
    column: 'PCI_Classification',
    code: 'key_absent',
    rule: null,
    source: 'accounts',
    file: null,
    sourceColumn: 'Code',
    keyColumn: 'PCI',
    rows,
    valueCount: 0,
    values: [],
    more: 0,
    owner: 'business',
    ...(review ? { review: true } : {}),
  });
  const shape = (files: { source: string; origins: AnomalyOrigin[] }[]) => files.map((file) => [file.source, file.origins.map((o) => o.rows)]);

  it('separates what blocks from what is only to review, file by file, without losing a cause', () => {
    const { blocking, review } = splitCauses([
      { source: 'accounts', file: 'a.xlsx', origins: [cause(90), cause(12, true)] },
      { source: 'users', file: 'u.xlsx', origins: [cause(57, true)] },
      { source: 'perimeters', file: null, origins: [cause(24)] },
    ]);

    expect(shape(blocking)).toEqual([['accounts', [90]], ['perimeters', [24]]]);
    // Each side keeps the order of the one who corrects: the file with the most entries first.
    expect(shape(review)).toEqual([['users', [57]], ['accounts', [12]]]);
    expect(blocking[0].file).toBe('a.xlsx');
  });

  it('has nothing on a side no cause belongs to', () => {
    expect(splitCauses([{ source: 'users', file: null, origins: [cause(3, true)] }]).blocking).toEqual([]);
    expect(splitCauses([])).toEqual({ blocking: [], review: [] });
  });
});

describe('reviewOrigins', () => {
  const exec = run('halted', { fusion: { phase: 'enrichment' }, enrichment: { transform_metrics: { anomaly_origins: ORIGINS } } });
  const check = (key: string, columns: string[], status: 'ko' | 'pending', escalated = false) => ({ key, columns, status, rows: 1, escalated });

  it('lists the causes of the checks to review, not those of the checks that block', () => {
    const found = reviewOrigins(exec, [check('pci_missing', ['PCI_Classification'], 'ko'), check('entry_type_seen', ['Entry_Type'], 'pending')]);

    expect(Object.keys(found)).toEqual(['entry_type_seen']);
    expect(found['entry_type_seen'].map((o) => o.code)).toEqual(['key_format']);
  });

  it('gives a check to review only the findings when a blocking check reads the same column', () => {
    const gap = { code: 'key_absent', source: 'accounts', source_column: 'Code', key_column: 'PCI', n_rows: 5, n_values: 1, values: [] };
    const both = { ...ORIGINS, columns: { Account_Typology: { origins: [gap, ...ORIGINS.columns.Account_Typology.origins] } } };
    const halted = run('halted', { fusion: { phase: 'enrichment' }, enrichment: { transform_metrics: { anomaly_origins: both } } });

    const found = reviewOrigins(halted, [
      check('typology_missing', ['Account_Typology'], 'ko'),
      check('typology_not_standard', ['Account_Typology'], 'pending'),
    ]);

    // The gap in the reference file explains the missing typology, not the known one that is not standard.
    expect(found['typology_not_standard'].map((o) => o.code)).toEqual(['business_value']);
  });

  it('keeps the causes under a check to review that blocks this run', () => {
    const found = reviewOrigins(exec, [check('entry_type_seen', ['Entry_Type'], 'ko', true)]);

    expect(found['entry_type_seen'].length).toBe(1);
  });

  it('has nothing for a check whose columns have no origin, or a run without origins', () => {
    expect(reviewOrigins(exec, [check('four_eyes', ['Operator_ID', 'Validator_ID'], 'pending')])).toEqual({});
    expect(reviewOrigins(run('halted', { fusion: {} }), [check('entry_type_seen', ['Entry_Type'], 'pending')])).toEqual({});
  });
});

describe('blockingOrigins', () => {
  const exec = run('halted', { fusion: { phase: 'enrichment' }, enrichment: { transform_metrics: { anomaly_origins: ORIGINS } } });
  const check = (key: string, columns: string[], status: 'ko' | 'pending', escalated = false) => ({ key, columns, status, rows: 1, escalated });

  it('lists under each check that blocks the causes of the columns it reads, biggest first', () => {
    const found = blockingOrigins(exec, [check('pci_missing', ['PCI_Classification'], 'ko'), check('entry_type_seen', ['Entry_Type'], 'pending')]);

    expect(Object.keys(found)).toEqual(['pci_missing']);
    expect(found['pci_missing'].map((o) => [o.code, o.rows])).toEqual([
      ['key_absent', 120],
      ['processing_rule', 22],
    ]);
  });

  it('leaves the findings to the check to review that reads the same column: a gap in a file explains the one that blocks', () => {
    const found = blockingOrigins(exec, [
      check('typology_missing', ['Account_Typology'], 'ko'),
      check('typology_not_standard', ['Account_Typology'], 'pending'),
    ]);

    // The only cause of the column is a finding (the type is there, not the expected one): it is the other check's.
    expect(found['typology_missing']).toBeUndefined();
    expect(blockingOrigins(exec, [check('typology_missing', ['Account_Typology'], 'ko')])['typology_missing'].map((o) => o.code)).toEqual(['business_value']);
  });

  it('leaves a check to review that blocks this run to reviewOrigins, so its causes are listed once', () => {
    const checks = [check('entry_type_seen', ['Entry_Type'], 'ko', true)];

    expect(blockingOrigins(exec, checks)).toEqual({});
    expect(Object.keys(reviewOrigins(exec, checks))).toEqual(['entry_type_seen']);
  });

  it('has nothing for a check whose columns have no origin, or a run without origins', () => {
    expect(blockingOrigins(exec, [check('colonne_inconnue', ['Colonne_Ajoutee_Demain'], 'ko')])).toEqual({});
    expect(blockingOrigins(run('halted', { fusion: { phase: 'enrichment' } }), [check('pci_missing', ['PCI_Classification'], 'ko')])).toEqual({});
  });
});

describe('withoutCause', () => {
  const check = (key: string) => ({ key, columns: ['X'], status: 'ko' as const, rows: 23, escalated: false });
  const cause = { column: 'X', code: 'key_absent', rule: null, source: 'accounts', file: null, sourceColumn: null, keyColumn: null, rows: 1, valueCount: 0, values: [], more: 0, owner: 'business' as const };

  it('keeps the checks no cause explains: listed by file, they would not show anywhere', () => {
    const found = withoutCause([check('typology_missing'), check('department_missing'), check('controle_ajoute_demain')], {
      typology_missing: [cause],
      department_missing: [],
    });

    expect(found.map((c) => c.key)).toEqual(['department_missing', 'controle_ajoute_demain']);
  });

  it('has nothing when every check has a cause, or when there is no check', () => {
    expect(withoutCause([check('typology_missing')], { typology_missing: [cause] })).toEqual([]);
    expect(withoutCause([], {})).toEqual([]);
  });
});

describe('causesByFile', () => {
  const exec = run('halted', { fusion: { phase: 'enrichment' }, enrichment: { transform_metrics: { anomaly_origins: ORIGINS } } });
  const pci = ruleOrigins(exec, ['PCI_Classification']);
  const entryType = ruleOrigins(exec, ['Entry_Type']);

  it('lists the causes of the checks to review with those of the KO checks, each under its file', () => {
    const files = causesByFile([
      { name: 'pci_manquant', origins: pci },
      { name: 'entry_type_seen', origins: entryType, review: true },
    ]);
    const causes = files.flatMap((group) => group.origins);

    expect(causes.length).toBe(pci.length + entryType.length);
    expect(causes.filter((cause) => cause.review).map((cause) => [cause.column, cause.checks])).toEqual([['Entry_Type', ['entry_type_seen']]]);
    expect(causes.filter((cause) => !cause.review).every((cause) => cause.checks?.[0] === 'pci_manquant')).toBe(true);
  });

  it('keeps a cause blocking when a KO check explains it too', () => {
    const files = causesByFile([
      { name: 'type_ecriture_ko', origins: entryType },
      { name: 'entry_type_seen', origins: entryType, review: true },
    ]);
    const causes = files.flatMap((group) => group.origins);

    expect(causes.map((cause) => [cause.checks, cause.review ?? false])).toEqual([[['type_ecriture_ko', 'entry_type_seen'], false]]);
  });

  it('gives the files of a run that only has checks to review, and nothing without causes', () => {
    expect(causesByFile([{ name: 'entry_type_seen', origins: entryType, review: true }]).map((group) => group.source)).toEqual(['mapping_app_passage']);
    expect(causesByFile([{ name: 'vide', origins: [], review: true }])).toEqual([]);
    expect(causesByFile([])).toEqual([]);
  });

  it('gives what originsByFile gives for KO rules alone', () => {
    const rules = [{ rule_name: 'pci_manquant', columns: ['PCI_Classification', 'Account_Typology'] }];

    expect(causesByFile(rules.map((rule) => ({ name: rule.rule_name, origins: ruleOrigins(exec, rule.columns) })))).toEqual(originsByFile(exec, rules));
  });
});
