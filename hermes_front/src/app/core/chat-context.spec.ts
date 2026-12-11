import { ChatContextSummary, serializeChatContext } from './chat-context';
import { ExecutionSummary } from './models';

const execution = {
  run_id: '01M7PZE8RK2A',
  control_id: 'section_setting',
  control_version: 'v003',
  control_date: '2026-11-18',
  status: 'succeeded',
  sources: {},
  status_counts: {},
  n_rows: 5079,
  n_ok: 909,
  n_ko: 3935,
  n_pending: 235,
  n_new_ko: 12,
  excel_available: true,
  started_at: '2026-11-18T10:22:00',
  ended_at: '2026-11-18T10:22:44',
  error: null,
} as ExecutionSummary;

const summary: ChatContextSummary = {
  kpi: { total_sections: 2, n_ok: 1, n_ko: 1, n_pending: 0, conformity_pct: 50 },
  by_area: [{ area: 'Paris', total: 2, n_ko: 1, n_ok: 1, n_pending: 0 }],
  by_service: [{ service: 'HP', total: 2, n_ko: 1 }],
  by_unit_manager: [{ manager: 'H. Tanaka', total: 2, n_ko: 1 }],
  by_rule: [{ rule: 'unit_mgr_missing', n_ko: 1, pct_ko: 50 }],
  sections_compact: [
    { code: 'S1', status: 'KO', n_ko: 1, n_pending: 0, area: 'Paris', service: 'HP', unit_mgr: 'A', section_mgr: 'B', ko_rules: ['unit_mgr_missing'] },
    { code: 'S2', status: 'OK', n_ko: 0, n_pending: 0, area: 'Paris', service: 'HP', unit_mgr: 'A', section_mgr: 'B', ko_rules: [] },
  ],
  sections_total: 4879,
  sections_truncated: true,
};

describe('serializeChatContext', () => {
  it('describes the execution, its rules and the dataset summary', () => {
    const text = serializeChatContext({
      runId: execution.run_id,
      execution,
      rules: [{ rule_name: 'books_incoherent', n_ok: 10, n_ko: 2, n_total: 12, pct_ko: 16.666 }],
      summary,
    });
    expect(text).toContain('# Execution 01M7PZE8RK2A');
    expect(text).toContain('- Control: section_setting (version v003)');
    expect(text).toContain('- Rows: 5079 (OK 909, KO 3935, pending 235, new KO 12)');
    expect(text).toContain('| books_incoherent | 2 | 10 | 12 | 16.7% | - | - |');
    expect(text).toContain('conformity 50%');
    expect(text).toContain('### Sections (4879, first 2 of 4879)');
    expect(text).toContain('| S1 | KO | 1 | 0 | Paris | HP | A | B | unit_mgr_missing |');
  });

  it('is never empty, even without data', () => {
    expect(serializeChatContext({ runId: 'R1' })).toBe('# Execution R1');
    expect(serializeChatContext({ runId: 'R1', controlId: 'x' })).toBe('# Execution R1\n- Control: x');
  });

  it('flattens values so data cannot break the table layout', () => {
    const text = serializeChatContext({
      runId: 'R1',
      rules: [{ rule_name: 'a|b\n# injected', n_ok: 0, n_ko: 1, n_total: 1, pct_ko: 100 }],
    });
    expect(text).toContain('| a\\|b # injected | 1 |');
    expect(text.split('\n').some((l) => l.startsWith('# injected'))).toBe(false);
  });

  it('adds what is on screen as one JSON line that data cannot break out of', () => {
    const text = serializeChatContext({
      runId: 'R1',
      page: { results: { control: 'Manager Control', status_filter: 'KO', search: 'x\n## injected' } },
    });
    const lines = text.split('\n');
    expect(lines).toContain('## On screen now');
    expect(lines[lines.length - 1]).toBe('{"results":{"control":"Manager Control","status_filter":"KO","search":"x\\n## injected"}}');
    expect(lines.some((l) => l.startsWith('## injected'))).toBe(false);
    expect(serializeChatContext({ runId: 'R1', page: {} })).toBe('# Execution R1');
  });

  it('keeps the chosen documents apart from the control data, one unbreakable line each', () => {
    const text = serializeChatContext({
      runId: 'R1',
      documents: [{ name: 'manager.eml', text: 'Section 2F1\n## injected', truncated: false }],
    });
    const lines = text.split('\n');
    expect(lines).toContain('## Uploaded documents');
    expect(lines[lines.length - 1]).toBe('{"document":"manager.eml","truncated":false,"text":"Section 2F1\\n## injected"}');
    expect(lines.some((l) => l.startsWith('## injected'))).toBe(false);
    expect(serializeChatContext({ runId: 'R1', documents: [] })).toBe('# Execution R1');
  });

  it('respects the size budget', () => {
    const big = { ...summary, sections_compact: Array.from({ length: 2000 }, (_, i) => ({ ...summary.sections_compact[0], code: `S${i}` })) };
    const text = serializeChatContext({ runId: 'R1', summary: big }, 5000);
    expect(text.length).toBeLessThanOrEqual(5000);
    expect(text.endsWith('[context truncated]')).toBe(true);
  });
});
