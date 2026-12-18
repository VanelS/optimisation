import { Json } from '../../../core/models';

/** Link between an OD run and the categorization it started (hermes_back `transform_metrics.chain` / `chained_from`). */
export interface ChainLink {
  kind: 'pending' | 'launched' | 'refused' | 'skipped' | 'from_od';
  runId: string | null;
  error: string | null;
}

const asRecord = (value: unknown): Record<string, unknown> | null =>
  value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : null;
const asText = (value: unknown): string | null => (typeof value === 'string' && value ? value : null);

export function chainLink(metrics: Json | null | undefined): ChainLink | null {
  const origin = asRecord(metrics?.['chained_from']);
  if (origin && asText(origin['run_id'])) return { kind: 'from_od', runId: asText(origin['run_id']), error: null };
  const chain = asRecord(metrics?.['chain']);
  const status = chain?.['status'];
  if (!chain) return null;
  if (status === 'pending' || status === 'launching') return { kind: 'pending', runId: null, error: null };
  if (status === 'launched' || status === 'refused' || status === 'skipped') {
    return { kind: status, runId: asText(chain['run_id']), error: asText(chain['error']) };
  }
  return null;
}
