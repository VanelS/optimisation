import { previousMonth } from '../../services/period.service';
import {
  ControlOwner,
  ControllerDashboardResponse,
  ManagerAlert,
  ManagerDashboardResponse,
  MilestoneItem,
  OccRow,
  PrimaryAction,
  TeamMemberProgress,
} from '../api/dashboard-api.service';
import { fmtIsoDay } from '../format';
import { MOCK_CONTROLS, MOCK_EXECUTIONS, MOCK_TODAY, MOCK_USER } from './fixtures';
import { MockRoute, fail } from './mock-types';

/** Mock routes owned by the dashboard area. Mirrors hermes_back/app/api/dashboard.py and closing.py. */

const ME: ControlOwner = { sub: MOCK_USER.sub ?? 'u-0001', name: MOCK_USER.name ?? 'Camille Durand' };
const LEA: ControlOwner = { sub: 'u-0002', name: 'Léa Bernard' };
const MARC: ControlOwner = { sub: 'u-0003', name: 'Marc Petit' };
const NADIA: ControlOwner = { sub: 'u-0004', name: 'Nadia Benali' };

/** The closing being worked on at MOCK_TODAY. */
const CURRENT = previousMonth(MOCK_TODAY);
const TODAY = fmtIsoDay(MOCK_TODAY);
const LIMIT_48H = fmtIsoDay(new Date(MOCK_TODAY.getTime() + 2 * 86_400_000));
const RUNS_30D = 36; // figure of the reference screen; fixtures hold only a sample of runs
const PERIOD_RE = /^\d{4}-\d{2}$/;

interface Seed {
  control_id: string;
  day: number; // due day in the month after the closing period
  status: string;
  owner: ControlOwner;
  ko?: number;
  /** undefined: latest run before the due date; null: never run. */
  run?: string | null;
}

const nthRun = (controlId: string, i: number) =>
  MOCK_EXECUTIONS.filter((e) => e.control_id === controlId)[i]?.run_id ?? null;

// Current closing, as on the reference screen: 4 late + 1 in progress today, 6 assigned.
const MINE: Seed[] = [
  { control_id: 'section_setting', day: 4, status: 'late', owner: ME, run: '01M91320GJDR7Q' },
  { control_id: 'manual_entries_categorization', day: 6, status: 'late', owner: ME, run: nthRun('manual_entries_categorization', 2) },
  { control_id: 'od_data_generation', day: 7, status: 'late', owner: ME, run: '01M97XTCGK64' },
  { control_id: 'manual_entries_categorization', day: 7, status: 'late', owner: ME, run: nthRun('manual_entries_categorization', 3) },
  { control_id: 'manual_entries_categorization', day: 9, status: 'in_progress', owner: ME, run: '01M9EXCAT001' },
  { control_id: 'section_parameterization', day: 18, status: 'planned', owner: ME, run: null },
];
const TEAM: Seed[] = [
  { control_id: 'section_setting', day: 5, status: 'to_judge', owner: MARC, ko: 235, run: '01M7PZE8RK2A' },
  { control_id: 'manual_entries_categorization', day: 3, status: 'blocked', owner: MARC, run: nthRun('manual_entries_categorization', 6) },
  { control_id: 'od_data_generation', day: 4, status: 'validated', owner: LEA, run: nthRun('od_data_generation', 1) },
  { control_id: 'manual_entries_categorization', day: 8, status: 'done', owner: LEA, run: nthRun('manual_entries_categorization', 5) },
  { control_id: 'section_parameterization', day: 10, status: 'open', owner: NADIA, run: null },
  { control_id: 'section_setting', day: 15, status: 'planned', owner: NADIA, run: null },
];

function shiftMonth(period: string, n: number): string {
  const [y, m] = period.split('-').map(Number);
  const d = new Date(y, m - 1 + n, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

/** Past closings are finished, except one judgement left over from the previous one. */
function seedsFor(period: string): Seed[] {
  if (period >= CURRENT) return [...MINE, ...TEAM];
  const closed = [...MINE, ...TEAM].map((s): Seed => ({
    ...s,
    status: s.owner === ME ? 'done' : 'validated',
    ko: 0,
    run: undefined,
  }));
  if (period === shiftMonth(CURRENT, -1)) {
    closed[0] = { ...closed[0], status: 'to_judge', ko: 235, run: nthRun('section_setting', 3) };
  }
  return closed;
}

function primaryAction(status: string): PrimaryAction {
  if (status === 'to_judge') return 'judge';
  if (['open', 'late', 'planned'].includes(status)) return 'run';
  if (status === 'blocked') return 'rerun';
  if (status === 'done') return 'validate';
  return 'view';
}

function rowsFor(period: string): OccRow[] {
  const dueMonth = shiftMonth(period, 1);
  const [y, m] = period.split('-').map(Number);
  const label = new Date(y, m - 1, 1).toLocaleDateString('fr-FR', { month: 'long', year: 'numeric' });
  return seedsFor(period).map((s, i) => {
    const ctl = MOCK_CONTROLS.find((c) => c.control_id === s.control_id);
    const due = `${dueMonth}-${String(s.day).padStart(2, '0')}`;
    const runId =
      s.run !== undefined
        ? s.run
        : (MOCK_EXECUTIONS.filter(
            (e) => e.control_id === s.control_id && e.status !== 'running' && (e.started_at ?? '') <= `${due}T23:59`,
          ).sort((a, b) => (b.started_at ?? '').localeCompare(a.started_at ?? ''))[0]?.run_id ?? null);
    const run = runId ? MOCK_EXECUTIONS.find((e) => e.run_id === runId) : undefined;
    return {
      occurrence_id: Number(period.replace('-', '')) * 100 + i,
      control_id: s.control_id,
      name: ctl?.label ?? s.control_id,
      version: run?.control_version ?? ctl?.champion ?? null,
      frequency: ctl?.periodicity ?? 'monthly',
      period_key: period,
      period_label: label.charAt(0).toUpperCase() + label.slice(1),
      status: s.status,
      ko_unjudged: s.ko ?? 0,
      due_at: due,
      owner: s.owner,
      last_run: run ? { run_id: run.run_id, at: run.started_at ?? '', status: run.status } : null,
      primary_action: primaryAction(s.status),
    };
  });
}

export function controllerDashboard(period: string): ControllerDashboardResponse {
  const all = rowsFor(period).filter((r) => r.owner.sub === ME.sub);
  const today = all.filter(
    (r) => ['open', 'to_judge', 'blocked', 'late'].includes(r.status) || r.due_at <= LIMIT_48H,
  );
  const withKo = all.find((r) => r.ko_unjudged > 0 && r.last_run);
  const ko = withKo?.ko_unjudged ?? 0;
  const half = Math.round(ko * 0.5);
  const third = Math.round(ko * 0.35);
  return {
    period,
    kpis: {
      assigned: all.length,
      ko_to_judge: all.reduce((n, r) => n + r.ko_unjudged, 0),
      due_48h: all.filter((r) => r.due_at <= LIMIT_48H && r.status !== 'done').length,
      runs_30d: RUNS_30D,
    },
    today,
    all,
    this_week: [],
    anomalies: withKo?.last_run
      ? {
          occurrence_id: withKo.occurrence_id,
          run_id: withKo.last_run.run_id,
          control_id: withKo.control_id,
          by_rule: [
            { rule: 'section_manager_missing', count: half },
            { rule: 'expected_service_mismatch', count: third },
            { rule: 'financing_tick_inconsistent', count: ko - half - third },
          ],
        }
      : null,
  };
}

const MILESTONE_SEEDS = [
  ['Source data loaded', 2],
  ['Controls executed', 5],
  ['Anomalies judged', 8],
  ['Closing signed off', 10],
] as const;
const milestones = new Map<string, MilestoneItem[]>();

/** Mutable per-period list, created on first read (PUT edits it); ids encode the period: 2026-11 → 2026110… */
function milestonesFor(period: string): MilestoneItem[] {
  let list = milestones.get(period);
  if (!list) {
    const dueMonth = shiftMonth(period, 1);
    list = MILESTONE_SEEDS.map(([label, day], i) => ({
      id: Number(period.replace('-', '')) * 10 + i,
      period,
      label,
      due_date: `${dueMonth}-${String(day).padStart(2, '0')}`,
      status: period < CURRENT || i === 0 ? 'done' : 'pending',
      sort_order: i + 1,
    }));
    milestones.set(period, list);
  }
  return list;
}

export function managerDashboard(period: string): ManagerDashboardResponse {
  const rows = rowsFor(period);
  const count = (...statuses: string[]) => rows.filter((r) => statuses.includes(r.status)).length;
  const done = count('done', 'validated');

  const byFreq = new Map<string, { planned: number; done: number }>();
  const team = new Map<string, TeamMemberProgress>();
  const alerts: ManagerAlert[] = [];
  for (const r of rows) {
    const f = byFreq.get(r.frequency) ?? { planned: 0, done: 0 };
    f.planned++;
    if (r.status === 'done' || r.status === 'validated') f.done++;
    byFreq.set(r.frequency, f);

    const key = r.owner.sub ?? r.owner.name;
    const t = team.get(key) ?? { owner: r.owner, assigned: 0, done: 0, ko_to_judge: 0, late: 0 };
    t.assigned++;
    if (r.status === 'done' || r.status === 'validated') t.done++;
    t.ko_to_judge += r.ko_unjudged;
    if (r.status === 'late') t.late++;
    team.set(key, t);

    const base = { control_id: r.control_id, owner: r.owner };
    if (r.status === 'late') {
      alerts.push({ ...base, kind: 'late', message: `Échéance dépassée pour le contrôle ${r.name}`, action: r.last_run ? 'rerun' : 'open' });
    } else if (r.status === 'blocked') {
      alerts.push({ ...base, kind: 'blocked', message: `Dernière exécution en échec sur le contrôle ${r.name}`, action: 'rerun' });
    } else if (r.ko_unjudged > 0) {
      alerts.push({ ...base, kind: 'ko_unjudged', message: `${r.ko_unjudged} KO à juger sur le contrôle ${r.name}`, action: 'judge' });
    }
  }

  const inProgress = count('in_progress');
  const blockedOrLate = count('blocked', 'late');
  return {
    period,
    kpis: {
      planned: rows.length,
      done,
      in_progress: inProgress,
      blocked_or_late: blockedOrLate,
      ko_to_judge: rows.reduce((n, r) => n + r.ko_unjudged, 0),
      progress_pct: rows.length ? Math.round((done / rows.length) * 100) : 0,
      to_validate: count('done'), // mock: every control requires validation
    },
    progress: { done, in_progress: inProgress, blocked: blockedOrLate, todo: count('open', 'planned', 'to_run') },
    by_frequency: [...byFreq].map(([frequency, f]) => ({ frequency, ...f })),
    milestones: milestonesFor(period),
    alerts,
    team: [...team.values()],
    rows,
    this_week: [],
  };
}

function periodParam(value: string | null, required: boolean): string | null {
  if (value === null) return required ? null : CURRENT;
  return PERIOD_RE.test(value) ? value : null;
}

export const dashboardMocks: MockRoute[] = [
  {
    method: 'GET',
    path: /^\/dashboard\/controller$/,
    handle: ({ query }) => {
      const period = periodParam(query.get('period'), false);
      return period ? controllerDashboard(period) : fail(422, 'period must be YYYY-MM');
    },
  },
  {
    method: 'GET',
    path: /^\/dashboard\/manager$/,
    handle: ({ query }) => {
      if (MOCK_USER.role !== 'manager' && MOCK_USER.role !== 'admin') {
        return fail(404, 'Le tableau de bord Manager est réservé aux managers et administrateurs.');
      }
      const period = periodParam(query.get('period'), false);
      return period ? managerDashboard(period) : fail(422, 'period must be YYYY-MM');
    },
  },
  {
    method: 'GET',
    path: /^\/closing\/milestones$/,
    handle: ({ query }) => {
      const period = periodParam(query.get('period'), true);
      return period ? milestonesFor(period) : fail(422, 'period is required (YYYY-MM)');
    },
  },
  {
    method: 'PUT',
    path: /^\/closing\/milestones\/(\d+)$/,
    handle: ({ params: [rawId], body }) => {
      if (MOCK_USER.role !== 'manager' && MOCK_USER.role !== 'admin') {
        return fail(403, 'Seuls les managers et administrateurs peuvent modifier les jalons.');
      }
      const id = Number(rawId);
      const m = [...milestones.values()].flat().find((x) => x.id === id);
      if (!m) return fail(404, 'Jalon introuvable');
      for (const k of ['label', 'due_date', 'status', 'sort_order'] as const) {
        if (body?.[k] !== undefined && body[k] !== null) (m as unknown as Record<string, unknown>)[k] = body[k];
      }
      return m;
    },
  },
];
