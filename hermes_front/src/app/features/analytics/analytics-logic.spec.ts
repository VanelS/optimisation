import { ExecutionSummary } from '../../core/models';
import { aggregate, axisTicks, compareItems, periodRange, reportItems, totals } from './analytics-logic';

const run = (p: Partial<ExecutionSummary>): ExecutionSummary => ({
  run_id: 'r',
  control_id: 'c1',
  control_version: 'v001',
  status: 'succeeded',
  sources: {},
  status_counts: {},
  excel_available: true,
  ...p,
});

const RUNS = [
  run({ run_id: 'a', started_at: '2026-12-02T10:00:00', n_ok: 10, n_ko: 2, n_pending: 1 }),
  run({ run_id: 'b', started_at: '2026-12-01T09:00:00', n_ok: 5, n_ko: 1, n_pending: 0, control_id: 'c2' }),
  run({ run_id: 'c', started_at: '2026-12-02T18:00:00', n_ok: 1, n_ko: 1, n_pending: 1 }),
  run({ run_id: 'd', started_at: '2026-12-03T08:00:00', status: 'failed', n_ok: null, n_ko: null }),
];

describe('analytics-logic', () => {
  it('computes preset and custom ranges', () => {
    expect(periodRange('30d', '2026-12-09', { from: '', to: '' })).toEqual({ from: '2026-11-09', to: '2026-12-09' });
    expect(periodRange('7d', '2026-03-02', { from: '', to: '' })).toEqual({ from: '2026-02-23', to: '2026-03-02' });
    expect(periodRange('custom', '2026-12-09', { from: '2026-01-01', to: '2026-01-31' })).toEqual({
      from: '2026-01-01',
      to: '2026-01-31',
    });
  });

  it('sums KPIs over every run, failed ones counted as executions only', () => {
    expect(totals(RUNS)).toEqual({ ok: 16, ko: 4, pending: 2, executions: 4 });
  });

  it('keeps one chronological point per succeeded execution', () => {
    expect(aggregate(RUNS, 'execution', { from: '2026-12-01', to: '2026-12-03' }).map((p) => p.key)).toEqual(['b', 'a', 'c']);
  });

  it('totals per control', () => {
    const points = aggregate(RUNS, 'control', { from: '2026-12-01', to: '2026-12-03' });
    expect(points.map((p) => [p.key, p.ok, p.ko, p.pending])).toEqual([
      ['c2', 5, 1, 0],
      ['c1', 11, 3, 2],
    ]);
  });

  it('aggregates per day with zero-filled gaps in the global view', () => {
    const points = aggregate(RUNS, 'all', { from: '2026-11-30', to: '2026-12-03' });
    expect(points.map((p) => [p.key, p.ok])).toEqual([
      ['2026-11-30', 0],
      ['2026-12-01', 5],
      ['2026-12-02', 11],
      ['2026-12-03', 0],
    ]);
  });

  it('reads reporting records whatever the date-named count column', () => {
    const items = reportItems(
      [
        { Service: 'CMF', '2026-11-18': 25, 'Sum of Weight %': 0.25 },
        { Service: 'HP', '2026-11-18': 75, 'Sum of Weight %': 0.75 },
        { Service: 'Total', '2026-11-18': 100, 'Sum of Weight %': 1 },
      ],
      'Service',
    );
    expect(items).toEqual([
      { label: 'HP', value: 75, pct: 75 },
      { label: 'CMF', value: 25, pct: 25 },
    ]);
    expect(reportItems(null, 'Service')).toEqual([]);
    expect(reportItems([{ Localization: 'Grand Total', d: 3 }], 'Localization')).toEqual([]);
  });

  it('merges two reports by label', () => {
    const rows = compareItems(
      [{ label: 'HP', value: 10, pct: 0 }, { label: 'CMF', value: 3, pct: 0 }],
      [{ label: 'HP', value: 12, pct: 0 }, { label: 'NEW', value: 4, pct: 0 }],
    );
    expect(rows).toEqual([
      { label: 'HP', a: 10, b: 12 },
      { label: 'NEW', a: 0, b: 4 },
      { label: 'CMF', a: 3, b: 0 },
    ]);
  });

  it('builds round axis ticks', () => {
    expect(axisTicks(213920)).toEqual([0, 100000, 200000, 300000]);
    expect(axisTicks(3)).toEqual([0, 1, 2, 3]);
    expect(axisTicks(0)).toEqual([0, 1]);
    expect(axisTicks(40)).toEqual([0, 10, 20, 30, 40]);
  });
});
