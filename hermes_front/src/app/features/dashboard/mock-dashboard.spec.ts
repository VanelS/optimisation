import { controllerDashboard, managerDashboard } from '../../core/mock/mock-dashboard';

describe('dashboard mock data', () => {
  it('reproduces the reference controller board for the current closing', () => {
    const d = controllerDashboard('2026-11');
    expect(d.kpis).toEqual({ assigned: 6, ko_to_judge: 0, due_48h: 5, runs_30d: 36 });
    expect(d.today.map((r) => r.status)).toEqual(['late', 'late', 'late', 'late', 'in_progress']);
    expect(d.all.length).toBe(6);
    expect(d.anomalies).toBeNull();
    expect(d.today[0].last_run?.run_id).toBe('01M91320GJDR7Q');
  });

  it('exposes anomalies on the previous closing', () => {
    const a = controllerDashboard('2026-10').anomalies;
    expect(a?.run_id).toBeTruthy();
    expect(a?.by_rule.reduce((n, r) => n + r.count, 0)).toBe(235);
  });

  it('keeps manager figures consistent with the rows', () => {
    const d = managerDashboard('2026-11');
    expect(d.kpis.planned).toBe(d.rows.length);
    expect(d.team.reduce((n, t) => n + t.assigned, 0)).toBe(d.rows.length);
    expect(d.alerts.map((a) => a.kind)).toContain('ko_unjudged');
    expect(d.milestones.length).toBeGreaterThan(0);
  });
});
