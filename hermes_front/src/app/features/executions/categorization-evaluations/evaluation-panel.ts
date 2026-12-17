import { CdkTrapFocus } from '@angular/cdk/a11y';
import { ChangeDetectionStrategy, Component, computed, inject, input, linkedSignal, output, signal } from '@angular/core';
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
  draftFromRow,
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
  EvaluationStatus,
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
}

interface Conflict {
  saved: EvaluationRow;
  diff: FieldDiff[];
}

/** One row's evaluation: context, application proposal, CC&C / DATR edit with optimistic locking, workflow decision. */
@Component({
  selector: 'hermes-evaluation-panel',
  imports: [TranslatePipe, CdkTrapFocus, IconComponent, SpinnerComponent, TaxonomyFields, ...FORMAT_PIPES],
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
  /** The entry: the most useful fields first, every other column behind a disclosure. */
  protected readonly fields = computed(() => entryFields(this.entry()));
  protected readonly mainFields = computed<EntryField[]>(() => this.fields().filter((f) => f.main));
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
  /** DATR may only keep to_follow on a row that already has it (server rule). */
  protected readonly datrStatuses = computed<EvaluationStatus[]>(() =>
    this.row()?.status === 'to_follow' ? ['new', 'to_follow', 'accepted'] : ['new', 'accepted'],
  );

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

  private reloadWorkflow(): void {
    this.extra.workflow(this.runId(), this.rowUid()).subscribe({ next: (w) => this.workflow.set(w), error: () => undefined });
  }

  protected decide(decision: WorkflowDecision): void {
    const row = this.row();
    if (!row || this.deciding() || this.dirty()) return;
    if (this.decisionReason().trim().length > REASON_MAX) return this.decisionError.set('EVALUATIONS.ERRORS.REASON_TOO_LONG');
    this.deciding.set(decision);
    this.decisionError.set(null);
    const body: WorkflowBulkDecisionRequest = {
      targets: [{ row_uid: row.row_uid }],
      decision,
      reason: this.decisionReason().trim() || null,
    };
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

  /** Codes (accounts, event codes, keys) read better in mono; amounts and text do not. */
  protected isCode(value: unknown): boolean {
    return typeof value === 'string' && /^[A-Z0-9_|.-]{3,}$/.test(value);
  }

  protected pair(macro: string | null | undefined, submacro: string | null | undefined): string {
    return [macro, submacro].filter(Boolean).join(' › ') || '—';
  }
}
