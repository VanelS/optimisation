import {
  ML_MAX_BYTES,
  isActiveJob,
  parseDataset,
  parseDeployment,
  parseDeploymentEvent,
  parseDrift,
  parseJob,
  parseList,
  parseMlJson,
  parseModel,
  parsePreview,
  validateMlFile,
} from './categorization-ml.model';

describe('categorization-ml parsers', () => {
  it('parseList accepts arrays and pages, drops entries without an id', () => {
    const rows = [{ dataset_id: 'ds-1', rows: 120 }, { rows: 3 }, 'junk', null];
    expect(parseList(rows, parseDataset).map((d) => d.dataset_id)).toEqual(['ds-1']);
    expect(parseList({ items: rows, total: 2 }, parseDataset)).toHaveLength(1);
    expect(parseList({ detail: 'nope' }, parseDataset)).toEqual([]);
    expect(parseList(null, parseDataset)).toEqual([]);
  });

  it('parseDataset reads counts given as numbers or arrays', () => {
    const d = parseDataset({ id: 7, rows: [1, 2, 3], documents: 2, sha256: 'abc' })!;
    expect(d).toMatchObject({ dataset_id: '7', rows: 3, documents: 2, snapshot_sha256: 'abc' });
  });

  it('parseJob normalizes status and progress', () => {
    const running = parseJob({ job_id: 'j1', status: 'RUNNING', progress: 45 })!;
    expect(running.status).toBe('running');
    expect(running.progress).toBeCloseTo(0.45);
    expect(isActiveJob(running)).toBe(true);
    const done = parseJob({ job_id: 'j2', status: 'succeeded', progress: 1, model_id: 'm1' })!;
    expect(done.progress).toBe(1);
    expect(isActiveJob(done)).toBe(false);
    expect(parseJob({ job_id: 'j3' })!.status).toBe('queued');
    expect(parseJob({ status: 'running' })).toBeNull();
  });

  it('parseModel falls back to the training report and the manifest', () => {
    const m = parseModel({
      model_id: 'm1',
      manifest: { mode: 'tfidf', features: ['PCI', 'Section'], report_sha256: 'r' },
      report: {
        test: {
          rows: 400,
          couple_macro_f1: 0.81,
          abstention: 0.05,
          classes: [{ couple: '["Charges","Frais"]', rows: 12, recall: 0.9 }, { rows: 1 }],
        },
        limits: ['No calibration'],
      },
    })!;
    expect(m.representation).toBe('tfidf');
    expect(m.features).toEqual(['PCI', 'Section']);
    expect(m.metrics.couple_macro_f1).toBe(0.81);
    expect(m.metrics.couple_accuracy).toBeNull();
    expect(m.classes).toEqual([{ couple: 'Charges / Frais', rows: 12, documents: null, recall: 0.9 }]);
    expect(m.limits).toEqual(['No calibration']);
    expect(m.report_sha256).toBe('r');
  });

  it('parsePreview flags columns outside the feature allow-list', () => {
    const p = parsePreview({ rows: 10, features: ['PCI', 'Amount'], warnings: ['w1'] });
    expect(p.unknown_features).toEqual(['Amount']);
    expect(p.warnings).toEqual(['w1']);
    expect(parsePreview('garbage').features).toEqual([]);
  });

  it('parseDeployment defaults to off and keeps unknown modes visible', () => {
    expect(parseDeployment(null)).toMatchObject({ mode: 'off', model_id: null, version: null });
    expect(parseDeployment({ mode: 'DECIDE', deployment_version: 3 })).toMatchObject({
      mode: 'decide',
      version: 3,
    });
    expect(parseDeploymentEvent({ version: 2 })).toBeNull();
    expect(parseDeploymentEvent({ action: 'Promote', version: 2 })!.action).toBe('promote');
  });

  it('parseDrift turns the feature map into rows, largest PSI first', () => {
    const d = parseDrift({
      rows: 50,
      features: {
        Section: { status: 'exploratory', psi: 0.02, counts: { A: 30, B: 20 }, unknown_rate: 0 },
        PCI: { status: 'exploratory', psi: 0.4, counts: { X: 50 }, unknown_rate: 0.1 },
        Accounting_Entry_Comment: { status: 'cardinality_unmeasured', categories: 120, psi: null },
      },
    });
    expect(d.features.map((f) => f.feature)).toEqual(['PCI', 'Section', 'Accounting_Entry_Comment']);
    expect(d.features[1].categories).toBe(2);
    expect(d.features[2].categories).toBe(120);
  });
});

describe('categorization-ml import checks', () => {
  it('accepts only non-empty .json files up to 16 MiB', () => {
    expect(validateMlFile({ name: 'set.JSON', size: 10 })).toBeNull();
    expect(validateMlFile({ name: 'set.csv', size: 10 })).toBe('ML.IMPORT.ERROR_TYPE');
    expect(validateMlFile({ name: 'set.json', size: 0 })).toBe('ML.IMPORT.ERROR_EMPTY');
    expect(validateMlFile({ name: 'set.json', size: ML_MAX_BYTES })).toBeNull();
    expect(validateMlFile({ name: 'set.json', size: ML_MAX_BYTES + 1 })).toBe('ML.IMPORT.ERROR_SIZE');
  });

  it('parses JSON objects or arrays only (BOM tolerated)', () => {
    expect(parseMlJson('﻿[{"a":1}]')).toEqual([{ a: 1 }]);
    expect(parseMlJson('{"records":[]}')).toEqual({ records: [] });
    expect(parseMlJson('42')).toBeNull();
    expect(parseMlJson('{oops')).toBeNull();
  });
});
