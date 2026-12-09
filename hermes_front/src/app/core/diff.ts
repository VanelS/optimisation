export type DiffOp = 'same' | 'add' | 'del';

export interface DiffLine {
  op: DiffOp;
  text: string;
}

/** Above this many lines on either side the O(n·m) LCS table is skipped. */
export const DIFF_LCS_LIMIT = 1500;

const toLines = (text: string): string[] => (text === '' ? [] : text.split('\n'));

/** True when `diffLines` would fall back to remove-all/add-all. */
export function isDiffFallback(before: string, after: string): boolean {
  return before !== after && (toLines(before).length > DIFF_LCS_LIMIT || toLines(after).length > DIFF_LCS_LIMIT);
}

/**
 * Line diff by longest common subsequence (deletions listed before insertions at each change).
 * Above DIFF_LCS_LIMIT lines on either side it falls back to "remove all, add all".
 */
export function diffLines(before: string, after: string): DiffLine[] {
  const a = toLines(before);
  const b = toLines(after);
  if (before === after) return a.map((text) => ({ op: 'same', text }));
  if (a.length > DIFF_LCS_LIMIT || b.length > DIFF_LCS_LIMIT) {
    return [...a.map((text): DiffLine => ({ op: 'del', text })), ...b.map((text): DiffLine => ({ op: 'add', text }))];
  }

  const n = a.length;
  const m = b.length;
  // lcs[i][j] = LCS length of a[i..] and b[j..]; values fit in 16 bits under the limit.
  const lcs = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      lcs[i][j] = a[i] === b[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
    }
  }

  const out: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (a[i] === b[j]) {
      out.push({ op: 'same', text: a[i] });
      i++;
      j++;
    } else if (lcs[i + 1][j] >= lcs[i][j + 1]) {
      out.push({ op: 'del', text: a[i++] });
    } else {
      out.push({ op: 'add', text: b[j++] });
    }
  }
  while (i < n) out.push({ op: 'del', text: a[i++] });
  while (j < m) out.push({ op: 'add', text: b[j++] });
  return out;
}
