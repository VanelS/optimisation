/**
 * Several files dropped at once (a whole folder): which declared source does each one feed?
 * Pure and deterministic: a score from the words of the file name against the words of the source name.
 */

export type MatchConfidence = 'sure' | 'check' | 'none';

export interface FileMatch {
  /** Index of the file in the list given to matchFiles. */
  index: number;
  fileName: string;
  /** Declared source the file goes to, or null when nothing fits (the user picks one or ignores the file). */
  source: string | null;
  score: number;
  confidence: MatchConfidence;
  /** Extension not accepted by the upload: shown, never sent. */
  unsupported: boolean;
}

const SURE = 0.85;
const CHECK = 0.5;
/** Words that say nothing about which source a file is: dates, versions, "export", "final"… */
const NOISE = new Set(['export', 'extract', 'extraction', 'final', 'copy', 'copie', 'v', 'version', 'data', 'file', 'fichier', 'new']);

/** Plural and case folded, accents removed: "Account_List-2026-11.xlsx" → ["account", "list"]. */
export function nameTokens(name: string): string[] {
  const base = name.replace(/\.[^.]+$/, '');
  return base
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/([a-z])([A-Z])/g, '$1 $2')
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter((t) => t && !/^\d+$/.test(t) && !/^v\d+$/.test(t) && !NOISE.has(t))
    .map((t) => (t.length > 3 && t.endsWith('s') && !t.endsWith('ss') ? t.slice(0, -1) : t));
}

/** Similarity of two words, 0..1 (Levenshtein), so "entrie" still meets "entry" and "acount" meets "account". */
function wordSimilarity(a: string, b: string): number {
  if (a === b) return 1;
  if (a.length > 3 && b.length > 3 && (a.startsWith(b) || b.startsWith(a))) return 0.9;
  const d: number[] = Array.from({ length: b.length + 1 }, (_, j) => j);
  for (let i = 1; i <= a.length; i++) {
    let prev = d[0];
    d[0] = i;
    for (let j = 1; j <= b.length; j++) {
      const tmp = d[j];
      d[j] = Math.min(d[j] + 1, d[j - 1] + 1, prev + (a[i - 1] === b[j - 1] ? 0 : 1));
      prev = tmp;
    }
  }
  return 1 - d[b.length] / Math.max(a.length, b.length);
}

/**
 * How well a file name fits a source name, 0..1: each word of the source must be found in the file name
 * (best similar word), and a file name full of other words is slightly penalised.
 */
export function matchScore(fileName: string, sourceName: string): number {
  const source = nameTokens(sourceName);
  const file = nameTokens(fileName);
  if (!source.length || !file.length) return 0;
  const covered = source.map((s) => Math.max(...file.map((f) => wordSimilarity(s, f))));
  const coverage = covered.reduce((a, b) => a + (b >= 0.75 ? b : 0), 0) / source.length;
  const extra = Math.max(0, file.length - source.length);
  return Math.max(0, coverage - extra * 0.04);
}

/**
 * One source per file and one file per source: the best pairs are taken first, so two files never
 * land on the same source and a strong match is never stolen by a weaker one.
 */
export function matchFiles(fileNames: string[], sources: string[], accepted: string[]): FileMatch[] {
  const supported = (n: string) => accepted.includes(n.slice(n.lastIndexOf('.')).toLowerCase());
  const pairs: { index: number; source: string; score: number }[] = [];
  fileNames.forEach((name, index) => {
    if (!supported(name)) return;
    for (const source of sources) {
      const score = matchScore(name, source);
      if (score >= CHECK) pairs.push({ index, source, score });
    }
  });
  pairs.sort((a, b) => b.score - a.score || a.index - b.index);
  const byFile = new Map<number, { source: string; score: number }>();
  const taken = new Set<string>();
  for (const p of pairs) {
    if (byFile.has(p.index) || taken.has(p.source)) continue;
    byFile.set(p.index, p);
    taken.add(p.source);
  }
  return fileNames.map((fileName, index) => {
    const hit = byFile.get(index);
    const score = hit ? Math.round(hit.score * 100) / 100 : 0;
    return {
      index,
      fileName,
      source: hit?.source ?? null,
      score,
      confidence: !hit ? 'none' : score >= SURE ? 'sure' : 'check',
      unsupported: !supported(fileName),
    };
  });
}

/** Files of a dropped folder, read recursively (DataTransferItem.webkitGetAsEntry). */
export async function filesFromDrop(items: DataTransferItemList | null | undefined, fallback: FileList | null | undefined): Promise<File[]> {
  const entries = items ? [...items].map((i) => i.webkitGetAsEntry?.()).filter((e): e is FileSystemEntry => !!e) : [];
  if (!entries.length) return fallback ? [...fallback] : [];
  const out: File[] = [];
  const walk = async (entry: FileSystemEntry): Promise<void> => {
    if (entry.isFile) {
      out.push(await new Promise<File>((resolve, reject) => (entry as FileSystemFileEntry).file(resolve, reject)));
    } else if (entry.isDirectory) {
      const reader = (entry as FileSystemDirectoryEntry).createReader();
      let batch: FileSystemEntry[];
      do {
        batch = await new Promise<FileSystemEntry[]>((resolve, reject) => reader.readEntries(resolve, reject));
        for (const child of batch) await walk(child);
      } while (batch.length);
    }
  };
  for (const entry of entries) await walk(entry);
  return out;
}
