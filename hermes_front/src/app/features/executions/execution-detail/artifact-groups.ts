import { ArtifactEntry } from '../../../core/models';

/** Formats a controller opens: spreadsheets and CSV. Everything else (parquet, zip, json, logs…) is technical. */
const BUSINESS_EXTENSIONS = new Set(['xlsx', 'xlsm', 'xls', 'csv']);

export function isBusinessFile(name: string | null | undefined): boolean {
  const match = /\.([a-z0-9]+)$/i.exec((name ?? '').trim());
  return !!match && BUSINESS_EXTENSIONS.has(match[1].toLowerCase());
}

export interface ArtifactGroups {
  business: ArtifactEntry[];
  technical: ArtifactEntry[];
}

/** Business files stay in view; folders and technical formats go to a folded section. Order is kept. */
export function splitArtifacts(entries: readonly ArtifactEntry[] | null | undefined): ArtifactGroups {
  const business: ArtifactEntry[] = [];
  const technical: ArtifactEntry[] = [];
  for (const a of entries ?? []) (!a.is_dir && isBusinessFile(a.name) ? business : technical).push(a);
  return { business, technical };
}
