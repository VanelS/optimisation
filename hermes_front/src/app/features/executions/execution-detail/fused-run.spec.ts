import { ExecutionDetail, StepProgress } from '../../../core/models';
import { blockingRules, fusedRun, groupSteps, haltRules, phaseGroups, timelineItems } from './fused-run';

const run = (status: string, transform_metrics: Record<string, unknown> | null): ExecutionDetail =>
  ({ run_id: 'R1', control_id: 'manual_entries_categorization', status, transform_metrics }) as unknown as ExecutionDetail;

const step = (step_key: string, status: string, ordinal: number, extra: Partial<StepProgress> = {}): StepProgress => ({
  step_key,
  parent_key: step_key.includes('/') ? step_key.slice(0, step_key.lastIndexOf('/')) : null,
  ordinal,
  label: step_key,
  status,
  done: 0,
  ...extra,
});

describe('fusedRun', () => {
  it('is null for a run that is not fused', () => {
    expect(fusedRun(null)).toBeNull();
    expect(fusedRun(run('succeeded', null))).toBeNull();
    expect(fusedRun(run('succeeded', { fdi_rows: 2 }))).toBeNull();
  });

  it('reads a run halted at the enrichment, with its counts by status', () => {
    const view = fusedRun(
      run('halted', {
        fusion: { phase: 'enrichment', enrichment_control_id: 'od_data_generation', enrichment_version: 'v003' },
        enrichment: { status_counts: { ok: 2, ko: 150, pending: 4 }, n_rows: 156 },
      }),
    );

    expect(view).toEqual({
      phase: 'enrichment',
      halted: true,
      koByStatus: { ok: 2, ko: 150, pending: 4 },
      rows: 156,
      accepted: null,
    });
  });

  it('reads who accepted the gaps of a resumed run', () => {
    const view = fusedRun(
      run('succeeded', {
        fusion: { phase: 'categorization', accepted: { by: 'sub:u1', by_name: 'Ada', at: '2026-12-19T10:00:00+00:00', ko: 150 } },
        enrichment: { status_counts: { ko: 150 }, n_rows: 150 },
      }),
    );

    expect(view?.phase).toBe('categorization');
    expect(view?.halted).toBe(false);
    expect(view?.accepted).toEqual({ byName: 'Ada', at: '2026-12-19T10:00:00+00:00', ko: 150 });
  });

  it('falls back on the author id, and tolerates a run whose enrichment has not finished', () => {
    const resumed = fusedRun(run('running', { fusion: { phase: 'enrichment', accepted: { by: 'sub:u1', by_name: null, at: null, ko: 3 } } }));
    const starting = fusedRun(run('running', { fusion: { phase: 'enrichment' } }));

    expect(resumed?.accepted).toEqual({ byName: 'sub:u1', at: null, ko: 3 });
    expect(starting).toEqual({ phase: 'enrichment', halted: false, koByStatus: {}, rows: null, accepted: null });
  });
});

describe('coherence checks of a halted run', () => {
  const summaries = [
    { rule_name: 'pci_missing', n_ko: 1 },
    { rule_name: 'department_missing', n_ko: 1 },
  ];
  const halted = (rules?: unknown[]) =>
    run('halted', { fusion: { phase: 'enrichment' }, enrichment: { status_counts: { ok: 1, ko: 1, pending: 1 }, n_rows: 3, rules } });

  it('lists only the rules that stop the run: enabled, at the ko status', () => {
    const exec = halted([
      { name: 'pci_missing', status: 'ko' },
      { name: 'department_missing', status: 'pending' },
      { name: 'switched_off', status: 'ko', enabled: false },
    ]);

    expect(blockingRules(exec)).toEqual(['pci_missing']);
    expect(haltRules(exec, summaries)).toEqual([summaries[0]]);
  });

  it('keeps every rule when the back gives no rule list', () => {
    expect(blockingRules(halted())).toBeNull();
    expect(haltRules(halted(), summaries)).toEqual(summaries);
    expect(haltRules(null, summaries)).toEqual(summaries);
  });
});

describe('groupSteps', () => {
  const steps = [
    step('enrichment', 'done', 0, { label: 'Enrichissement' }),
    step('enrichment/data_ingestion', 'done', 1),
    step('enrichment/process_control', 'done', 3),
    step('categorization', 'running', 5, { label: 'Catégorisation' }),
    step('categorization/data_ingestion', 'done', 6),
    step('categorization/data_transformation', 'running', 7, { done: 50, total: 200 }),
    step('categorization/data_transformation/rules_pass1', 'running', 24, { done: 10, total: 40 }),
    step('categorization/process_control', 'pending', 8),
  ];

  it('makes one group per root step, children in order under it', () => {
    const groups = groupSteps(steps);

    expect(groups.map((g) => [g.key, g.label])).toEqual([
      ['enrichment', 'Enrichissement'],
      ['categorization', 'Catégorisation'],
    ]);
    expect(groups[0].children.map((s) => s.step_key)).toEqual(['enrichment/data_ingestion', 'enrichment/process_control']);
    expect(groups[1].children.map((s) => [s.step_key, s.depth])).toEqual([
      ['categorization/data_ingestion', 1],
      ['categorization/data_transformation', 1],
      ['categorization/data_transformation/rules_pass1', 2],
      ['categorization/process_control', 1],
    ]);
  });

  it('computes the progress of a step that has a total', () => {
    const [, categorization] = groupSteps(steps);

    expect(categorization.children.map((s) => s.pct)).toEqual([null, 25, 25, null]);
  });

  it('gives each group the status of its root step, and of its children when the root has none', () => {
    expect(groupSteps(steps).map((g) => g.status)).toEqual(['done', 'running']);
    const orphans = groupSteps([step('a/x', 'done', 0), step('a/y', 'failed', 1), step('b/x', 'done', 2), step('b/y', 'pending', 3)]);
    expect(orphans.map((g) => [g.key, g.status])).toEqual([
      ['a', 'failed'],
      ['b', 'pending'],
    ]);
    expect(groupSteps([step('c/x', 'done', 0), step('c/y', 'running', 1)])[0].status).toBe('running');
    expect(groupSteps([step('d/x', 'done', 0), step('d/y', 'done', 1)])[0].status).toBe('done');
  });

  it('keeps the four plain nodes of a run that is not fused as four groups without children', () => {
    const plain = groupSteps([step('data_ingestion', 'done', 0), step('data_transformation', 'running', 1)]);

    expect(plain.map((g) => [g.key, g.children.length])).toEqual([
      ['data_ingestion', 0],
      ['data_transformation', 0],
    ]);
  });
});

describe('labels and timeline of a fused run', () => {
  const groups = groupSteps([
    step('enrichment', 'done', 0),
    step('enrichment/data_ingestion', 'done', 1),
    step('enrichment/process_control', 'failed', 3),
    step('categorization', 'skipped', 5),
    step('categorization/data_transformation', 'running', 7),
    step('categorization/data_transformation/rules_pass1', 'pending', 24),
  ]);

  it('names the planned steps by a translation key, and leaves the others to the label of the back', () => {
    expect(groups.map((g) => g.labelKey)).toEqual(['EXECUTIONS.FUSED.STEP.ENRICHMENT', 'EXECUTIONS.FUSED.STEP.CATEGORIZATION']);
    expect(groups[0].children.map((s) => s.labelKey)).toEqual([
      'EXECUTIONS.FUSED.STEP.ENRICHMENT__DATA_INGESTION',
      'EXECUTIONS.FUSED.STEP.ENRICHMENT__PROCESS_CONTROL',
    ]);
    expect(groups[1].children.map((s) => s.labelKey)).toEqual(['EXECUTIONS.FUSED.STEP.CATEGORIZATION__DATA_TRANSFORMATION', null]);
    expect(groupSteps([step('data_ingestion', 'done', 0)])[0].labelKey).toBeNull();
  });

  it('draws one timeline node per step right under the phase', () => {
    expect(timelineItems(groups[0])).toEqual([
      { key: 'enrichment/data_ingestion', state: 'done', labelKey: 'EXECUTIONS.FUSED.STEP.ENRICHMENT__DATA_INGESTION', label: 'enrichment/data_ingestion' },
      { key: 'enrichment/process_control', state: 'failed', labelKey: 'EXECUTIONS.FUSED.STEP.ENRICHMENT__PROCESS_CONTROL', label: 'enrichment/process_control' },
    ]);
    expect(timelineItems(groups[1]).map((item) => item.state)).toEqual(['current']);
  });
});

describe('phaseGroups', () => {
  const steps = [
    step('enrichment', 'done', 0),
    step('enrichment/data_ingestion', 'done', 1),
    step('enrichment/data_ingestion/read', 'done', 2),
    step('enrichment/data_transformation', 'done', 3),
    step('enrichment/process_control', 'done', 4),
    step('categorization', 'pending', 5),
    step('categorization/data_ingestion', 'pending', 6),
  ];

  it('shows loading, enrichment and categorization as three phases', () => {
    const groups = phaseGroups(steps);

    expect(groups.map((g) => [g.key, g.labelKey, g.status])).toEqual([
      ['loading', 'EXECUTIONS.FUSED.STEP.LOADING', 'done'],
      ['enrichment', 'EXECUTIONS.FUSED.STEP.ENRICHMENT', 'done'],
      ['categorization', 'EXECUTIONS.FUSED.STEP.CATEGORIZATION', 'pending'],
    ]);
    expect(groups[0].children.map((s) => s.step_key)).toEqual(['enrichment/data_ingestion', 'enrichment/data_ingestion/read']);
    expect(groups[1].children.map((s) => s.step_key)).toEqual(['enrichment/data_transformation', 'enrichment/process_control']);
    // The reading of the synthesis stays a step of the categorization: only the dropped files are "loading".
    expect(groups[2].children.map((s) => s.step_key)).toEqual(['categorization/data_ingestion']);
  });

  it('gives the loading phase the status of the reading step while the enrichment goes on', () => {
    const running = phaseGroups([
      step('enrichment', 'running', 0),
      step('enrichment/data_ingestion', 'done', 1),
      step('enrichment/data_transformation', 'running', 3),
    ]);

    expect(running.map((g) => [g.key, g.status])).toEqual([
      ['loading', 'done'],
      ['enrichment', 'running'],
    ]);
  });

  it('gives each finished phase its duration, from its first step to its last, without the wait at the gate', () => {
    const at = (time: string) => `2026-12-23T${time}Z`;
    const groups = phaseGroups([
      step('enrichment', 'done', 0, { started_at: at('10:00:00'), ended_at: at('10:07:10') }),
      step('enrichment/data_ingestion', 'done', 1, { started_at: at('10:00:00'), ended_at: at('10:00:42') }),
      step('enrichment/data_ingestion/read', 'done', 2, { started_at: at('10:00:01'), ended_at: at('10:00:40') }),
      step('enrichment/data_transformation', 'done', 3, { started_at: at('10:00:42'), ended_at: at('10:06:00') }),
      step('enrichment/process_control', 'done', 4, { started_at: at('10:06:00'), ended_at: at('10:07:10') }),
      // The run waited twenty minutes for the choice of the steps: that wait belongs to no phase.
      step('categorization', 'running', 5, { started_at: at('10:27:10') }),
      step('categorization/data_ingestion', 'done', 6, { started_at: at('10:27:10'), ended_at: at('10:27:30') }),
      step('categorization/data_transformation', 'running', 7, { started_at: at('10:27:30') }),
    ]);

    expect(groups.map((g) => [g.key, g.durationS])).toEqual([
      ['loading', 42],
      ['enrichment', 388],
      ['categorization', null],
    ]);
  });

  it('has no duration for a phase whose steps carry no time', () => {
    const groups = phaseGroups([step('enrichment', 'done', 0), step('enrichment/data_ingestion', 'done', 1), step('enrichment/process_control', 'done', 4)]);

    expect(groups.map((g) => g.durationS)).toEqual([null, null]);
  });

  it('leaves a run that is not fused, or an enrichment without its reading step, as it is', () => {
    const plain = [step('data_ingestion', 'done', 0), step('data_transformation', 'running', 1)];
    expect(phaseGroups(plain)).toEqual(groupSteps(plain));
    const bare = [step('enrichment', 'running', 0), step('enrichment/process_control', 'running', 4)];
    expect(phaseGroups(bare)).toEqual(groupSteps(bare));
  });
});
