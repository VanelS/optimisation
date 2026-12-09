/** Pure display helpers. `lang` is the UI language ('fr' | 'en'). */

export type Lang = 'fr' | 'en' | string;
const locale = (lang: Lang) => (lang === 'fr' ? 'fr-FR' : 'en-GB');

function toDate(value: string | number | Date | null | undefined): Date | null {
  if (value === null || value === undefined || value === '') return null;
  const d = value instanceof Date ? value : new Date(value);
  return Number.isNaN(d.getTime()) ? null : d;
}

/** 09/12/2026 */
export function fmtDate(value: string | number | Date | null | undefined, lang: Lang = 'en'): string {
  const d = toDate(value);
  return d ? d.toLocaleDateString(locale(lang), { day: '2-digit', month: '2-digit', year: 'numeric' }) : '—';
}

/** 09/12/2026 15:06 */
export function fmtDateTime(value: string | number | Date | null | undefined, lang: Lang = 'en'): string {
  const d = toDate(value);
  if (!d) return '—';
  const time = d.toLocaleTimeString(locale(lang), { hour: '2-digit', minute: '2-digit' });
  return `${fmtDate(d, lang)} ${time}`;
}

/** 2026-12-09 */
export function fmtIsoDay(value: string | number | Date | null | undefined): string {
  const d = toDate(value);
  if (!d) return '—';
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

/** "< 1 s", "44 s", "3 min 04 s", "1 h 02 min" */
export function fmtDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return '—';
  if (seconds < 1) return '< 1 s';
  const s = Math.round(seconds);
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min ${String(s % 60).padStart(2, '0')} s`;
  return `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, '0')} min`;
}

export function fmtBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes)) return '—';
  if (bytes < 1024) return `${bytes} B`;
  const units = ['KB', 'MB', 'GB'];
  let v = bytes / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v.toFixed(v < 10 ? 1 : 0)} ${units[i]}`;
}

export function fmtNumber(n: number | null | undefined, lang: Lang = 'en'): string {
  return n === null || n === undefined || !Number.isFinite(n) ? '—' : n.toLocaleString(locale(lang));
}

export function fmtPct(n: number | null | undefined, digits = 1): string {
  return n === null || n === undefined || !Number.isFinite(n) ? '—' : `${n.toFixed(digits)}%`;
}

/** "section_mgr_missing" → "Section mgr missing" */
export function humanize(key: string | null | undefined): string {
  if (!key) return '';
  const s = key.replace(/[_-]+/g, ' ').trim();
  return s.charAt(0).toUpperCase() + s.slice(1);
}

/** Initials for avatars: "Hamza Ouhssaine" → "HO". */
export function initials(name: string | null | undefined): string {
  if (!name) return '?';
  const parts = name.replace(/@.*$/, '').split(/[\s._]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? '') + (parts.length > 1 ? parts[parts.length - 1][0] : '')).toUpperCase() || '?';
}
