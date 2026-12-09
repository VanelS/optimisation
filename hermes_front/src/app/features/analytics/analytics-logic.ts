import { ExecutionSummary, Json } from '../../core/models';

export type Period = '7d' | '30d' | '90d' | 'custom';
export type Grouping = 'execution' | 'control' | 'all';
export const PERIOD_DAYS = { '7d': 7, '30d': 30, '90d': 90 } as const;

/** GET /executions/{runId}/section-setting-reporting (records keep the Excel sheet columns). */
export interface SSReporting {
  run_id: string;
  run_date: string;
  reporting_service: Json[];
  reporting_carto_ccc: Json[];
}

const DAY = 86_400_000;
const utc = (iso: string) => Date.UTC(+iso.slice(0, 4), +iso.slice(5, 7) - 1, +iso.slice(8, 10));

export function addDays(iso: string, days: number): string {
  return new Date(utc(iso) + days * DAY).toISOString().slice(0, 10);
}

/** Inclusive [from, to] ISO days; presets end today. */
export function periodRange(period: Period, today: string, custom: { from: string; to: string }) {
  return period === 'custom' ? { ...custom } : { from: addDays(today, -PERIOD_DAYS[period]), to: today };
}

export interface Totals {
  ok: number;
  ko: number;
  pending: number;
  executions: number;
}

export function totals(runs: readonly ExecutionSummary[]): Totals {
  return runs.reduce(
    (t, r) => ({
      ok: t.ok + (r.n_ok ?? 0),
      ko: t.ko + (r.n_ko ?? 0),
      pending: t.pending + (r.n_pending ?? 0),
      executions: t.executions + 1,
    }),
    { ok: 0, ko: 0, pending: 0, executions: 0 },
  );
}

export interface SeriesPoint {
  key: string;
  ok: number;
  ko: number;
  pending: number;
  /** ISO timestamp (execution) or day (global view). */
  date?: string;
  controlId?: string;
}

const counts = (r: ExecutionSummary) => ({ ok: r.n_ok ?? 0, ko: r.n_ko ?? 0, pending: r.n_pending ?? 0 });

/**
 * Chart series. Only succeeded runs carry results: a failed run is not a run with 0 KO.
 * execution = one point per run; control = totals per control; all = per day, zero-filled over the range.
 */
export function aggregate(
  runs: readonly ExecutionSummary[],
  grouping: Grouping,
  range: { from: string; to: string },
): SeriesPoint[] {
  const done = runs
    .filter((r) => r.status === 'succeeded')
    .sort((a, b) => (a.started_at ?? '').localeCompare(b.started_at ?? ''));
  if (grouping === 'execution') {
    return done.map((r) => ({ key: r.run_id, date: r.started_at ?? '', controlId: r.control_id, ...counts(r) }));
  }
  const buckets = new Map<string, SeriesPoint>();
  if (grouping === 'all') {
    for (let d = range.from; d <= range.to; d = addDays(d, 1)) buckets.set(d, { key: d, date: d, ok: 0, ko: 0, pending: 0 });
  }
  for (const r of done) {
    const key = grouping === 'all' ? (r.started_at ?? '').slice(0, 10) : r.control_id;
    const b = buckets.get(key) ?? (grouping === 'control' ? { key, controlId: key, ok: 0, ko: 0, pending: 0 } : null);
    if (!b) continue;
    const c = counts(r);
    b.ok += c.ok;
    b.ko += c.ko;
    b.pending += c.pending;
    buckets.set(key, b);
  }
  return [...buckets.values()];
}

export interface ReportItem {
  label: string;
  value: number;
  pct: number;
}

const TOTAL_ROWS = new Set(['total', 'grand total']);

/** Reporting records → items without the total row, largest first. The count column is named after the run date. */
export function reportItems(records: readonly Json[] | null | undefined, labelKey: string): ReportItem[] {
  const items = (records ?? []).flatMap((r) => {
    const raw = r[labelKey];
    const label = raw === null || raw === undefined || raw === '' ? '—' : String(raw);
    if (TOTAL_ROWS.has(label.toLowerCase())) return [];
    const countKey = Object.keys(r).find((k) => k !== labelKey && !/^sum of/i.test(k) && typeof r[k] === 'number');
    const value = countKey ? (r[countKey] as number) : NaN;
    return Number.isFinite(value) ? [{ label, value }] : [];
  });
  const total = items.reduce((n, i) => n + i.value, 0);
  return items
    .sort((a, b) => b.value - a.value)
    .map((i) => ({ ...i, pct: total ? (i.value / total) * 100 : 0 }));
}

export interface CompareRow {
  label: string;
  a: number;
  b: number;
}

export function compareItems(a: readonly ReportItem[], b: readonly ReportItem[]): CompareRow[] {
  const value = (list: readonly ReportItem[], label: string) => list.find((i) => i.label === label)?.value ?? 0;
  return [...new Set([...a, ...b].map((i) => i.label))]
    .map((label) => ({ label, a: value(a, label), b: value(b, label) }))
    .sort((x, y) => Math.max(y.a, y.b) - Math.max(x.a, x.b));
}

/** Round axis ticks from 0 (integer steps of 1, 2 or 5 × 10^n) covering `max`. */
export function axisTicks(max: number, target = 4): number[] {
  const raw = Math.max(max, 1) / target;
  const p = 10 ** Math.floor(Math.log10(raw));
  const step = Math.max(1, ([1, 2, 5, 10].find((m) => m * p >= raw) ?? 10) * p);
  const top = Math.max(step, Math.ceil(max / step) * step);
  return Array.from({ length: Math.round(top / step) + 1 }, (_, i) => i * step);
}
