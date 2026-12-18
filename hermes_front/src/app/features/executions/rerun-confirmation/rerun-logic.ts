import { RerunContext, RerunIssue, RerunRequest, RerunSourceContext, RulesSource } from '../../../core/models';

export type SourceAction = 'reuse' | 'replace' | 'remove';

export interface SourceChoice {
  action: SourceAction;
  /** Uploaded input reference (replace only). */
  filename: string | null;
  /** validate-source outcome for the uploaded file; null = not validated yet. */
  valid: boolean | null;
}

/** Ignored by inline categorization runs (hermes_back reruns.py MAPPING_SOURCE). */
export const MAPPING_SOURCE = 'mapping_categorization';

export const canReuse = (s: RerunSourceContext): boolean =>
  (s.state === 'available' || s.state === 'unverifiable') && !!s.filename;

export function defaultChoice(s: RerunSourceContext): SourceChoice {
  const action: SourceAction = canReuse(s) ? 'reuse' : s.required ? 'replace' : 'remove';
  return { action, filename: null, valid: null };
}

/** Sources that need an explicit choice (inline categorization drops the mapping source). */
export function activeSources(ctx: RerunContext, rulesSource: RulesSource | null): RerunSourceContext[] {
  return ctx.sources.filter((s) => !(rulesSource === 'inline' && s.source_name === MAPPING_SOURCE));
}

/** Warning codes the user must acknowledge: global ones, plus "unverifiable" ones of reused sources. */
export function requiredAcks(ctx: RerunContext, choices: Record<string, SourceChoice>): string[] {
  return ctx.warnings
    .filter((w) => w.requires_acknowledgement && (!w.source_name || choices[w.source_name]?.action === 'reuse'))
    .map((w) => w.code);
}

/** Blockers that no source choice can repair. */
export const globalBlockers = (ctx: RerunContext): RerunIssue[] => ctx.blockers.filter((b) => !b.source_name);

/** i18n key of what prevents this source choice from being submitted, or null. */
export function sourceProblem(s: RerunSourceContext, c: SourceChoice | undefined): string | null {
  if (!c) return 'EXECUTIONS.RERUN_FORM.ERR_CHOICE';
  if (c.action === 'reuse' && !canReuse(s)) return 'EXECUTIONS.RERUN_FORM.ERR_NOT_REUSABLE';
  if (c.action === 'remove' && s.required) return 'EXECUTIONS.RERUN_FORM.ERR_REQUIRED';
  if (c.action === 'replace' && !c.filename) return 'EXECUTIONS.RERUN_FORM.ERR_UPLOAD';
  if (c.action === 'replace' && c.valid === false) return 'EXECUTIONS.RERUN_FORM.ERR_INVALID';
  return null;
}

export function buildRerunRequest(
  ctx: RerunContext,
  choices: Record<string, SourceChoice>,
  acknowledged: ReadonlySet<string>,
  controlDate: string | null,
  rulesSource: RulesSource | null,
  idempotencyKey: string,
): RerunRequest {
  const sources: RerunRequest['sources'] = {};
  for (const s of activeSources(ctx, rulesSource)) {
    const c = choices[s.source_name];
    sources[s.source_name] = c.action === 'replace' ? { action: 'replace', filename: c.filename } : { action: c.action };
  }
  return {
    idempotency_key: idempotencyKey,
    context_token: ctx.context_token,
    control_date: controlDate || null,
    sources,
    acknowledged_warnings: requiredAcks(ctx, choices).filter((code) => acknowledged.has(code)),
    rules_source: ctx.rules_source ? rulesSource : null,
  };
}

/**
 * The request sent by "Confirmer la relance": confirming acknowledges the warnings the server requires
 * (the page shows no checkbox and no warning message).
 */
export function confirmedRerunRequest(
  ctx: RerunContext,
  choices: Record<string, SourceChoice>,
  controlDate: string | null,
  rulesSource: RulesSource | null,
  idempotencyKey: string,
): RerunRequest {
  return buildRerunRequest(ctx, choices, new Set(requiredAcks(ctx, choices)), controlDate, rulesSource, idempotencyKey);
}

/** Files referenced by a dry run of the current choices (removed sources are left out). */
export function dryRunSources(ctx: RerunContext, choices: Record<string, SourceChoice>, rulesSource: RulesSource | null): Record<string, string> {
  const out: Record<string, string> = {};
  for (const s of activeSources(ctx, rulesSource)) {
    const c = choices[s.source_name];
    const file = c?.action === 'reuse' ? s.filename : c?.action === 'replace' ? c.filename : null;
    if (file) out[s.source_name] = file;
  }
  return out;
}

type KeyStore = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;
const rerunKeyName = (runId: string) => `hermes-rerun-key:${runId}`;

/**
 * Idempotency key for a rerun submission, kept in sessionStorage: a retry after a timeout,
 * a reopened modal or a reload replays the same key, so the server never starts two reruns.
 */
export function rerunIdempotencyKey(runId: string, body: string, store: KeyStore, newKey: () => string): string {
  try {
    const saved = JSON.parse(store.getItem(rerunKeyName(runId)) ?? 'null') as { body?: string; key?: string } | null;
    if (saved?.body === body && saved.key) return saved.key;
  } catch {
    // Corrupt entry: fall through and issue a new key.
  }
  const key = newKey();
  store.setItem(rerunKeyName(runId), JSON.stringify({ body, key }));
  return key;
}

export function clearRerunKey(runId: string, store: KeyStore): void {
  store.removeItem(rerunKeyName(runId));
}
