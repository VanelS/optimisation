import {
  Actor,
  IMPORT_MAX_BYTES,
  activeFilterCount,
  buildPatch,
  bulkCccFields,
  canCloseAnalysis,
  canDecide,
  canEditCategories,
  canReopenAnalysis,
  chunk,
  conflictDiff,
  decisionPair,
  draftFromRow,
  effectiveCategories,
  filtersToParams,
  columnFilterCount,
  filtersToWire,
  finalOrigin,
  importPreviewView,
  jobPercent,
  latestCccProposal,
  operatorOptions,
  originOf,
  rebaseDraft,
  validateBulkCcc,
  validateDraft,
  validateImportFile,
  validateReopenReason,
  workflowRights,
} from './categorization-evaluation-logic';
import { AnalysisState, EMPTY_FILTERS, EvaluationRow, WorkflowRow } from './evaluation.model';

function row(over: Partial<EvaluationRow> = {}): EvaluationRow {
  return {
    run_id: 'R1',
    row_uid: 'u1',
    source_name: 'synthese_od',
    source_sheet: 'OD',
    source_record_ordinal: 3,
    operator_id: 'lea.bernard@hermes.local',
    operator_name: 'Léa Bernard',
    macro_origin: 'RULE',
    initial_macro: 'Accruals',
    initial_submacro: 'Accrued expenses',
    status: 'new',
    business_macro: null,
    business_submacro: null,
    reason: null,
    comment_code: null,
    datr_macro: null,
    datr_submacro: null,
    datr_reason: null,
    datr_comment_code: null,
    datr_author: null,
    datr_updated_at: null,
    ticket_link: null,
    final_macro: null,
    final_submacro: null,
    final_comment: null,
    validated_by: null,
    validated_at: null,
    version: 0,
    author: null,
    updated_at: null,
    effective_macro: 'Accruals',
    effective_submacro: 'Accrued expenses',
    categories_modified: false,
    entry_key: 'OD1|448610',
    ...over,
  };
}

const ccc: Actor = { isCcc: true, isDatr: false, id: 'ccc@x' };
const datr: Actor = { isCcc: false, isDatr: true, id: 'datr@x' };
const both: Actor = { isCcc: true, isDatr: true, id: 'both@x' };
const nobody: Actor = { isCcc: false, isDatr: false, id: 'x@x' };

describe('effectiveCategories', () => {
  it('prefers final values once accepted', () => {
    expect(
      effectiveCategories({ status: 'accepted', final_macro: 'F', final_submacro: 'FS', business_macro: 'B' }, 'I', 'IS'),
    ).toEqual(['F', 'FS']);
  });
  it('falls back business, then DATR, then initial, per dimension', () => {
    expect(effectiveCategories({ business_macro: 'B', datr_submacro: 'DS' }, 'I', 'IS')).toEqual(['B', 'DS']);
    expect(effectiveCategories({ datr_macro: 'D' }, 'I', 'IS')).toEqual(['D', 'IS']);
    expect(effectiveCategories(null, 'I', null)).toEqual(['I', null]);
  });
  it('treats blank text like null (never removes an initial category)', () => {
    expect(effectiveCategories({ business_macro: '  ' }, 'I', 'IS')).toEqual(['I', 'IS']);
  });
});

describe('workflowRights / canDecide', () => {
  it('blocks everyone without a profile or when the analysis is closed', () => {
    expect(workflowRights(row(), 'a_traiter', nobody, false).blockedBy).toBe('no_profile');
    const closed = workflowRights(row(), 'a_traiter', both, true);
    expect(closed.blockedBy).toBe('closed');
    expect(closed.canPropose || closed.canEditDatr || closed.canKeepApplication).toBe(false);
  });
  it('freezes accepted rows for edits', () => {
    const r = workflowRights(row({ status: 'accepted' }), 'validee', both, false);
    expect(r).toMatchObject({ canPropose: false, canEditDatr: false, canKeepApplication: false, blockedBy: 'frozen' });
  });
  it('lets CC&C propose; DATR edits its pair too, and decides', () => {
    expect(workflowRights(row(), 'a_traiter', ccc, false)).toMatchObject({ canPropose: true, canEditDatr: false, canKeepApplication: false });
    expect(workflowRights(row(), 'a_traiter', datr, false)).toMatchObject({ canPropose: false, canEditDatr: true, canKeepApplication: true });
    expect(canEditCategories(ccc) && canEditCategories(datr) && !canEditCategories(nobody)).toBe(true);
  });
  it('validating or returning needs a CC&C proposal; DATR may validate its own (business rule)', () => {
    expect(canDecide('a_traiter', 'ccc', datr)).toBe(false);
    expect(canDecide('a_traiter', 'return', datr)).toBe(false);
    expect(canDecide('proposee_ccc', 'ccc', datr)).toBe(true);
    expect(canDecide('proposee_ccc', 'return', both)).toBe(true);
  });
  it('keeping the application proposal is refused on validated rows, and without a known state', () => {
    expect(canDecide('validee', 'app', datr)).toBe(false);
    expect(canDecide('proposee_ccc', 'app', datr)).toBe(true);
    expect(canDecide(null, 'app', datr)).toBe(false);
  });
  it('CC&C alone never decides', () => {
    expect(canDecide('proposee_ccc', 'ccc', ccc)).toBe(false);
  });
});

describe('analysis closure', () => {
  const open: AnalysisState = {
    run_id: 'R1',
    status: 'ouverte',
    closed_by: null,
    closed_by_name: null,
    closed_at: null,
    reopened_by: null,
    reopened_by_name: null,
    reopened_at: null,
    reopen_reason: null,
  };
  it('lets DATR close an open analysis and reopen a closed one', () => {
    expect(canCloseAnalysis(open, datr)).toBe(true);
    expect(canCloseAnalysis(open, ccc)).toBe(false);
    expect(canCloseAnalysis(null, datr)).toBe(false);
    expect(canReopenAnalysis(open, datr)).toBe(false);
    expect(canReopenAnalysis({ ...open, status: 'cloturee' }, datr)).toBe(true);
  });
  it('requires a non-blank reopen reason within 2000 characters', () => {
    expect(validateReopenReason('   ')).toBe('REASON_REQUIRED');
    expect(validateReopenReason('x'.repeat(2001))).toBe('REASON_TOO_LONG');
    expect(validateReopenReason('Late adjustment received')).toBeNull();
  });
});

describe('draftFromRow', () => {
  it('pre-fills the CC&C proposal with the effective pair when none was proposed', () => {
    expect(draftFromRow(row(), 'ccc')).toMatchObject({ macro: 'Accruals', submacro: 'Accrued expenses', reason: '' });
  });
  it('shows DATR the Hermès / DATR proposal, never the CC&C one', () => {
    const r = row({ business_macro: 'Provisions', business_submacro: 'Litigation provision', datr_reason: 'checked' });
    expect(draftFromRow(r, 'datr')).toMatchObject({ macro: 'Accruals', submacro: 'Accrued expenses', reason: 'checked' });
    const edited = row({ datr_macro: 'Recharges', datr_submacro: 'Intercompany' });
    expect(draftFromRow(edited, 'datr')).toMatchObject({ macro: 'Recharges', submacro: 'Intercompany' });
  });
  it('gives each profile its own KURE ticket', () => {
    const r = row({ ticket_link: 'KURE-1', datr_ticket_link: 'KURE-2' });
    expect(draftFromRow(r, 'ccc').ticket_link).toBe('KURE-1');
    expect(draftFromRow(r, 'datr').ticket_link).toBe('KURE-2');
    expect(draftFromRow(row({ ticket_link: 'KURE-1' }), 'datr').ticket_link).toBe('');
  });
});

describe('validateDraft', () => {
  it('accepts an untouched draft', () => {
    expect(validateDraft(draftFromRow(row(), 'ccc'), row(), 'ccc')).toEqual({});
  });
  it('flags accepted rows as frozen', () => {
    const r = row({ status: 'accepted', final_macro: 'Accruals', final_submacro: 'Accrued expenses' });
    expect(validateDraft(draftFromRow(r, 'ccc'), r, 'ccc').form).toBe('FROZEN');
  });
  it('requires a submacro when the macro changes', () => {
    const d = { ...draftFromRow(row(), 'ccc'), macro: 'Provisions', submacro: '' };
    expect(validateDraft(d, row(), 'ccc').submacro).toBe('SUBMACRO_REQUIRED');
    expect(validateDraft({ ...d, submacro: 'Litigation provision' }, row(), 'ccc')).toEqual({});
  });
  it('refuses a submacro without macro', () => {
    const r = row({ initial_macro: null, initial_submacro: null });
    const d = { ...draftFromRow(r, 'datr'), macro: '', submacro: 'Recharges' };
    expect(validateDraft(d, r, 'datr').submacro).toBe('SUBMACRO_WITHOUT_MACRO');
  });
  it('enforces lengths and a plain-text ticket link', () => {
    const d = { ...draftFromRow(row(), 'ccc'), reason: 'x'.repeat(2001), ticket_link: 'JIRA-1\n' };
    const e = validateDraft(d, row(), 'ccc');
    expect(e.reason).toBe('REASON_TOO_LONG');
    expect(e.ticket_link).toBe('TICKET_PLAIN_TEXT');
    expect(validateDraft({ ...d, reason: '', ticket_link: 'x'.repeat(2001) }, row(), 'ccc').ticket_link).toBe('TICKET_TOO_LONG');
    expect(validateDraft({ ...d, reason: '', macro: 'm'.repeat(201) }, row(), 'ccc').macro).toBe('CATEGORY_TOO_LONG');
  });
  it('DATR cannot set to_follow unless the row already is', () => {
    const d = { ...draftFromRow(row(), 'datr'), status: 'to_follow' as const };
    expect(validateDraft(d, row(), 'datr').status).toBe('DATR_TO_FOLLOW');
    const r = row({ status: 'to_follow' });
    expect(validateDraft(draftFromRow(r, 'datr'), r, 'datr').status).toBeUndefined();
  });
  it('accepting needs a complete pair', () => {
    const r = row({ initial_submacro: null });
    const d = { ...draftFromRow(r, 'datr'), status: 'accepted' as const };
    expect(validateDraft(d, r, 'datr').form).toBe('ACCEPT_REQUIRES_PAIR');
  });
});

describe('buildPatch', () => {
  it('returns null when nothing changed', () => {
    expect(buildPatch(draftFromRow(row(), 'ccc'), row(), 'ccc')).toBeNull();
    expect(buildPatch(draftFromRow(row(), 'datr'), row(), 'datr')).toBeNull();
  });
  it('sends the CC&C pair together when the macro changes, with the expected version', () => {
    const r = row({ version: 3 });
    const d = { ...draftFromRow(r, 'ccc'), macro: ' Provisions ', submacro: 'Litigation provision' };
    expect(buildPatch(d, r, 'ccc')).toEqual({
      expected_version: 3,
      as_profile: 'ccc',
      business_macro: 'Provisions',
      business_submacro: 'Litigation provision',
    });
  });
  it('maps blank text to null and keeps untouched fields out', () => {
    const r = row({ reason: 'old', comment_code: 'book_1_vs_book_2' });
    const d = { ...draftFromRow(r, 'ccc'), reason: '  ', comment_code: '' };
    expect(buildPatch(d, r, 'ccc')).toEqual({ expected_version: 0, as_profile: 'ccc', reason: null, comment_code: null });
  });
  it('builds DATR patches with status and DATR fields, the pair always explicit', () => {
    const d = { ...draftFromRow(row(), 'datr'), status: 'accepted' as const, reason: 'OK after review' };
    expect(buildPatch(d, row(), 'datr')).toEqual({
      expected_version: 0,
      as_profile: 'datr',
      status: 'accepted',
      reason: 'OK after review',
      macro: 'Accruals',
      submacro: 'Accrued expenses',
    });
  });
  it('keeps the DATR pair even when a CC&C proposal is the effective pair', () => {
    const r = row({ status: 'to_follow', business_macro: 'Provisions', business_submacro: 'Litigation provision' });
    const d = { ...draftFromRow(r, 'datr'), ticket_link: 'KURE-12' };
    expect(buildPatch(d, r, 'datr')).toMatchObject({ macro: 'Accruals', submacro: 'Accrued expenses', ticket_link: 'KURE-12' });
  });
});

describe('conflict handling', () => {
  const base = row({ version: 2 });
  const saved = row({ version: 3, business_macro: 'Intercompany', business_submacro: 'Recharges', reason: 'theirs' });
  const mine = { ...draftFromRow(base, 'ccc'), reason: 'mine', ticket_link: 'JIRA-42' };

  it('lists fields touched on either side and marks real conflicts', () => {
    const diff = conflictDiff(mine, base, saved, 'ccc');
    expect(diff.map((d) => d.field)).toEqual(['macro', 'submacro', 'reason', 'ticket_link']);
    expect(diff.find((d) => d.field === 'reason')).toMatchObject({ mine: 'mine', saved: 'theirs', conflict: true });
    expect(diff.find((d) => d.field === 'macro')?.conflict).toBe(false);
  });
  it('reapplies my edited fields on top of the saved version', () => {
    const next = rebaseDraft(mine, base, saved, 'ccc');
    expect(next).toMatchObject({ macro: 'Intercompany', submacro: 'Recharges', reason: 'mine', ticket_link: 'JIRA-42' });
    expect(buildPatch(next, saved, 'ccc')).toEqual({
      expected_version: 3,
      as_profile: 'ccc',
      reason: 'mine',
      ticket_link: 'JIRA-42',
    });
  });
});

describe('filters', () => {
  it('sends origins as one comma list and « my lines » as the matched operator', () => {
    expect(filtersToParams(EMPTY_FILTERS)).toEqual({ status: null, categories_modified: null, origins: null, operator_id: null });
    const f = {
      status: 'to_follow' as const,
      categories_modified: false,
      origins: ['AI' as const, 'Q1' as const],
      operator_id: 'op',
      my_lines: true,
    };
    expect(filtersToParams(f, 'me')).toEqual({ status: 'to_follow', categories_modified: 'false', origins: 'AI,Q1', operator_id: 'me' });
    expect(filtersToWire(f, 'me', { Entity: 'NX' })).toEqual({
      status: 'to_follow',
      categories_modified: false,
      origins: 'AI,Q1',
      operator_id: 'me',
      column_filters: { Entity: 'NX' },
    });
    expect(activeFilterCount(f)).toBe(4);
    expect(activeFilterCount(EMPTY_FILTERS)).toBe(0);
  });
  it('sends the lines table column filters in the rows explorer form, and none when the list is empty', () => {
    const columns = [
      { column: 'Entity', op: 'in' as const, values: ['NX000', null] },
      { column: 'Amount BaseCcy M€', op: 'between' as const, min: 0, max: null },
    ];
    expect(filtersToWire(EMPTY_FILTERS, null, columns).column_filters).toEqual(columns);
    expect('column_filters' in filtersToWire(EMPTY_FILTERS, null, [])).toBe(false);
    expect(columnFilterCount(columns)).toBe(2);
    expect(columnFilterCount({ Entity: 'NX' })).toBe(1);
    expect(columnFilterCount(null)).toBe(0);
  });
  it('reads operators and origins as the back sends them', () => {
    expect(operatorOptions({ operators: [{ operator_id: 'o1', operator_name: null }], my_operator_id: null })).toEqual([
      { id: 'o1', label: 'o1' },
    ]);
    expect(originOf('PROPAGATION_RULES')).toBe('RULE');
    expect(originOf('ml')).toBe('ML');
    expect(originOf(null)).toBeNull();
  });
});

describe('bulk CC&C form', () => {
  const empty = { macro: '', submacro: '', comment_code: '', reason: '', ticket_link: '' };
  it('requires the pair, as the back does', () => {
    expect(validateBulkCcc(empty)).toMatchObject({ macro: 'MACRO_REQUIRED', submacro: 'SUBMACRO_REQUIRED' });
    expect(validateBulkCcc({ ...empty, macro: 'Payroll' }).submacro).toBe('SUBMACRO_REQUIRED');
    expect(bulkCccFields({ ...empty, macro: 'Payroll' })).toBeNull();
  });
  it('sends the pair and only the optional fields that were filled', () => {
    expect(bulkCccFields({ ...empty, macro: 'Payroll', submacro: 'Bonus accrual', reason: ' ', ticket_link: 'KURE-1' })).toEqual({
      business_macro: 'Payroll',
      business_submacro: 'Bonus accrual',
      ticket_link: 'KURE-1',
    });
  });
  it('cuts a selection in slices of 100 for the back', () => {
    expect(chunk([1, 2, 3, 4, 5], 2)).toEqual([[1, 2], [3, 4], [5]]);
    expect(chunk([], 100)).toEqual([]);
  });
});

describe('files and jobs', () => {
  const file = (name: string, size: number) => new File([new Uint8Array(Math.min(size, 4))], name, { type: '' });
  it('accepts a single non-empty .xlsx up to 64 MiB', () => {
    expect(validateImportFile([])).toBe('IMPORT_NO_FILE');
    expect(validateImportFile([file('a.xlsx', 4), file('b.xlsx', 4)])).toBe('IMPORT_ONE_FILE');
    expect(validateImportFile([file('a.csv', 4)])).toBe('IMPORT_XLSX_ONLY');
    expect(validateImportFile([file('a.xlsx', 0)])).toBe('IMPORT_EMPTY');
    const big = file('a.XLSX', 4);
    Object.defineProperty(big, 'size', { value: IMPORT_MAX_BYTES + 1 });
    expect(validateImportFile([big])).toBe('IMPORT_TOO_LARGE');
    expect(validateImportFile([file('ok.xlsx', 4)])).toBeNull();
  });
  it('reads the import preview as the server answers it: one line per changed field, no per-line errors', () => {
    const view = importPreviewView(
      {
        run_id: 'R1',
        preview_id: 'p1',
        changed: 2,
        unchanged: 3,
        omitted: 1,
        changes: [
          {
            row_uid: 'u1',
            before: { business_macro: 'Fees', business_submacro: 'Brokerage', reason: null },
            after: { business_macro: 'Payroll', business_submacro: 'Salaries', reason: null },
          },
          {
            row_uid: 'u2',
            before: { business_macro: null, business_submacro: null, reason: null },
            after: { business_macro: null, business_submacro: null, reason: 'Vu avec le métier' },
          },
        ],
      },
      'evaluations.xlsx',
    );
    expect(view).toEqual({
      preview_id: 'p1',
      filename: 'evaluations.xlsx',
      total_rows: 5,
      changed_rows: 2,
      unchanged_rows: 3,
      errors: [],
      changes: [
        { row_uid: 'u1', field: 'business_macro', before: 'Fees', after: 'Payroll' },
        { row_uid: 'u1', field: 'business_submacro', before: 'Brokerage', after: 'Salaries' },
        { row_uid: 'u2', field: 'reason', before: null, after: 'Vu avec le métier' },
      ],
    });
  });
  it('computes job progress', () => {
    expect(jobPercent({ total: 0, processed: 0, status: 'queued' })).toBe(0);
    expect(jobPercent({ total: 300, processed: 100, status: 'running' })).toBe(33);
    expect(jobPercent({ total: 300, processed: 100, status: 'succeeded' })).toBe(100);
  });
});

describe('final values and history', () => {
  const wf = (decision: WorkflowRow['decision']): WorkflowRow => ({
    run_id: 'R1',
    row_uid: 'u1',
    workflow_state: 'validee',
    decision,
    decided_by_name: 'Inès Moreau',
    decided_at: '2026-12-17T17:38:00',
    author_name: null,
  });
  const accepted = (over: Partial<EvaluationRow> = {}) =>
    row({ status: 'accepted', final_macro: 'Provisions', final_submacro: 'Litigation provision', ...over });

  it('has no origin before validation', () => {
    expect(finalOrigin(row(), null)).toBeNull();
  });
  it('takes the origin from the DATR decision', () => {
    expect(finalOrigin(accepted(), wf('ccc'))).toBe('ccc');
    expect(finalOrigin(accepted(), wf('app'))).toBe('datr');
  });
  it('falls back on comparing the pairs when the decision is unknown', () => {
    const ccc = accepted({ business_macro: 'Provisions', business_submacro: 'Litigation provision' });
    expect(finalOrigin(ccc, null)).toBe('ccc');
    expect(finalOrigin(accepted({ datr_macro: 'Provisions', datr_submacro: 'Litigation provision' }), null)).toBe('datr');
  });
  it('gives the pair each decision would make final', () => {
    const r = row({ business_macro: 'Provisions', business_submacro: 'Litigation provision', datr_macro: 'Recharges' });
    expect(decisionPair(r, 'ccc')).toEqual(['Provisions', 'Litigation provision']);
    expect(decisionPair(r, 'app')).toEqual(['Recharges', 'Accrued expenses']);
    expect(decisionPair(row(), 'app')).toEqual(['Accruals', 'Accrued expenses']);
  });
  it('finds the latest CC&C proposal in the history', () => {
    expect(latestCccProposal([])).toBeNull();
    const history = [
      { kind: 'proposition_ccc', actor: 'a', actor_name: 'Léa Bernard', at: '2026-12-01T09:00:00' },
      { kind: 'revision', actor: 'b', at: '2026-12-02T09:00:00' },
      { kind: 'proposition_ccc', actor: 'c', actor_name: 'Hugo Martin', at: '2026-12-03T09:00:00' },
    ];
    expect(latestCccProposal(history)).toEqual({ at: '2026-12-03T09:00:00', name: 'Hugo Martin' });
  });
});
