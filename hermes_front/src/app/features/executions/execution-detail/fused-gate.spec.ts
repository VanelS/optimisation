import { ExecutionDetail } from '../../../core/models';
import { chosenSteps, coherenceChecks, defaultChoice, filterReport, fusedGate, pass2Outcome, rulesByCheck, runPass2 } from './fused-gate';

const run = (status: string, transform_metrics: Record<string, unknown> | null): ExecutionDetail =>
  ({ run_id: 'R1', control_id: 'manual_entries_categorization', status, transform_metrics }) as unknown as ExecutionDetail;

describe('the gate of a fused run', () => {
  const available = { rules_pass1: true, rules_pass2: true, q1: false, ml: false, ai: true, preexisting: true };

  it('starts from pass 1 alone', () => {
    expect(defaultChoice()).toEqual({ rules_pass1: true, rules_pass2: false, q1: false, ml: false, ai: false, preexisting: false });
  });

  it('reads why the run stopped and which steps may be chosen', () => {
    const gate = fusedGate(run('halted', { fusion: { phase: 'enrichment', gate: { reason: 'choice', ko: 0, escalated: [], available } } }));

    expect(gate).toEqual({ reason: 'choice', ko: 0, escalated: [], available });
  });

  it('keeps a run halted before the gate existed usable: stopped on its KO, every step possible', () => {
    const gate = fusedGate(run('halted', { fusion: { phase: 'enrichment' } }));

    expect(gate?.reason).toBe('ko');
    expect(Object.values(gate!.available).every(Boolean)).toBe(true);
  });

  it('never lets pass 1 be unavailable, and ignores a step it does not know', () => {
    const gate = fusedGate(run('halted', { fusion: { gate: { reason: 'ko', ko: 3, available: { rules_pass1: false, etape_future: true } } } }));

    expect(gate?.available.rules_pass1).toBe(true);
    expect(Object.keys(gate!.available)).toEqual(['rules_pass1', 'rules_pass2', 'q1', 'ml', 'ai', 'preexisting']);
  });

  it('has no gate for a run that is not halted or not fused', () => {
    expect(fusedGate(run('running', { fusion: { gate: { reason: 'choice' } } }))).toBeNull();
    expect(fusedGate(run('halted', { fdi_rows: 2 }))).toBeNull();
  });

  it('lists the steps chosen at the resume, in their order, with who chose', () => {
    const chosen = chosenSteps(
      run('succeeded', {
        fusion: { steps: { selection: { q1: true, rules_pass2: true, rules_pass1: true, ai: false }, by: 'sub:u1', by_name: 'Ada', at: '2026-12-23T10:00:00Z' } },
      }),
    );

    expect(chosen).toEqual({ steps: ['rules_pass1', 'rules_pass2', 'q1'], byName: 'Ada', at: '2026-12-23T10:00:00Z' });
    expect(chosenSteps(run('halted', { fusion: { phase: 'enrichment' } }))).toBeNull();
  });
});

describe('coherenceChecks', () => {
  const checks = [
    { key: 'operator_name_missing', columns: ['Operator_Name'], status: 'pending', n_rows: 40 },
    { key: 'pci_missing', columns: ['PCI_Classification'], status: 'ko', n_rows: 3 },
    { key: 'bu_missing', columns: ['BU3_BU5_ShortName'], status: 'ko', n_rows: 0 },
    { key: 'four_eyes', columns: ['Operator_ID', 'Validator_ID'], status: 'pending', n_rows: 7 },
  ];
  const metrics = (escalated: string[]) => ({
    fusion: { gate: { reason: 'ko', escalated } },
    enrichment: { transform_metrics: { coherence_checks: checks } },
  });

  it('keeps the checks that have entries, blocking ones first then by volume', () => {
    expect(coherenceChecks(run('halted', metrics([]))).map((c) => [c.key, c.status, c.rows])).toEqual([
      ['pci_missing', 'ko', 3],
      ['operator_name_missing', 'pending', 40],
      ['four_eyes', 'pending', 7],
    ]);
    expect(coherenceChecks(run('halted', metrics([])))[2].columns).toEqual(['Operator_ID', 'Validator_ID']);
  });

  it('marks as blocking a check to review whose column a categorization rule reads', () => {
    const found = coherenceChecks(run('halted', metrics(['four_eyes'])));

    expect(found.map((c) => [c.key, c.status, c.escalated])).toEqual([
      ['four_eyes', 'ko', true],
      ['pci_missing', 'ko', false],
      ['operator_name_missing', 'pending', false],
    ]);
  });

  it('is empty for a run whose enrichment declared no check', () => {
    expect(coherenceChecks(run('halted', { fusion: {}, enrichment: {} }))).toEqual([]);
    expect(coherenceChecks(null)).toEqual([]);
  });
});

describe('filterReport', () => {
  const enrichment = {
    start: 100,
    filters: [
      { key: 'empty_rows', removed: 1, remaining: 99 },
      { key: 'section_nt', removed: 9, remaining: 90 },
    ],
    final: 90,
  };
  const categorization = { start: 90, filters: [{ key: 'not_fdi', removed: 30, remaining: 60 }], final: 60 };

  it('shows the filters of the enrichment while the categorization has not run', () => {
    expect(filterReport(run('halted', { fusion: {}, enrichment: { transform_metrics: { filter_report: enrichment } } }))).toEqual(enrichment);
  });

  it('chains the filters of the two phases, the volume going down to the categorized entries', () => {
    const report = filterReport(
      run('succeeded', { enrichment: { transform_metrics: { filter_report: enrichment } }, campaign_summary: { filters: categorization } }),
    );

    expect(report?.filters.map((f) => [f.key, f.removed, f.remaining])).toEqual([
      ['empty_rows', 1, 99],
      ['section_nt', 9, 90],
      ['not_fdi', 30, 60],
    ]);
    expect([report?.start, report?.final]).toEqual([100, 60]);
    expect(report!.start - report!.filters.reduce((sum, f) => sum + f.removed, 0)).toBe(report!.final);
  });

  it('shows the difference as a step when the categorization did not start from what the enrichment kept', () => {
    const report = filterReport(
      run('succeeded', {
        enrichment: { transform_metrics: { filter_report: enrichment } },
        campaign_summary: { filters: { ...categorization, start: 85 } },
      }),
    );

    expect(report?.filters.map((f) => [f.key, f.removed, f.remaining])).toEqual([
      ['empty_rows', 1, 99],
      ['section_nt', 9, 90],
      ['phase_gap', 5, 85],
      ['not_fdi', 30, 55],
    ]);
    expect(report?.final).toBe(55);
  });

  it('is null when the run counted no filter', () => {
    expect(filterReport(run('succeeded', { fdi_rows: 2 }))).toBeNull();
    expect(filterReport(null)).toBeNull();
  });
});

describe('pass2Outcome', () => {
  it('reads the proposals of pass 2 and the steps that replaced them', () => {
    // As the back writes them: the origin of the step that replaced, in upper case.
    expect(pass2Outcome({ selected: true, proposed: 40, kept: 25, replaced: { Q1: 10, AI: 5, ML: 0 } })).toEqual({
      proposed: 40,
      kept: 25,
      replaced: [
        { step: 'Q1', rows: 10 },
        { step: 'AI', rows: 5 },
      ],
    });
  });

  it('is null for a run that did not hold the proposals of pass 2', () => {
    expect(pass2Outcome({ selected: false })).toBeNull();
    expect(pass2Outcome(undefined)).toBeNull();
  });

  it('finds the stage of pass 2 in the campaign summary of a run', () => {
    const steps = [
      { id: 'rules_pass1', details: { selected: true } },
      { id: 'rules_pass2', details: { selected: true, proposed: 4, kept: 4, replaced: {} } },
    ];

    expect(runPass2(run('succeeded', { campaign_summary: { steps } }))).toEqual({ proposed: 4, kept: 4, replaced: [] });
    expect(runPass2(run('succeeded', { campaign_summary: { steps: steps.slice(0, 1) } }))).toBeNull();
    expect(runPass2(run('halted', { fusion: {} }))).toBeNull();
  });
});

describe('rulesByCheck', () => {
  const check = (key: string, ...columns: string[]) => ({ key, columns });
  const rule = (rule_name: string, n_ko: number, columns?: string[]) => ({ rule_name, n_ko, ...(columns ? { columns } : {}) });
  const names = (rules: { rule_name: string }[] | undefined) => rules?.map((r) => r.rule_name);

  it('puts each rule under the check that reads one of its columns: the same anomaly, said once', () => {
    const { byCheck, others } = rulesByCheck(
      [check('section_not_t', 'Section_T_NT'), check('department_missing', 'Department')],
      [rule('section_non_referencee', 27, ['Section_T_NT']), rule('departement_manquant', 23, ['Department'])],
    );

    expect(names(byCheck['section_not_t'])).toEqual(['section_non_referencee']);
    expect(names(byCheck['department_missing'])).toEqual(['departement_manquant']);
    expect(others).toEqual([]);
  });

  it('puts a rule that tests several columns under each check it accounts for', () => {
    const pci = rule('pci_manquant', 2710, ['PCI_Classification', 'Is_PCI_Excluded', 'Account_Typology']);
    const { byCheck, others } = rulesByCheck([check('typology_missing', 'Account_Typology'), check('pci_missing', 'PCI_Classification')], [pci]);

    expect(byCheck['typology_missing']).toEqual([pci]);
    expect(byCheck['pci_missing']).toEqual([pci]);
    expect(others).toEqual([]);
  });

  it('keeps on their own the rules no check accounts for, so nothing a rule found is lost', () => {
    const { byCheck, others } = rulesByCheck(
      [check('section_not_t', 'Section_T_NT')],
      [rule('regle_ajoutee_demain', 4, ['Colonne_Ajoutee_Demain']), rule('regle_sans_colonnes', 2), rule('section_non_referencee', 27, ['Section_T_NT'])],
    );

    expect(names(others)).toEqual(['regle_ajoutee_demain', 'regle_sans_colonnes']);
    expect(Object.keys(byCheck)).toEqual(['section_not_t']);
  });

  it('has every rule on its own when the run declares no check', () => {
    const rules = [rule('pci_manquant', 3, ['PCI_Classification'])];

    expect(rulesByCheck([], rules)).toEqual({ byCheck: {}, others: rules });
  });
});
