import { DIFF_LCS_LIMIT, diffLines, isDiffFallback } from './diff';

const render = (before: string, after: string) =>
  diffLines(before, after).map((l) => (l.op === 'same' ? ' ' : l.op === 'add' ? '+' : '-') + l.text);

describe('diffLines', () => {
  it('marks identical texts as unchanged', () => {
    expect(render('a\nb', 'a\nb')).toEqual([' a', ' b']);
  });

  it('handles empty sides', () => {
    expect(render('', '')).toEqual([]);
    expect(render('', 'a\nb')).toEqual(['+a', '+b']);
    expect(render('a', '')).toEqual(['-a']);
  });

  it('finds insertions, deletions and replacements around common lines', () => {
    expect(render('a\nb\nc', 'a\nc')).toEqual([' a', '-b', ' c']);
    expect(render('a\nc', 'a\nb\nc')).toEqual([' a', '+b', ' c']);
    expect(render('a\nb\nc', 'a\nx\nc')).toEqual([' a', '-b', '+x', ' c']);
  });

  it('keeps the longest common subsequence', () => {
    expect(render('a\nb\nc\nd\ne', 'x\nb\nc\ny\ne')).toEqual(['-a', '+x', ' b', ' c', '-d', '+y', ' e']);
    expect(render('a\nb\nc', 'c\nb\na').filter((l) => l.startsWith(' '))).toHaveLength(1);
  });

  it('falls back to remove-all/add-all above the line limit', () => {
    const big = Array.from({ length: DIFF_LCS_LIMIT + 1 }, (_, i) => `line ${i}`).join('\n');
    const changed = big + '\nextra';
    const out = diffLines(big, changed);
    expect(isDiffFallback(big, changed)).toBe(true);
    expect(out.filter((l) => l.op === 'del')).toHaveLength(DIFF_LCS_LIMIT + 1);
    expect(out.filter((l) => l.op === 'add')).toHaveLength(DIFF_LCS_LIMIT + 2);
    expect(out.some((l) => l.op === 'same')).toBe(false);
  });

  it('does not fall back when large texts are identical', () => {
    const big = Array.from({ length: DIFF_LCS_LIMIT + 5 }, (_, i) => `l${i}`).join('\n');
    expect(isDiffFallback(big, big)).toBe(false);
    expect(diffLines(big, big).every((l) => l.op === 'same')).toBe(true);
  });
});
