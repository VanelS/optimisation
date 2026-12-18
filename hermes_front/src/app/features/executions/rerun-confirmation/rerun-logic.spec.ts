import { RerunContext, RerunSourceContext } from '../../../core/models';
import {
  MAPPING_SOURCE,
  SourceChoice,
  buildRerunRequest,
  confirmedRerunRequest,
  defaultChoice,
  dryRunSources,
  globalBlockers,
  requiredAcks,
  sourceProblem,
  rerunIdempotencyKey,
  clearRerunKey,
} from './rerun-logic';

const src = (over: Partial<RerunSourceContext>): RerunSourceContext => ({
  source_name: 's',
  required: true,
  mode: 'excel',
  required_sheets: [],
  physical_source: 's',
  historical_selected: true,
  filename: 'f.xlsx',
  state: 'available',
  ...over,
});

const ctx: RerunContext = {
  parent_run_id: 'R1',
  control_id: 'section_setting',
  control_version: 'v003',
  control_date: '2026-11-30',
  context_token: 'a'.repeat(64),
  sources: [
    src({ source_name: 'setting' }),
    src({ source_name: 'rpg_fdi', state: 'unverifiable' }),
    src({ source_name: 'book_manager', state: 'changed' }),
    src({ source_name: 'perimeters', required: false, state: 'missing', filename: null, historical_selected: false }),
  ],
  blockers: [{ code: 'source_choice_required', message: 'x', source_name: 'book_manager', requires_acknowledgement: false }],
  warnings: [
    { code: 'full_execution', message: 'x', requires_acknowledgement: true },
    { code: 'unverifiable:rpg_fdi', message: 'x', source_name: 'rpg_fdi', requires_acknowledgement: true },
    { code: 'info', message: 'x', requires_acknowledgement: false },
  ],
  replay_available: false,
};

const defaults = (): Record<string, SourceChoice> =>
  Object.fromEntries(ctx.sources.map((s) => [s.source_name, defaultChoice(s)]));

describe('rerun logic', () => {
  it('defaults to reuse when possible, replace when required, remove otherwise', () => {
    const c = defaults();
    expect(c['setting'].action).toBe('reuse');
    expect(c['rpg_fdi'].action).toBe('reuse');
    expect(c['book_manager'].action).toBe('replace');
    expect(c['perimeters'].action).toBe('remove');
  });

  it('requires acknowledging global warnings and those of reused unverifiable sources', () => {
    const c = defaults();
    expect(requiredAcks(ctx, c)).toEqual(['full_execution', 'unverifiable:rpg_fdi']);
    c['rpg_fdi'] = { action: 'replace', filename: 'new.xlsx', valid: true };
    expect(requiredAcks(ctx, c)).toEqual(['full_execution']);
  });

  it('reports source problems until a validated replacement is uploaded', () => {
    const changed = ctx.sources[2];
    expect(sourceProblem(changed, { action: 'reuse', filename: null, valid: null })).toBe('EXECUTIONS.RERUN_FORM.ERR_NOT_REUSABLE');
    expect(sourceProblem(changed, { action: 'replace', filename: null, valid: null })).toBe('EXECUTIONS.RERUN_FORM.ERR_UPLOAD');
    expect(sourceProblem(changed, { action: 'replace', filename: 'b.xlsx', valid: false })).toBe('EXECUTIONS.RERUN_FORM.ERR_INVALID');
    expect(sourceProblem(changed, { action: 'remove', filename: null, valid: null })).toBe('EXECUTIONS.RERUN_FORM.ERR_REQUIRED');
    expect(sourceProblem(changed, { action: 'replace', filename: 'b.xlsx', valid: true })).toBeNull();
    expect(globalBlockers(ctx)).toEqual([]);
  });

  it('builds the request with one explicit choice per source and only known acknowledgements', () => {
    const c = defaults();
    c['book_manager'] = { action: 'replace', filename: 'book_manager_v2.xlsx', valid: true };
    const req = buildRerunRequest(ctx, c, new Set(['full_execution', 'unverifiable:rpg_fdi', 'bogus']), '', null, 'k');
    expect(req).toEqual({
      idempotency_key: 'k',
      context_token: ctx.context_token,
      control_date: null,
      sources: {
        setting: { action: 'reuse' },
        rpg_fdi: { action: 'reuse' },
        book_manager: { action: 'replace', filename: 'book_manager_v2.xlsx' },
        perimeters: { action: 'remove' },
      },
      acknowledged_warnings: ['full_execution', 'unverifiable:rpg_fdi'],
      rules_source: null,
    });
    expect(dryRunSources(ctx, c, null)).toEqual({ setting: 'f.xlsx', rpg_fdi: 'f.xlsx', book_manager: 'book_manager_v2.xlsx' });
  });

  it('confirming the rerun acknowledges exactly the warnings the server requires (no checkbox)', () => {
    const choices = defaults();
    const req = confirmedRerunRequest(ctx, choices, '2026-11-30', null, 'k1');
    expect(req.acknowledged_warnings).toEqual(requiredAcks(ctx, choices));
    expect(req.acknowledged_warnings).toEqual(['full_execution', 'unverifiable:rpg_fdi']);
    // A replaced source is no longer unverifiable: its warning is not sent.
    const replaced = { ...choices, rpg_fdi: { action: 'replace' as const, filename: 'new.xlsx', valid: true } };
    expect(confirmedRerunRequest(ctx, replaced, null, null, 'k2').acknowledged_warnings).toEqual(['full_execution']);
  });

  it('drops the mapping source for inline categorization reruns', () => {
    const cat: RerunContext = {
      ...ctx,
      control_id: 'manual_entries_categorization',
      rules_source: 'mapping',
      sources: [src({ source_name: 'synthese_od' }), src({ source_name: MAPPING_SOURCE })],
      blockers: [],
      warnings: [],
    };
    const c = Object.fromEntries(cat.sources.map((s) => [s.source_name, defaultChoice(s)]));
    expect(Object.keys(buildRerunRequest(cat, c, new Set(), null, 'inline', 'k').sources)).toEqual(['synthese_od']);
    expect(buildRerunRequest(cat, c, new Set(), null, 'mapping', 'k').rules_source).toBe('mapping');
  });
});

describe('rerunIdempotencyKey', () => {
  const store = () => {
    const m = new Map<string, string>();
    return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k) };
  };

  it('reuses the stored key for the same run and payload, across component instances', () => {
    const s = store();
    let n = 0;
    const next = () => `k${++n}`;
    expect(rerunIdempotencyKey('R1', '{"a":1}', s, next)).toBe('k1');
    expect(rerunIdempotencyKey('R1', '{"a":1}', s, next)).toBe('k1');
  });

  it('issues a new key when the payload changes, and after clearRerunKey', () => {
    const s = store();
    let n = 0;
    const next = () => `k${++n}`;
    rerunIdempotencyKey('R1', '{"a":1}', s, next);
    expect(rerunIdempotencyKey('R1', '{"a":2}', s, next)).toBe('k2');
    clearRerunKey('R1', s);
    expect(rerunIdempotencyKey('R1', '{"a":2}', s, next)).toBe('k3');
  });
});
