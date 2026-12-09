import { PlanningStep, PlanningStepStatus, PlanningTrigger, RiskLevel } from '../../../core/models';

export type PlanningView = 'gantt' | 'list' | 'calendar';

export const RISK_LEVELS: readonly { value: RiskLevel; key: string }[] = [
  { value: 'bas', key: 'PLANNING.RISK.LOW' },
  { value: 'moyen', key: 'PLANNING.RISK.MEDIUM' },
  { value: 'élevé', key: 'PLANNING.RISK.HIGH' },
  { value: 'critique', key: 'PLANNING.RISK.CRITICAL' },
];
export const STEP_STATUSES: readonly PlanningStepStatus[] = ['pending', 'in_progress', 'done', 'blocked'];
export const STEP_TRIGGERS: readonly PlanningTrigger[] = [
  'data_collection',
  'execution',
  'anomaly_review',
  'remediation',
  'validation',
  'closure',
];

const DAY = 86_400_000;

/** 'YYYY-MM-DD' → UTC midnight in ms. Planning dates are calendar days, never shifted by the time zone. */
export function dayMs(iso: string): number {
  return Date.UTC(+iso.slice(0, 4), +iso.slice(5, 7) - 1, +iso.slice(8, 10));
}
export function isoDay(ms: number): string {
  return new Date(ms).toISOString().slice(0, 10);
}
/** Formats a calendar day in the UI language without any time-zone shift. */
export function fmtDay(
  iso: string | null | undefined,
  lang: string,
  opts: Intl.DateTimeFormatOptions = { day: '2-digit', month: '2-digit', year: 'numeric' },
): string {
  if (!iso) return '—';
  return new Date(dayMs(iso)).toLocaleDateString(lang === 'fr' ? 'fr-FR' : 'en-GB', { ...opts, timeZone: 'UTC' });
}
/** Local calendar day of a Date, as 'YYYY-MM-DD'. */
export function localIsoDay(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

export type StepError = 'NAME_REQUIRED' | 'NAME_TOO_LONG' | 'END_BEFORE_START';

/** Mirrors the back-end PlanningStep validation (name 1..200, start ≤ end). */
export function stepError(step: PlanningStep): StepError | null {
  const name = step.name.trim();
  if (!name) return 'NAME_REQUIRED';
  if (name.length > 200) return 'NAME_TOO_LONG';
  if (step.start_date && step.end_date && step.end_date < step.start_date) return 'END_BEFORE_START';
  return null;
}

/** Returns a new array with step `index` moved by `delta` (no-op at the bounds). */
export function moveStep<T>(steps: readonly T[], index: number, delta: -1 | 1): T[] {
  const target = index + delta;
  const copy = [...steps];
  if (target < 0 || target >= copy.length) return copy;
  [copy[index], copy[target]] = [copy[target], copy[index]];
  return copy;
}

/** Start/end of a step; a single date makes a one-day step. */
function span(step: PlanningStep): [string, string] | null {
  const start = step.start_date || step.end_date;
  const end = step.end_date || step.start_date;
  return start && end ? [start, end] : null;
}

export interface GanttBar {
  step: PlanningStep;
  left: number;
  width: number;
}
export interface GanttLayout {
  start: string;
  end: string;
  bars: GanttBar[];
  undated: PlanningStep[];
  /** Percentages from the left for the first day of each month in the range. */
  months: { day: string; left: number }[];
  today: number | null;
}

/** Percent-based Gantt geometry; null when no step has a date. */
export function ganttLayout(steps: readonly PlanningStep[], today: string): GanttLayout | null {
  const dated = steps.map((s) => ({ step: s, span: span(s) }));
  const ranges = dated.flatMap((d) => (d.span ? [dayMs(d.span[0]), dayMs(d.span[1])] : []));
  if (!ranges.length) return null;
  const min = Math.min(...ranges);
  const max = Math.max(...ranges);
  const days = (max - min) / DAY + 1;
  const pct = (ms: number) => ((ms - min) / DAY / days) * 100;

  const months: { day: string; left: number }[] = [];
  const first = new Date(min);
  for (let m = first.getUTCMonth(); ; m++) {
    const ms = Math.max(Date.UTC(first.getUTCFullYear(), m, 1), min);
    if (ms > max) break;
    months.push({ day: isoDay(ms), left: pct(ms) });
  }
  const t = dayMs(today);
  return {
    start: isoDay(min),
    end: isoDay(max),
    bars: dated
      .filter((d) => d.span)
      .map((d) => {
        const [s, e] = d.span!;
        return { step: d.step, left: pct(dayMs(s)), width: ((dayMs(e) - dayMs(s)) / DAY + 1) / days * 100 };
      }),
    undated: dated.filter((d) => !d.span).map((d) => d.step),
    months,
    today: t >= min && t <= max ? pct(t) + 50 / days : null,
  };
}

/** 42 ISO days (6 weeks, Monday first) covering the month of `year`/`month` (0-based). */
export function monthGrid(year: number, month: number): string[] {
  const first = Date.UTC(year, month, 1);
  const offset = (new Date(first).getUTCDay() + 6) % 7;
  return Array.from({ length: 42 }, (_, i) => isoDay(first + (i - offset) * DAY));
}

export function stepsOnDay(steps: readonly PlanningStep[], day: string): PlanningStep[] {
  return steps.filter((s) => {
    const r = span(s);
    return !!r && r[0] <= day && day <= r[1];
  });
}

/** One CSV cell: quoted when needed, formula prefixes neutralised for spreadsheet safety. */
export function csvCell(value: unknown, sep: string): string {
  let s = value === null || value === undefined ? '' : String(value);
  if (/^[=+\-@\t\r]/.test(s)) s = `'${s}`;
  return s.includes(sep) || /["\n\r]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s;
}

export function toCsv(rows: readonly (readonly unknown[])[], sep: string): string {
  return rows.map((r) => r.map((c) => csvCell(c, sep)).join(sep)).join('\r\n');
}
