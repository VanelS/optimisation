import { groupByPeriod } from './chat.models';

describe('groupByPeriod', () => {
  const now = new Date(2026, 11, 9, 15, 0);
  const at = (d: number, h = 10) => new Date(2026, 11, d, h).toISOString();

  it('buckets by local calendar day and sorts each bucket newest first', () => {
    const groups = groupByPeriod(
      [
        { id: 'a', updated_at: at(9, 8) },
        { id: 'b', updated_at: at(9, 14) },
        { id: 'c', updated_at: at(8, 23) },
        { id: 'd', updated_at: at(3, 0) },
        { id: 'e', updated_at: at(2, 23) },
        { id: 'f', updated_at: 'not a date' },
      ],
      now,
    );
    expect(groups.map((g) => [g.period, g.items.map((i) => i.id)])).toEqual([
      ['TODAY', ['b', 'a']],
      ['YESTERDAY', ['c']],
      ['LAST_7_DAYS', ['d']],
      ['OLDER', ['e', 'f']],
    ]);
  });

  it('omits empty periods', () => {
    expect(groupByPeriod([], now)).toEqual([]);
    expect(groupByPeriod([{ updated_at: at(1) }], now).map((g) => g.period)).toEqual(['OLDER']);
  });
});
