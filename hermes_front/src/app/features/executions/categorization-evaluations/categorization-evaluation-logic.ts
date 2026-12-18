/**
 * Pure mirror of the back-end evaluation and workflow rules (app/domain/categorization_evaluations.py,
 * app/core/categorization_workflow.py). It only shapes the UI: the server stays authoritative.
 * Error values are i18n keys under EVALUATIONS.ERRORS.
 */
import {
  ActingProfile,
  AnalysisState,
  CccBulkFields,
  CccChanges,
  DatrChanges,
  EvaluationFilters,
  EvaluationImportPreview,
  EvaluationImportPreviewWire,
  EvaluationOperators,
  EvaluationOrigin,
  EvaluationPatch,
  EvaluationRow,
  EvaluationState,
  EvaluationStatus,
  JobStatus,
  OperatorOption,
  RevisionItem,
  WireFilters,
  ColumnFilters,
  WorkflowDecision,
  WorkflowRow,
  WorkflowState,
} from './evaluation.model';

export const CATEGORY_MAX = 200;
export const REASON_MAX = 2000;
export const TICKET_LINK_MAX = 2000;
export const IMPORT_MAX_BYTES = 64 * 1024 * 1024;

export interface Actor {
  isCcc: boolean;
  isDatr: boolean;
  id: string | null;
}

/** DATR can do everything CC&C does (change the categories), plus validate and close the analysis. */
export const canEditCategories = (actor: Actor): boolean => actor.isCcc || actor.isDatr;

const text = (v: string | null | undefined): string | null => {
  const t = (v ?? '').trim();
  return t ? t : null;
};
const hasControlChars = (v: string) => [...v].some((c) => c.charCodeAt(0) < 32 || c.charCodeAt(0) === 127);

/** Final pair once accepted, otherwise business, then DATR, then initial values (null never removes an initial category). */
export function effectiveCategories(
  state: Partial<EvaluationState> | null,
  initialMacro: string | null,
  initialSubmacro: string | null,
): [string | null, string | null] {
  const s = state ?? {};
  if (s.status === 'accepted' && s.final_macro != null) return [s.final_macro, s.final_submacro ?? null];
  const macro = text(s.business_macro) ?? text(s.datr_macro) ?? initialMacro;
  const submacro = text(s.business_submacro) ?? text(s.datr_submacro) ?? initialSubmacro;
  return [macro, submacro];
}

// ---------- Rights ----------
export interface WorkflowRights {
  canPropose: boolean;
  canEditDatr: boolean;
  canValidateCcc: boolean;
  canKeepApplication: boolean;
  canReturn: boolean;
  blockedBy: 'closed' | 'frozen' | 'no_profile' | null;
}

/** Mirrors decide(): a CC&C proposal can be validated or returned, any row not yet validated can keep the application pair. */
export function canDecide(state: WorkflowState | null, decision: WorkflowDecision, actor: Actor): boolean {
  if (!actor.isDatr || !state) return false;
  return decision === 'app' ? state !== 'validee' : state === 'proposee_ccc';
}

export function workflowRights(
  row: EvaluationRow,
  state: WorkflowState | null,
  actor: Actor,
  analysisClosed: boolean,
): WorkflowRights {
  const none: WorkflowRights = {
    canPropose: false,
    canEditDatr: false,
    canValidateCcc: false,
    canKeepApplication: false,
    canReturn: false,
    blockedBy: null,
  };
  if (!actor.isCcc && !actor.isDatr) return { ...none, blockedBy: 'no_profile' };
  if (analysisClosed) return { ...none, blockedBy: 'closed' };
  const frozen = row.status === 'accepted';
  return {
    canPropose: actor.isCcc && !frozen,
    canEditDatr: actor.isDatr && !frozen,
    canValidateCcc: canDecide(state, 'ccc', actor),
    canKeepApplication: canDecide(state, 'app', actor),
    canReturn: canDecide(state, 'return', actor),
    blockedBy: frozen ? 'frozen' : null,
  };
}

/** Which proposal the final values came from: the DATR decision when known, otherwise by comparing the pairs. */
export function finalOrigin(row: EvaluationRow, workflow: WorkflowRow | null): 'ccc' | 'datr' | null {
  if (row.status !== 'accepted' || (row.final_macro == null && row.final_submacro == null)) return null;
  if (workflow?.decision === 'ccc') return 'ccc';
  if (workflow?.decision === 'app') return 'datr';
  const ccc = text(row.business_macro) !== null || text(row.business_submacro) !== null;
  return ccc && row.final_macro === row.business_macro && row.final_submacro === row.business_submacro ? 'ccc' : 'datr';
}

/** The pair a DATR decision would make final, as the server's _decision_state computes it. */
export function decisionPair(row: EvaluationRow, decision: 'ccc' | 'app'): [string | null, string | null] {
  return decision === 'ccc'
    ? [text(row.business_macro) ?? row.initial_macro, text(row.business_submacro) ?? row.initial_submacro]
    : [text(row.datr_macro) ?? row.initial_macro, text(row.datr_submacro) ?? row.initial_submacro];
}

/** Latest CC&C proposal of the row's history: who and when (the evaluation row carries only the email). */
export function latestCccProposal(history: RevisionItem[]): { at: string; name: string | null } | null {
  const last = [...history].reverse().find((h) => h.kind === 'proposition_ccc');
  return last ? { at: last.at, name: last.actor_name ?? null } : null;
}

/** Closing and reopening belong to DATR, the validating profile. */
export function canCloseAnalysis(analysis: AnalysisState | null, actor: Actor): boolean {
  return !!analysis && analysis.status === 'ouverte' && actor.isDatr;
}

export function canReopenAnalysis(analysis: AnalysisState | null, actor: Actor): boolean {
  return !!analysis && analysis.status === 'cloturee' && actor.isDatr;
}

export function validateReopenReason(reason: string): string | null {
  const t = reason.trim();
  if (!t) return 'REASON_REQUIRED';
  return t.length > REASON_MAX ? 'REASON_TOO_LONG' : null;
}

// ---------- Single-row draft ----------
export interface EvaluationDraft {
  status: EvaluationStatus;
  macro: string;
  submacro: string;
  reason: string;
  comment_code: string;
  ticket_link: string;
}
export type DraftField = keyof EvaluationDraft;
export type DraftErrors = Partial<Record<DraftField | 'form', string>>;
export const DRAFT_FIELDS: DraftField[] = ['status', 'macro', 'submacro', 'comment_code', 'reason', 'ticket_link'];

/** Form values as the profile sees them: CC&C edits its proposal, DATR edits the reference pair. */
export function draftFromRow(row: EvaluationRow, profile: ActingProfile): EvaluationDraft {
  const [macro, submacro] = effectiveCategories(row, row.initial_macro, row.initial_submacro);
  if (profile === 'ccc') {
    return {
      status: row.status,
      macro: row.business_macro ?? macro ?? '',
      submacro: row.business_submacro ?? submacro ?? '',
      reason: row.reason ?? '',
      comment_code: row.comment_code ?? '',
      ticket_link: row.ticket_link ?? '',
    };
  }
  // DATR edits the Hermès / DATR proposal: its own pair once saved, the application pair before.
  return {
    status: row.status,
    macro: text(row.datr_macro) ?? row.initial_macro ?? '',
    submacro: text(row.datr_submacro) ?? row.initial_submacro ?? '',
    reason: row.datr_reason ?? '',
    comment_code: row.datr_comment_code ?? '',
    ticket_link: row.datr_ticket_link ?? '',
  };
}

const same = (a: string, b: string) => a.trim() === b.trim();

/** Effective pair the save would produce, as merge_ccc / merge_datr compute it. */
function resultingPair(draft: EvaluationDraft, row: EvaluationRow, profile: ActingProfile): [string | null, string | null] {
  if (profile === 'datr') return [text(draft.macro), text(draft.submacro)];
  return effectiveCategories(
    { ...row, status: 'to_follow', business_macro: text(draft.macro), business_submacro: text(draft.submacro) },
    row.initial_macro,
    row.initial_submacro,
  );
}

export function validateDraft(draft: EvaluationDraft, row: EvaluationRow, profile: ActingProfile): DraftErrors {
  const errors: DraftErrors = {};
  if (row.status === 'accepted') errors.form = 'FROZEN';
  if (draft.macro.trim().length > CATEGORY_MAX) errors.macro = 'CATEGORY_TOO_LONG';
  if (draft.submacro.trim().length > CATEGORY_MAX) errors.submacro = 'CATEGORY_TOO_LONG';
  if (draft.reason.trim().length > REASON_MAX) errors.reason = 'REASON_TOO_LONG';
  if (draft.ticket_link.trim().length > TICKET_LINK_MAX) errors.ticket_link = 'TICKET_TOO_LONG';
  else if (hasControlChars(draft.ticket_link)) errors.ticket_link = 'TICKET_PLAIN_TEXT';

  const [refMacro] =
    profile === 'datr' ? [text(draftFromRow(row, 'datr').macro)] : effectiveCategories(row, row.initial_macro, row.initial_submacro);
  const [macro, submacro] = resultingPair(draft, row, profile);
  // The server requires an explicit submacro whenever the effective macro changes.
  if (macro !== refMacro && !text(draft.submacro)) errors.submacro ??= 'SUBMACRO_REQUIRED';
  if (macro === null && submacro !== null) errors.submacro ??= 'SUBMACRO_WITHOUT_MACRO';

  if (profile === 'datr') {
    if (!['new', 'accepted', 'to_follow'].includes(draft.status)) errors.status = 'STATUS_INVALID';
    else if (draft.status === 'to_follow' && row.status !== 'to_follow') errors.status = 'DATR_TO_FOLLOW';
    if (draft.status === 'accepted' && (macro === null || submacro === null)) errors.form ??= 'ACCEPT_REQUIRES_PAIR';
  }
  return errors;
}

/** Only the fields the user changed; null when there is nothing to save. */
export function buildPatch(
  draft: EvaluationDraft,
  row: EvaluationRow,
  profile: ActingProfile,
): EvaluationPatch | null {
  const base = draftFromRow(row, profile);
  const macroChanged = !same(draft.macro, base.macro);
  const submacroChanged = macroChanged || !same(draft.submacro, base.submacro);
  if (profile === 'ccc') {
    const c: CccChanges = {};
    if (macroChanged) c.business_macro = text(draft.macro);
    if (submacroChanged) c.business_submacro = text(draft.submacro);
    if (!same(draft.reason, base.reason)) c.reason = text(draft.reason);
    if (draft.comment_code !== base.comment_code) c.comment_code = draft.comment_code || null;
    if (!same(draft.ticket_link, base.ticket_link)) c.ticket_link = text(draft.ticket_link);
    return Object.keys(c).length ? { expected_version: row.version, as_profile: profile, ...c } : null;
  }
  const d: DatrChanges = {};
  if (draft.status !== base.status) d.status = draft.status;
  if (!same(draft.reason, base.reason)) d.reason = text(draft.reason);
  if (draft.comment_code !== base.comment_code) d.comment_code = draft.comment_code || null;
  if (!same(draft.ticket_link, base.ticket_link)) d.ticket_link = text(draft.ticket_link);
  if (!macroChanged && !submacroChanged && !Object.keys(d).length) return null;
  // The pair always travels: without it the server falls back on the effective pair, which may be the CC&C proposal.
  return { expected_version: row.version, as_profile: profile, ...d, macro: text(draft.macro), submacro: text(draft.submacro) };
}

// ---------- 409 conflict ----------
export interface FieldDiff {
  field: DraftField;
  mine: string;
  saved: string;
  /** Both sides changed the field to different values. */
  conflict: boolean;
}

/** Fields touched by me or by the concurrent save, compared against the version I started from. */
export function conflictDiff(
  draft: EvaluationDraft,
  base: EvaluationRow,
  saved: EvaluationRow,
  profile: ActingProfile,
): FieldDiff[] {
  const b = draftFromRow(base, profile);
  const s = draftFromRow(saved, profile);
  return DRAFT_FIELDS.flatMap((field) => {
    const mineChanged = !same(draft[field], b[field]);
    const savedChanged = !same(s[field], b[field]);
    if (!mineChanged && !savedChanged) return [];
    return [{ field, mine: draft[field], saved: s[field], conflict: mineChanged && savedChanged && !same(draft[field], s[field]) }];
  });
}

/** "Reapply my changes": the saved version with my edited fields on top. */
export function rebaseDraft(
  draft: EvaluationDraft,
  base: EvaluationRow,
  saved: EvaluationRow,
  profile: ActingProfile,
): EvaluationDraft {
  const b = draftFromRow(base, profile);
  const next = draftFromRow(saved, profile);
  for (const field of DRAFT_FIELDS) {
    if (!same(draft[field], b[field])) (next as unknown as Record<string, string>)[field] = draft[field];
  }
  return next;
}

// ---------- Filters ----------
/**
 * Query of the list, the lines table and the exports. Origins travel as one comma list; « my lines »
 * is sent as the operator the back matched to the user (its `my_lines` flag is refused when no match exists).
 */
export function filtersToParams(f: EvaluationFilters, myOperatorId: string | null = null): Record<string, string | null> {
  return {
    status: f.status,
    categories_modified: f.categories_modified === null ? null : String(f.categories_modified),
    origins: f.origins.length ? f.origins.join(',') : null,
    operator_id: f.my_lines ? myOperatorId : f.operator_id,
  };
}

/** Number of active column filters, whatever their form. */
export function columnFilterCount(filters: ColumnFilters | null | undefined): number {
  if (!filters) return 0;
  return Array.isArray(filters) ? filters.length : Object.keys(filters).length;
}

/** The same selection as a bulk-by-filter body. */
export function filtersToWire(
  f: EvaluationFilters,
  myOperatorId: string | null = null,
  columnFilters: ColumnFilters | null = null,
): WireFilters {
  const wire: WireFilters = {
    status: f.status,
    categories_modified: f.categories_modified,
    origins: f.origins.length ? f.origins.join(',') : null,
    operator_id: f.my_lines ? myOperatorId : f.operator_id,
  };
  if (columnFilterCount(columnFilters)) wire.column_filters = columnFilters;
  return wire;
}

export function operatorOptions(raw: EvaluationOperators | null | undefined): OperatorOption[] {
  return (raw?.operators ?? []).map((o) => ({ id: o.operator_id, label: o.operator_name || o.operator_id }));
}

/** Application origin as the filters name it (the two rule passes are one « Rules » origin). */
export function originOf(value: string | null | undefined): EvaluationOrigin | null {
  if (!value) return null;
  const v = value.toUpperCase();
  if (v === 'PROPAGATION_RULES' || v.startsWith('RULE')) return 'RULE';
  return (['AI', 'Q1', 'ML', 'PREEXISTING'] as const).find((o) => o === v) ?? null;
}

/** Fixed-size slices: the back takes at most 100 rows per atomic bulk call. */
export function chunk<T>(list: readonly T[], size: number): T[][] {
  const out: T[][] = [];
  for (let i = 0; i < list.length; i += size) out.push(list.slice(i, i + size));
  return out;
}

export function activeFilterCount(f: EvaluationFilters): number {
  return (
    (f.status ? 1 : 0) +
    (f.categories_modified !== null ? 1 : 0) +
    (f.origins.length ? 1 : 0) +
    (f.operator_id && !f.my_lines ? 1 : 0) +
    (f.my_lines ? 1 : 0)
  );
}

// ---------- Bulk ----------
export interface BulkCccForm {
  macro: string;
  submacro: string;
  comment_code: string;
  reason: string;
  ticket_link: string;
}

/**
 * A bulk CC&C write sets the pair on every target (the back requires both); blank optional fields keep
 * each row's own value.
 */
export function bulkCccFields(form: BulkCccForm): CccBulkFields | null {
  const macro = text(form.macro);
  const submacro = text(form.submacro);
  if (!macro || !submacro) return null;
  const fields: CccBulkFields = { business_macro: macro, business_submacro: submacro };
  if (form.comment_code) fields.comment_code = form.comment_code;
  if (text(form.reason)) fields.reason = text(form.reason)!;
  if (text(form.ticket_link)) fields.ticket_link = text(form.ticket_link)!;
  return fields;
}

export function validateBulkCcc(form: BulkCccForm): DraftErrors {
  const errors: DraftErrors = {};
  if (!text(form.macro)) errors.macro = 'MACRO_REQUIRED';
  if (!text(form.submacro)) errors.submacro = 'SUBMACRO_REQUIRED';
  if (form.macro.trim().length > CATEGORY_MAX) errors.macro = 'CATEGORY_TOO_LONG';
  if (form.submacro.trim().length > CATEGORY_MAX) errors.submacro = 'CATEGORY_TOO_LONG';
  if (form.reason.trim().length > REASON_MAX) errors.reason = 'REASON_TOO_LONG';
  if (form.ticket_link.trim().length > TICKET_LINK_MAX) errors.ticket_link = 'TICKET_TOO_LONG';
  else if (hasControlChars(form.ticket_link)) errors.ticket_link = 'TICKET_PLAIN_TEXT';
  return errors;
}

/** Rows a CC&C bulk proposal would be refused on (accepted rows are frozen). */
export function frozenRows<T extends { status: EvaluationStatus | null }>(rows: readonly T[]): T[] {
  return rows.filter((r) => r.status === 'accepted');
}

// ---------- Files and jobs ----------
export function validateImportFile(files: ArrayLike<File> | null | undefined): string | null {
  if (!files || files.length === 0) return 'IMPORT_NO_FILE';
  if (files.length > 1) return 'IMPORT_ONE_FILE';
  const f = files[0];
  if (!/\.xlsx$/i.test(f.name)) return 'IMPORT_XLSX_ONLY';
  if (f.size === 0) return 'IMPORT_EMPTY';
  return f.size > IMPORT_MAX_BYTES ? 'IMPORT_TOO_LARGE' : null;
}

/** The import preview as the dialog shows it: one change line per changed field, in the server's field order. */
export function importPreviewView(wire: EvaluationImportPreviewWire, filename: string): EvaluationImportPreview {
  const changes = wire.changes.flatMap((c) =>
    Object.keys({ ...c.before, ...c.after })
      .filter((field) => (c.before[field] ?? null) !== (c.after[field] ?? null))
      .map((field) => ({ row_uid: c.row_uid, field, before: c.before[field] ?? null, after: c.after[field] ?? null })),
  );
  return {
    preview_id: wire.preview_id,
    filename,
    total_rows: wire.changed + wire.unchanged,
    changed_rows: wire.changed,
    unchanged_rows: wire.unchanged,
    errors: [],
    changes,
  };
}

export const isJobActive = (status: JobStatus): boolean => status === 'queued' || status === 'running';

export function jobPercent(job: { total: number; processed: number; status: JobStatus }): number {
  if (job.status === 'succeeded') return 100;
  return job.total ? Math.min(100, Math.floor((100 * job.processed) / job.total)) : 0;
}
