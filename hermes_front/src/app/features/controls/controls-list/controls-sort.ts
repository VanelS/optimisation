import { ControlSummary } from '../../../core/models';

export type SortKey = 'last_execution' | 'label' | 'versions';
export type SortDir = 'asc' | 'desc';
export interface SortState {
  key: SortKey;
  dir: SortDir;
}

export const DEFAULT_SORT: SortState = { key: 'last_execution', dir: 'desc' };
/** Direction applied when a key is first selected. */
export const FIRST_DIR: Record<SortKey, SortDir> = { last_execution: 'desc', label: 'asc', versions: 'desc' };

/** URL form: `label` (asc) or `-label` (desc). */
export function parseSort(value: string | null | undefined): SortState {
  if (!value) return DEFAULT_SORT;
  const dir: SortDir = value.startsWith('-') ? 'desc' : 'asc';
  const key = value.replace(/^-/, '') as SortKey;
  return key in FIRST_DIR ? { key, dir } : DEFAULT_SORT;
}

export const serializeSort = (s: SortState): string => (s.dir === 'desc' ? '-' : '') + s.key;

/** Clicking the active key flips its direction; another key starts in its natural direction. */
export const nextSort = (current: SortState, key: SortKey): SortState =>
  current.key === key ? { key, dir: current.dir === 'asc' ? 'desc' : 'asc' } : { key, dir: FIRST_DIR[key] };

const fold = (s: string) =>
  s
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase();

/** Accent- and case-insensitive match on label, id and section code. */
export function filterControls(list: readonly ControlSummary[], query: string): ControlSummary[] {
  const q = fold(query.trim());
  if (!q) return [...list];
  return list.filter((c) => fold(`${c.label} ${c.control_id} ${c.section_code ?? ''}`).includes(q));
}

const lastRunTime = (c: ControlSummary) => {
  const t = Date.parse(c.last_execution?.started_at ?? '');
  return Number.isNaN(t) ? null : t;
};

/** Never-run controls always come last; ties fall back to the label. */
export function sortControls(list: readonly ControlSummary[], sort: SortState): ControlSummary[] {
  const sign = sort.dir === 'asc' ? 1 : -1;
  const byLabel = (a: ControlSummary, b: ControlSummary) => a.label.localeCompare(b.label, undefined, { sensitivity: 'base' });
  return [...list].sort((a, b) => {
    if (sort.key === 'label') return sign * byLabel(a, b);
    if (sort.key === 'versions') return sign * (a.versions.length - b.versions.length) || byLabel(a, b);
    const ta = lastRunTime(a);
    const tb = lastRunTime(b);
    if (ta === null || tb === null) return ta === tb ? byLabel(a, b) : ta === null ? 1 : -1;
    return sign * (ta - tb) || byLabel(a, b);
  });
}
