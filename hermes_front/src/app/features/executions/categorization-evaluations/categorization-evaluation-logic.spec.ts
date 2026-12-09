import {
  Actor,
  IMPORT_MAX_BYTES,
  activeFilterCount,
  buildPatch,
  bulkCccChanges,
  canCloseAnalysis,
  canDecide,
  canReopenAnalysis,
  conflictDiff,
  draftFromRow,
  effectiveCategories,
  eligibleForDecision,
  filtersToParams,
  jobPercent,
  rebaseDraft,
  validateBulkCcc,
  validateDraft,
  validateImportFile,
  validateReopenReason,
  workflowRights,
} from './categorization-evaluation-logic';
import { AnalysisState, EMPTY_FILTERS, EvaluationRow } from './evaluation.model';

function row(over: Partial<EvaluationRow> = {}): EvaluationRow {
  return {
    run_id: 'R1',
    row_uid: 'u1',
    document_nb: 'OD1',
    posting_date: '2026-11-03',
    account: '448610',
    account_label: 'Charges à payer',
    section: 'SEC-1001',
    entity: 'FR01',
    amount: 1250.5,
    currency: 'EUR',
    label: 'Accrual',
    operator_id: 'lea.bernard@hermes.local',
    initial_macro: 'Accruals',
    initial_submacro: 'Accrued expenses',
    origin: 'RULE',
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
    workflow_state: 'a_traiter',
    decision: null,
    proposed_by: null,
    proposed_by_name: null,
    decided_by_name: null,
    decided_at: null,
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
    expect(workflowRights(row(), nobody, false).blockedBy).toBe('no_profile');
    const closed = workflowRights(row(), both, true);
    expect(closed.blockedBy).toBe('closed');
    expect(closed.canPropose || closed.canEditDatr || closed.canKeepApplication).toBe(false);
  });
  it('freezes accepted rows for edits', () => {
    const r = workflowRights(row({ status: 'accepted', workflow_state: 'validee' }), both, false);
    expect(r).toMatchObject({ canPropose: false, canEditDatr: false, canKeepApplication: false, blockedBy: 'frozen' });
  });
  it('gives CC&C the proposal and DATR the decisions', () => {
    expect(workflowRights(row(), ccc, false)).toMatchObject({ canPropose: true, canEditDatr: false, canKeepApplication: false });
    expect(workflowRights(row(), datr, false)).toMatchObject({ canPropose: false, canEditDatr: true, canKeepApplication: true });
  });
  it('validating or returning needs a CC&C proposal', () => {
    expect(canDecide(row(), 'ccc', datr)).toBe(false);
    expect(canDecide(row(), 'return', datr)).toBe(false);
    const proposed = row({ workflow_state: 'proposee_ccc', proposed_by: 'ccc@x' });
    expect(canDecide(proposed, 'ccc', datr)).toBe(true);
    expect(canDecide(proposed, 'return', datr)).toBe(true);
  });
  it('keeping the application proposal is refused on validated rows', () => {
    expect(canDecide(row({ workflow_state: 'validee' }), 'app', datr)).toBe(false);
    expect(canDecide(row({ workflow_state: 'proposee_ccc' }), 'app', datr)).toBe(true);
  });
  it('nobody decides on their own proposal, but may return it', () => {
    const own = row({ workflow_state: 'proposee_ccc', proposed_by: 'both@x' });
    expect(canDecide(own, 'ccc', both)).toBe(false);
    expect(canDecide(own, 'app', both)).toBe(false);
    expect(canDecide(own, 'return', both)).toBe(true);
  });
  it('CC&C alone never decides', () => {
    expect(canDecide(row({ workflow_state: 'proposee_ccc' }), 'ccc', ccc)).toBe(false);
  });
  it('filters eligible rows for a bulk decision', () => {
    const rows = [row({ row_uid: 'a', workflow_state: 'proposee_ccc' }), row({ row_uid: 'b' })];
    expect(eligibleForDecision(rows, 'ccc', datr).map((r) => r.row_uid)).toEqual(['a']);
    expect(eligibleForDecision(rows, 'app', datr).map((r) => r.row_uid)).toEqual(['a', 'b']);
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
  it('shows DATR its own box but the reference pair', () => {
    const r = row({ business_macro: 'Provisions', business_submacro: 'Litigation provision', datr_reason: 'checked' });
    expect(draftFromRow(r, 'datr')).toMatchObject({ macro: 'Provisions', submacro: 'Litigation provision', reason: 'checked' });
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
      profile: 'ccc',
      expected_version: 3,
      business_macro: 'Provisions',
      business_submacro: 'Litigation provision',
    });
  });
  it('maps blank text to null and keeps untouched fields out', () => {
    const r = row({ reason: 'old', comment_code: 'book_1_vs_book_2' });
    const d = { ...draftFromRow(r, 'ccc'), reason: '  ', comment_code: '' };
    expect(buildPatch(d, r, 'ccc')).toEqual({ profile: 'ccc', expected_version: 0, reason: null, comment_code: null });
  });
  it('builds DATR patches with status and DATR fields', () => {
    const d = { ...draftFromRow(row(), 'datr'), status: 'accepted' as const, reason: 'OK after review' };
    expect(buildPatch(d, row(), 'datr')).toEqual({
      profile: 'datr',
      expected_version: 0,
      status: 'accepted',
      reason: 'OK after review',
    });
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
      profile: 'ccc',
      expected_version: 3,
      reason: 'mine',
      ticket_link: 'JIRA-42',
    });
  });
});

describe('filters', () => {
  it('serializes only active filters; "my lines" replaces the operator', () => {
    expect(filtersToParams(EMPTY_FILTERS)).toEqual({
      status: null,
      categories_modified: null,
      origins: [],
      operator_id: null,
      my_lines: null,
    });
    const f = { status: 'to_follow' as const, categories_modified: false, origins: ['AI' as const], operator_id: 'op', my_lines: true };
    expect(filtersToParams(f)).toEqual({
      status: 'to_follow',
      categories_modified: 'false',
      origins: ['AI'],
      operator_id: null,
      my_lines: 'true',
    });
    expect(activeFilterCount(f)).toBe(4);
    expect(activeFilterCount(EMPTY_FILTERS)).toBe(0);
  });
});

describe('bulk CC&C form', () => {
  const empty = { macro: '', submacro: '', comment_code: '', reason: '', ticket_link: '' };
  it('requires at least one field', () => {
    expect(validateBulkCcc(empty).form).toBe('BULK_EMPTY');
  });
  it('requires the submacro with a macro, and sends both', () => {
    expect(validateBulkCcc({ ...empty, macro: 'Payroll' }).submacro).toBe('SUBMACRO_REQUIRED');
    expect(bulkCccChanges({ ...empty, macro: 'Payroll', submacro: 'Bonus accrual', reason: ' ' })).toEqual({
      business_macro: 'Payroll',
      business_submacro: 'Bonus accrual',
    });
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
  it('computes job progress', () => {
    expect(jobPercent({ total: 0, processed: 0, status: 'queued' })).toBe(0);
    expect(jobPercent({ total: 300, processed: 100, status: 'running' })).toBe(33);
    expect(jobPercent({ total: 300, processed: 100, status: 'succeeded' })).toBe(100);
  });
});
