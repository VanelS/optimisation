import { A11yModule } from '@angular/cdk/a11y';
import { HttpErrorResponse } from '@angular/common/http';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  OnInit,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { TranslatePipe } from '@ngx-translate/core';
import { Subscription, catchError, forkJoin, map, of } from 'rxjs';
import { Api } from '../../core/api';
import { Identity } from '../../core/identity';
import { Disposition, JudgedRow, Judgment, REASON_CATEGORIES, ReasonCategory } from '../../core/models';
import { ToastService } from '../../core/toast.service';
import { DraftRegistry } from '../../services/draft-registry';
import { SessionCoordinator } from '../../services/session-coordinator';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { IconComponent } from '../../shared/icon.component';
import { SpinnerComponent } from '../../shared/spinner.component';
import { StatusBadgeComponent } from '../../shared/status-badge.component';
import { CategorizationDossier } from './categorization-dossier';
import { RowAuditDetail } from './decision-view';
import { isJudgeable, rowKey } from './judgeable';

interface DispositionDraft {
  runId: string;
  keys: string[];
  judgment: Judgment | null;
  reason: string;
  author: string;
  /** Absent from a draft saved before the reason type existed. */
  reason_category?: ReasonCategory | null;
}

type Outcome = { ok: number; conflicts: number; failed: number };
type JudgeResult = { key: string; disposition?: Disposition; status?: number };

const JUDGMENTS: Judgment[] = ['accepted', 'rejected', 'to_follow'];
const DOSSIER_PAGE = 50;
const MAX_LISTED = 8;

function isDraft(p: unknown): p is DispositionDraft {
  const d = p as DispositionDraft;
  return (
    !!d &&
    typeof d.runId === 'string' &&
    Array.isArray(d.keys) &&
    typeof d.reason === 'string' &&
    typeof d.author === 'string' &&
    (d.judgment === null || JUDGMENTS.includes(d.judgment))
  );
}

/** Side drawer: evidence dossier + judgement of one or several anomaly rows. */
@Component({
  selector: 'hermes-disposition-panel',
  imports: [
    A11yModule,
    ReactiveFormsModule,
    TranslatePipe,
    ...FORMAT_PIPES,
    IconComponent,
    SpinnerComponent,
    StatusBadgeComponent,
    CategorizationDossier,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '(document:keydown.escape)': 'close()' },
  templateUrl: './disposition-panel.html',
  styleUrl: './disposition-panel.scss',
})
export class DispositionPanel implements OnInit {
  private readonly api = inject(Api);
  private readonly identity = inject(Identity);
  private readonly drafts = inject(DraftRegistry);
  private readonly session = inject(SessionCoordinator);
  private readonly toast = inject(ToastService);
  private readonly destroyRef = inject(DestroyRef);

  readonly runId = input.required<string>();
  readonly rows = input.required<JudgedRow[]>();
  readonly judged = output<Disposition[]>();
  readonly completed = output<void>();
  /** Recorded, and the user asked for the next unjudged anomaly. */
  readonly completedNext = output<void>();
  private andNext = false;
  readonly closed = output<void>();

  protected readonly judgments = JUDGMENTS;
  protected readonly categories = REASON_CATEGORIES;
  protected readonly maxListed = MAX_LISTED;
  protected readonly single = computed(() => (this.rows().length === 1 ? this.rows()[0] : null));
  /** Rows recorded (or found already judged) during this panel's life: never re-sent. */
  private readonly done = signal(new Set<string>());
  protected readonly eligible = computed(() =>
    this.rows().filter((r) => isJudgeable(r) && !this.done().has(rowKey(r))),
  );
  protected readonly skipped = computed(() => this.rows().filter((r) => !isJudgeable(r)).length);

  protected readonly submitting = signal(false);
  protected readonly outcome = signal<Outcome | null>(null);
  protected readonly discarding = signal(false);
  /** Last judgement recorded in this browser session: offered, never applied silently. */
  private static last: { judgment: Judgment; reason: string; reason_category: ReasonCategory | null } | null = null;
  protected readonly previous = signal(DispositionPanel.last);

  protected readonly dossier = signal<RowAuditDetail | null>(null);
  protected readonly dossierLoading = signal(false);
  protected readonly dossierError = signal<string | null>(null);
  private readonly evalOffset = signal(0);
  private dossierSub?: Subscription;

  protected readonly form = new FormGroup({
    judgment: new FormControl<Judgment | null>(null, Validators.required),
    /** Optional: a decision still under analysis may not have one yet. */
    reason_category: new FormControl<ReasonCategory | null>(null),
    reason: new FormControl('', {
      nonNullable: true,
      validators: [Validators.required, Validators.maxLength(2000), Validators.pattern(/\S/)],
    }),
    author: new FormControl(this.identity.author(), {
      nonNullable: true,
      validators: [Validators.required, Validators.maxLength(200), Validators.pattern(/\S/)],
    }),
  });

  constructor() {
    effect(() => {
      const row = this.single();
      const offset = this.evalOffset();
      untracked(() => this.loadDossier(row, offset));
    });
    this.destroyRef.onDestroy(() => this.dossierSub?.unsubscribe());
  }

  ngOnInit(): void {
    const unregister = this.drafts.register<DispositionDraft>({
      type: 'disposition',
      schemaVersion: 1,
      label: () => 'DISPOSITION.DRAFT_LABEL',
      serialize: () => ({ runId: this.runId(), keys: this.rows().map(rowKey), ...this.form.getRawValue() }),
      validate: isDraft,
      restore: (d) => {
        const keys = this.rows().map(rowKey);
        if (d.runId !== this.runId() || d.keys.join('\n') !== keys.join('\n')) return;
        this.form.patchValue({ judgment: d.judgment, reason: d.reason, author: d.author, reason_category: d.reason_category ?? null });
        this.form.markAsDirty();
      },
      clear: () => this.resetForm(),
      isDirty: () => this.form.dirty,
    });
    this.destroyRef.onDestroy(unregister);
  }

  protected reloadDossier(): void {
    this.loadDossier(this.single(), this.evalOffset());
  }

  protected pageDossier(offset: number): void {
    this.evalOffset.set(offset);
  }

  private loadDossier(row: JudgedRow | null, offset: number): void {
    this.dossierSub?.unsubscribe();
    this.dossierError.set(null);
    if (!row?.identity_key) {
      this.dossier.set(null);
      return;
    }
    this.dossierLoading.set(true);
    this.dossierSub = this.api
      .getRowAuditDetail<RowAuditDetail>(this.runId(), row.identity_key, {
        rule_name: row.control_rule,
        evaluations_offset: offset,
        limit: DOSSIER_PAGE,
      })
      .subscribe({
        next: (d) => {
          this.dossier.set(d);
          this.dossierLoading.set(false);
        },
        error: (e: HttpErrorResponse) => {
          this.dossierLoading.set(false);
          // No recorded dossier for this row: show the row context only.
          if (e.status === 404) this.dossier.set({ trace_available: false });
          else this.dossierError.set('DISPOSITION.DOSSIER_ERROR');
        },
      });
  }

  submit(next = false): void {
    if (this.submitting()) return;
    this.andNext = next;
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }
    const targets = this.eligible();
    if (!targets.length) return;
    const { judgment, reason, author, reason_category } = this.form.getRawValue();
    this.submitting.set(true);
    this.outcome.set(null);
    forkJoin(
      targets.map((row) =>
        this.api
          .judge(this.runId(), row.identity_key!, {
            rule_name: row.control_rule!,
            judgment: judgment!,
            reason: reason.trim(),
            author: author.trim(),
            reason_category,
          })
          .pipe(
            map((disposition): JudgeResult => ({ key: rowKey(row), disposition })),
            catchError((e: HttpErrorResponse) => of<JudgeResult>({ key: rowKey(row), status: e.status })),
          ),
      ),
    )
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((results) => {
        this.submitting.set(false);
        const ok = results.filter((r) => r.disposition);
        const conflicts = results.filter((r) => r.status === 409);
        const failed = results.length - ok.length - conflicts.length;
        // A 409 means someone already judged that row: do not retry it.
        this.done.update((s) => new Set([...s, ...ok.map((r) => r.key), ...conflicts.map((r) => r.key)]));
        if (ok.length) this.judged.emit(ok.map((r) => r.disposition!));
        if (!failed && !conflicts.length) {
          if (judgment) DispositionPanel.last = { judgment, reason: reason.trim(), reason_category };
          this.toast.success('DISPOSITION.SAVED', { count: ok.length });
          this.session.clearDraft('disposition');
          this.form.markAsPristine();
          (this.andNext ? this.completedNext : this.completed).emit();
          return;
        }
        this.outcome.set({ ok: ok.length, conflicts: conflicts.length, failed });
      });
  }

  /** A typed justification must not vanish on a stray overlay click or Escape: ask once. */
  close(): void {
    if (this.form.dirty && !this.outcome() && !this.submitting() && !this.discarding()) {
      this.discarding.set(true);
      return;
    }
    this.closed.emit();
  }

  protected reusePrevious(): void {
    const p = this.previous();
    if (!p) return;
    this.form.patchValue(p);
    this.form.markAsDirty();
  }

  private resetForm(): void {
    this.form.reset({ judgment: null, reason_category: null, reason: '', author: this.identity.author() });
  }
}
