import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  afterNextRender,
  computed,
  inject,
  input,
  linkedSignal,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import { TranslatePipe } from '@ngx-translate/core';
import { catchError, forkJoin, of } from 'rxjs';
import { Api } from '../../../core/api';
import { Json } from '../../../core/models';
import { ToastService } from '../../../core/toast.service';
import { httpErrorDetail, httpErrorObject, httpStatus } from '../../../execution-audit/audit-utils';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { SpinnerComponent } from '../../../shared/spinner.component';
import {
  DraftField,
  EvaluationDraft,
  FieldDiff,
  REASON_MAX,
  buildPatch,
  conflictDiff,
  decisionPair,
  draftFromRow,
  finalOrigin,
  latestCccProposal,
  rebaseDraft,
  validateDraft,
  workflowRights,
} from './categorization-evaluation-logic';
import { EvaluationExtraApi } from './evaluation-extra-api';
import { injectActor } from './evaluation-actor';
import {
  ActingProfile,
  AnalysisState,
  ApplicationProposal,
  CommentOption,
  EvaluationRow,
  RevisionItem,
  STATUS_CHIP,
  TaxonomyMacro,
  WORKFLOW_CHIP,
  WorkflowBulkDecisionRequest,
  WorkflowDecision,
  WorkflowDecisionResult,
  WorkflowRow,
} from './evaluation.model';
import { EntryField, entryFields } from './entry-fields';
import { TaxonomyFields } from './taxonomy-fields';

interface PanelData {
  row: EvaluationRow;
  workflow: WorkflowRow | null;
  proposal: ApplicationProposal | null;
  comments: CommentOption[];
  taxonomy: TaxonomyMacro[] | null;
  analysis: AnalysisState | null;
  history: RevisionItem[];
}

/** One proposal block as the left column shows it; `pending` while it shows the unsaved form. */
interface ProposalView {
  macro: string | null;
  submacro: string | null;
  reason: string | null;
  comment: string | null;
  ticket: string | null;
  by: string | null;
  at: string | null;
  pending: boolean;
}

interface Conflict {
  saved: EvaluationRow;
  diff: FieldDiff[];
}

/**
 * « Analyser l'entrée »: the proposals on the left (Hermès / DATR, CC&C, final values), the form on the right.
 * CC&C fills the CC&C proposal, DATR the Hermès / DATR one; DATR then validates either proposal into the final values.
 * Native modal: in the top layer, so no glass card of the host can clip or offset it.
 */
@Component({
  selector: 'hermes-evaluation-panel',
  imports: [TranslatePipe, IconComponent, SpinnerComponent, TaxonomyFields, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './evaluation-panel.html',
  styleUrl: './evaluation-panel.scss',
})
export class EvaluationPanel {
  private readonly api = inject(Api);
  private readonly extra = inject(EvaluationExtraApi);
  private readonly toast = inject(ToastService);

  readonly runId = input.required<string>();
  readonly rowUid = input.required<string>();
  /** The entry's values from the processed file, when the lines table opened the panel. */
  readonly entry = input<Record<string, unknown> | null>(null);
  /** A next entry exists in the list the panel was opened from. */
  readonly hasNext = input(false);
  readonly closed = output<void>();
  readonly saved = output<void>();
  /** « Next entry »: the host opens the following row of its page. */
  readonly next = output<void>();
  private andNext = false;
  /** A DATR validation asked while the form had unsaved changes: it runs once the save succeeds. */
  private andDecide: 'ccc' | 'app' | null = null;
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');

  constructor() {
    afterNextRender(() => this.dialog().nativeElement.showModal());
  }

  protected readonly actor = injectActor();
  protected readonly statusChip = STATUS_CHIP;
  protected readonly workflowChip = WORKFLOW_CHIP;
  protected readonly reasonMax = REASON_MAX;

  protected readonly res = rxResource({
    params: () => ({ runId: this.runId(), rowUid: this.rowUid() }),
    stream: ({ params: { runId, rowUid } }) =>
      forkJoin({
        row: this.api.getCategorizationEvaluation<EvaluationRow>(runId, rowUid),
        workflow: this.extra.workflow(runId, rowUid).pipe(catchError(() => of(null))),
        proposal: this.api
          .getCategorizationApplicationProposal<ApplicationProposal>(runId, rowUid)
          .pipe(catchError(() => of(null))),
        comments: this.api.getCategorizationEvaluationComments<CommentOption>(runId).pipe(catchError(() => of([]))),
        taxonomy: this.api.getCategorizationTaxonomy<TaxonomyMacro>(runId).pipe(catchError(() => of(null))),
        analysis: this.api.getCategorizationAnalysis<AnalysisState>(runId).pipe(catchError(() => of(null))),
        history: this.extra.revisions(runId, rowUid).pipe(catchError(() => of([] as RevisionItem[]))),
      }),
  });
  protected readonly data = computed<PanelData | null>(() => (this.res.hasValue() ? this.res.value() : null));
  protected readonly loadError = computed(() => {
    if (!this.res.error()) return null;
    return httpStatus(this.res.error()) === 404 ? 'EVALUATIONS.PANEL.NOT_FOUND' : 'EVALUATIONS.PANEL.LOAD_ERROR';
  });

  /** Row as last read or saved: the base of the draft and of `expected_version`. */
  protected readonly row = linkedSignal(() => this.data()?.row ?? null);
  protected readonly workflow = linkedSignal(() => this.data()?.workflow ?? null);
  protected readonly history = linkedSignal(() => this.data()?.history ?? []);
  /** The entry: the most useful fields first, every other column behind a disclosure. */
  protected readonly fields = computed(() => entryFields(this.entry()));
  /** Short facts first, free text last: the long ones span a whole row of the grid. */
  protected readonly mainFields = computed<EntryField[]>(() => {
    const main = this.fields().filter((f) => f.main);
    return [...main.filter((f) => !this.isLong(f.value)), ...main.filter((f) => this.isLong(f.value))];
  });
  protected readonly otherFields = computed<EntryField[]>(() => this.fields().filter((f) => !f.main));
  protected readonly analysisClosed = computed(() => this.data()?.analysis?.status === 'cloturee');
  protected readonly profile = linkedSignal<ActingProfile>(() => (this.actor().isCcc ? 'ccc' : 'datr'));
  protected readonly draft = linkedSignal<{ row: EvaluationRow | null; profile: ActingProfile }, EvaluationDraft | null>({
    source: () => ({ row: this.row(), profile: this.profile() }),
    computation: ({ row, profile }) => (row ? draftFromRow(row, profile) : null),
  });

  protected readonly rights = computed(() => {
    const row = this.row();
    return row ? workflowRights(row, this.workflow()?.workflow_state ?? null, this.actor(), this.analysisClosed()) : null;
  });
  protected readonly editable = computed(() => {
    const r = this.rights();
    return !!r && (this.profile() === 'ccc' ? r.canPropose : r.canEditDatr);
  });
  protected readonly patch = computed(() => {
    const row = this.row();
    const draft = this.draft();
    return row && draft ? buildPatch(draft, row, this.profile()) : null;
  });
  protected readonly dirty = computed(() => !!this.patch());
  protected readonly tried = signal(false);
  protected readonly errors = computed(() => {
    const row = this.row();
    const draft = this.draft();
    return row && draft && this.tried() ? validateDraft(draft, row, this.profile()) : {};
  });
  /** A code missing from the list (retired comment) stays visible instead of being silently dropped. */
  protected readonly commentOptions = computed<CommentOption[]>(() => {
    const list = this.data()?.comments ?? [];
    const current = this.draft()?.comment_code;
    return current && !list.some((c) => c.code === current) ? [...list, { code: current, label: current }] : list;
  });

  // ---------- Left column: what each block shows ----------
  /** The application's own proposal, kept visible under a DATR edit for the audit trail. */
  protected readonly appView = computed(() => {
    const r = this.row();
    const p = this.data()?.proposal;
    if (!r) return null;
    const live = p?.available ? p : null;
    return {
      macro: live?.macro_category ?? r.initial_macro,
      submacro: live?.submacro_category ?? r.initial_submacro,
      rationale: p?.rationale ?? r.application_rationale ?? null,
      macroBy: p?.macro_resolved_by ?? r.macro_origin ?? null,
      submacroBy: p?.submacro_resolved_by ?? r.submacro_origin ?? null,
    };
  });
  /** DATR edit of the Hermès proposal: the saved one, or the form while DATR types. */
  protected readonly datrView = computed<ProposalView | null>(() => {
    const r = this.row();
    const d = this.draft();
    if (!r) return null;
    if (this.profile() === 'datr' && this.dirty() && d) return this.fromDraft(d);
    if (!r.datr_macro && !r.datr_submacro && !r.datr_reason && !r.datr_comment_code) return null;
    return {
      macro: r.datr_macro,
      submacro: r.datr_submacro,
      reason: r.datr_reason,
      comment: this.commentLabel(r.datr_comment_code),
      ticket: r.ticket_link ?? null,
      by: r.datr_author,
      at: r.datr_updated_at,
      pending: false,
    };
  });
  protected readonly cccView = computed<ProposalView | null>(() => {
    const r = this.row();
    const d = this.draft();
    if (!r) return null;
    if (this.profile() === 'ccc' && this.dirty() && d) return this.fromDraft(d);
    const last = latestCccProposal(this.history());
    const author = [last?.name, r.ccc_author_email].filter(Boolean);
    // The ticket link is one field shared with DATR: shown here only when CC&C actually proposed something.
    const proposed = !!(r.business_macro || r.business_submacro || r.reason || r.comment_code || last);
    return {
      macro: r.business_macro,
      submacro: r.business_submacro,
      reason: r.reason,
      comment: r.comment_label ?? this.commentLabel(r.comment_code),
      ticket: proposed ? (r.ticket_link ?? null) : null,
      by: author.length === 2 && author[0] !== author[1] ? `${author[0]} (${author[1]})` : (author[0] ?? null),
      at: last?.at ?? null,
      pending: false,
    };
  });
  protected readonly finalView = computed(() => {
    const r = this.row();
    if (!r) return null;
    const w = this.workflow();
    return {
      origin: finalOrigin(r, w),
      by: w?.decided_by_name ?? r.validated_by ?? null,
      at: r.validated_at ?? w?.decided_at ?? null,
    };
  });
  /** The pair each DATR validation would make final, shown on its button. */
  protected readonly datrPair = computed(() => {
    const r = this.row();
    const d = this.draft();
    if (!r) return '—';
    return this.profile() === 'datr' && this.dirty() && d ? this.pair(d.macro, d.submacro) : this.pair(...decisionPair(r, 'app'));
  });
  protected readonly cccPair = computed(() => {
    const r = this.row();
    const d = this.draft();
    if (!r) return '—';
    return this.profile() === 'ccc' && this.dirty() && d ? this.pair(d.macro, d.submacro) : this.pair(...decisionPair(r, 'ccc'));
  });
  /** A CC&C proposal exists (or is being typed) and the row still waits for DATR. */
  protected readonly cccValidable = computed(() => {
    const rg = this.rights();
    if (!rg) return false;
    return rg.canValidateCcc || (this.profile() === 'ccc' && this.dirty() && !!rg.canKeepApplication);
  });

  protected readonly saving = signal(false);
  protected readonly saveError = signal<string | null>(null);
  protected readonly conflict = signal<Conflict | null>(null);
  protected readonly confirmDiscard = signal(false);
  protected readonly decisionReason = signal('');
  protected readonly deciding = signal<WorkflowDecision | null>(null);
  protected readonly decisionError = signal<string | null>(null);

  // ---------- Draft ----------
  protected setField(field: DraftField, value: string): void {
    this.draft.update((d) => (d ? { ...d, [field]: value } : d));
    this.confirmDiscard.set(false);
  }

  protected setProfile(p: ActingProfile): void {
    if (p === this.profile()) return;
    this.profile.set(p);
    this.tried.set(false);
    this.saveError.set(null);
  }

  protected reset(): void {
    const row = this.row();
    if (row) this.draft.set(draftFromRow(row, this.profile()));
    this.tried.set(false);
    this.saveError.set(null);
  }

  // ---------- Save with optimistic locking ----------
  protected save(): void {
    const row = this.row();
    const draft = this.draft();
    if (!row || !draft || this.saving()) return;
    this.tried.set(true);
    this.saveError.set(null);
    if (Object.keys(validateDraft(draft, row, this.profile())).length) return;
    const patch = buildPatch(draft, row, this.profile());
    if (!patch) return;
    this.saving.set(true);
    this.api.patchCategorizationEvaluation<EvaluationRow>(this.runId(), row.row_uid, patch as unknown as Json).subscribe({
      next: (saved) => {
        this.saving.set(false);
        this.tried.set(false);
        this.row.set(saved);
        this.toast.success('EVALUATIONS.PANEL.SAVED');
        this.saved.emit();
        const decision = this.andDecide;
        this.andDecide = null;
        if (decision) return this.reloadWorkflow(() => this.decide(decision));
        this.reloadWorkflow();
        if (this.andNext) this.goNext();
      },
      error: (e) => {
        const detail = httpErrorObject<{ code?: string }>(e);
        if (httpStatus(e) === 409 && detail?.code === 'categorization_evaluation.version_conflict') {
          this.loadConflict(row, draft);
          return;
        }
        this.saving.set(false);
        this.andNext = false;
        this.andDecide = null;
        this.saveError.set(this.messageFor(e));
      },
    });
  }

  /** Someone saved this row first: fetch their version and show what differs. */
  private loadConflict(base: EvaluationRow, draft: EvaluationDraft): void {
    this.api.getCategorizationEvaluation<EvaluationRow>(this.runId(), base.row_uid).subscribe({
      next: (latest) => {
        this.saving.set(false);
        this.conflict.set({ saved: latest, diff: conflictDiff(draft, base, latest, this.profile()) });
      },
      error: (e) => {
        this.saving.set(false);
        this.saveError.set(this.messageFor(e));
      },
    });
  }

  protected reapplyMine(): void {
    const c = this.conflict();
    const base = this.row();
    const draft = this.draft();
    if (!c || !base || !draft) return;
    const next = rebaseDraft(draft, base, c.saved, this.profile());
    this.row.set(c.saved);
    this.draft.set(next);
    this.conflict.set(null);
    this.save();
  }

  protected useSaved(): void {
    const c = this.conflict();
    if (!c) return;
    this.row.set(c.saved);
    this.conflict.set(null);
    this.tried.set(false);
    this.saved.emit();
  }

  // ---------- Workflow decision ----------
  /** « Next entry »: saves the draft first when there is one, then moves on. */
  protected saveAndNext(): void {
    if (this.dirty()) {
      this.andNext = true;
      this.save();
    } else this.goNext();
  }

  private goNext(): void {
    this.andNext = false;
    this.next.emit();
  }

  /** Workflow state and history after a save or a decision; `then` runs once the state is known. */
  private reloadWorkflow(then?: () => void): void {
    const runId = this.runId();
    const uid = this.rowUid();
    this.extra.revisions(runId, uid).subscribe({ next: (h) => this.history.set(h), error: () => undefined });
    this.extra.workflow(runId, uid).subscribe({
      next: (w) => {
        this.workflow.set(w);
        then?.();
      },
      error: () => then?.(),
    });
  }

  /** DATR decision; unsaved changes are saved first, then the decision runs on the saved version. */
  protected decide(decision: WorkflowDecision): void {
    const row = this.row();
    if (!row || this.deciding() || this.saving()) return;
    const reason = this.decisionReason().trim();
    if (reason.length > REASON_MAX) return this.decisionError.set('EVALUATIONS.ERRORS.REASON_TOO_LONG');
    if (decision === 'return' && !reason) return this.decisionError.set('EVALUATIONS.ERRORS.REASON_REQUIRED');
    this.decisionError.set(null);
    if (this.dirty()) {
      if (decision === 'return') return this.decisionError.set('EVALUATIONS.PANEL.DECIDE_SAVE_FIRST');
      this.andDecide = decision;
      return this.save();
    }
    this.deciding.set(decision);
    const body: WorkflowBulkDecisionRequest = { targets: [{ row_uid: row.row_uid }], decision, reason: reason || null };
    this.api.decideCategorizationRows<WorkflowDecisionResult>(this.runId(), body as unknown as Json).subscribe({
      next: () => this.refreshAfterDecision(),
      error: (e) => {
        this.deciding.set(null);
        this.decisionError.set(
          httpStatus(e) === 409 && httpErrorObject(e) ? 'EVALUATIONS.PANEL.DECISION_CONFLICT' : this.messageFor(e),
        );
      },
    });
  }

  private refreshAfterDecision(): void {
    this.api.getCategorizationEvaluation<EvaluationRow>(this.runId(), this.rowUid()).subscribe({
      next: (latest) => {
        this.deciding.set(null);
        this.decisionReason.set('');
        this.row.set(latest);
        this.reloadWorkflow();
        this.toast.success('EVALUATIONS.PANEL.DECIDED');
        this.saved.emit();
      },
      error: () => {
        this.deciding.set(null);
        this.res.reload();
        this.saved.emit();
      },
    });
  }

  // ---------- Close ----------
  /** Escape and backdrop clicks go through the same guard as the close button. */
  protected onCancel(event: Event): void {
    event.preventDefault();
    this.requestClose();
  }

  protected requestClose(): void {
    if (this.saving() || this.deciding()) return;
    if (this.dirty() && !this.confirmDiscard()) return this.confirmDiscard.set(true);
    this.closed.emit();
  }

  private messageFor(e: unknown): string {
    const status = httpStatus(e);
    if (status === 409) return 'EVALUATIONS.ERRORS.ANALYSIS_CLOSED';
    if (status === 404) return 'EVALUATIONS.PANEL.NOT_FOUND';
    if (status === 403) return 'EVALUATIONS.PANEL.FORBIDDEN';
    return httpErrorDetail(e) ?? 'COMMON.SAVE_ERROR';
  }

  /** Free text (entry comments, descriptions) gets a whole row of the facts grid. */
  protected isLong(value: unknown): boolean {
    return typeof value === 'string' && value.length > 28;
  }

  /** Codes (accounts, event codes, keys) read better in mono; amounts and text do not. */
  protected isCode(value: unknown): boolean {
    return typeof value === 'string' && /^[A-Z0-9_|.-]{3,}$/.test(value);
  }

  protected pair(macro: string | null | undefined, submacro: string | null | undefined): string {
    return [macro, submacro].filter(Boolean).join(' › ') || '—';
  }

  private commentLabel(code: string | null | undefined): string | null {
    if (!code) return null;
    return this.data()?.comments.find((c) => c.code === code)?.label ?? code;
  }

  private fromDraft(d: EvaluationDraft): ProposalView {
    const t = (v: string) => v.trim() || null;
    return {
      macro: t(d.macro),
      submacro: t(d.submacro),
      reason: t(d.reason),
      comment: this.commentLabel(d.comment_code),
      ticket: t(d.ticket_link),
      by: this.actor().id,
      at: null,
      pending: true,
    };
  }
}
