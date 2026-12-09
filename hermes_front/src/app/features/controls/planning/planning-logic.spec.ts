import { PlanningStep } from '../../../core/models';
import { csvCell, ganttLayout, monthGrid, moveStep, stepError, stepsOnDay, toCsv } from './planning-logic';

const step = (p: Partial<PlanningStep>): PlanningStep => ({ id: p.name ?? 'x', name: 'Step', status: 'pending', ...p });

describe('planning-logic', () => {
  it('validates name and date order like the back end', () => {
    expect(stepError(step({ name: '  ' }))).toBe('NAME_REQUIRED');
    expect(stepError(step({ name: 'x'.repeat(201) }))).toBe('NAME_TOO_LONG');
    expect(stepError(step({ start_date: '2026-12-10', end_date: '2026-12-09' }))).toBe('END_BEFORE_START');
    expect(stepError(step({ start_date: '2026-12-09', end_date: '2026-12-09' }))).toBeNull();
    expect(stepError(step({ end_date: '2026-12-09' }))).toBeNull();
  });

  it('moves steps within bounds only', () => {
    expect(moveStep(['a', 'b', 'c'], 0, 1)).toEqual(['b', 'a', 'c']);
    expect(moveStep(['a', 'b', 'c'], 2, -1)).toEqual(['a', 'c', 'b']);
    expect(moveStep(['a', 'b'], 0, -1)).toEqual(['a', 'b']);
  });

  it('lays out gantt bars in percentages of the inclusive range', () => {
    const l = ganttLayout(
      [
        step({ name: 'a', start_date: '2026-12-01', end_date: '2026-12-05' }),
        step({ name: 'b', start_date: '2026-12-06', end_date: '2026-12-10' }),
        step({ name: 'c' }),
      ],
      '2026-12-03',
    )!;
    expect(l.start).toBe('2026-12-01');
    expect(l.end).toBe('2026-12-10');
    expect(l.bars.map((b) => [b.left, b.width])).toEqual([
      [0, 50],
      [50, 50],
    ]);
    expect(l.undated.map((s) => s.name)).toEqual(['c']);
    expect(l.today).toBeCloseTo(25);
    expect(ganttLayout([step({})], '2026-12-03')).toBeNull();
  });

  it('lists month starts across a range', () => {
    const l = ganttLayout([step({ start_date: '2026-11-20', end_date: '2027-01-05' })], '2025-01-01')!;
    expect(l.months.map((m) => m.day)).toEqual(['2026-11-20', '2026-12-01', '2027-01-01']);
    expect(l.today).toBeNull();
  });

  it('builds a 6-week Monday-first month grid', () => {
    const g = monthGrid(2026, 11); // December 2026 starts on a Tuesday
    expect(g).toHaveLength(42);
    expect(g[0]).toBe('2026-11-30');
    expect(g[1]).toBe('2026-12-01');
  });

  it('finds steps active on a day, single dates included', () => {
    const steps = [step({ name: 'a', start_date: '2026-12-01', end_date: '2026-12-03' }), step({ name: 'b', end_date: '2026-12-02' })];
    expect(stepsOnDay(steps, '2026-12-02').map((s) => s.name)).toEqual(['a', 'b']);
    expect(stepsOnDay(steps, '2026-12-03').map((s) => s.name)).toEqual(['a']);
  });

  it('escapes CSV cells and neutralises formulas', () => {
    expect(csvCell('a;b', ';')).toBe('"a;b"');
    expect(csvCell('say "hi"', ',')).toBe('"say ""hi"""');
    expect(csvCell('=SUM(A1)', ',')).toBe("'=SUM(A1)");
    expect(csvCell(null, ',')).toBe('');
    expect(toCsv([['a', 'b'], ['c', null]], ',')).toBe('a,b\r\nc,');
  });
});
