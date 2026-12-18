import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  afterNextRender,
  computed,
  inject,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { TranslatePipe } from '@ngx-translate/core';
import { Subscription, switchMap, takeWhile, timer } from 'rxjs';
import { Api } from '../../../core/api';
import { Json } from '../../../core/models';
import { ToastService } from '../../../core/toast.service';
import { httpErrorDetail, httpErrorObject, httpStatus } from '../../../execution-audit/audit-utils';
import { IconComponent } from '../../../shared/icon.component';
import {
  Actor,
  activeFilterCount,
  canEditCategories,
  columnFilterCount,
  filtersToWire,
  isJobActive,
  jobPercent,
} from './categorization-evaluation-logic';
import { BulkAction, EvaluationBulkForm } from './evaluation-bulk-form';
import {
  BulkJob,
  ColumnFilters,
  CommentOption,
  EvaluationBulkByFilterRequest,
  EvaluationFilters,
  TaxonomyMacro,
  WorkflowDecisionByFilterRequest,
} from './evaluation.model';

/** Above this many matching rows the user must tick an explicit confirmation. */
export const CONFIRM_THRESHOLD = 500;
export const JOB_POLL_MS = 1000;

type Message = { key: string; params?: Record<string, unknown> };

/** Applies a CC&C proposal or a DATR decision to every row matching the filters, as a server job. */
@Component({
  selector: 'hermes-bulk-by-filter',
  imports: [TranslatePipe, IconComponent, EvaluationBulkForm],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <!-- Native modal: in the top layer, so a glass card around the table cannot clip or offset it. -->
    <dialog
      #dialog
      class="modal"
      aria-labelledby="bbf-title"
      aria-describedby="bbf-scope"
      (cancel)="$event.preventDefault(); close()"
      (click)="$event.target === dialog && close()"
    >
      <header class="modal-head">
        <div>
          <p class="eyebrow">{{ 'EVALUATIONS.BY_FILTER.EYEBROW' | translate }}</p>
          <h2 id="bbf-title">{{ 'EVALUATIONS.BY_FILTER.TITLE' | translate }}</h2>
        </div>
        <button type="button" class="btn btn-ghost btn-icon" [attr.aria-label]="'COMMON.CLOSE' | translate" (click)="close()">
          <hermes-icon name="x" [size]="16" />
        </button>
      </header>

      <div class="modal-body">
        <p id="bbf-scope" class="scope">
          <hermes-icon name="filter" [size]="14" />
          {{ 'EVALUATIONS.BY_FILTER.SCOPE' | translate: { count: expectedTotal(), filters: filterCount() } }}
          @if (columnFilterCount()) {
            {{ 'EVALUATIONS.BY_FILTER.COLUMN_SCOPE' | translate: { count: columnFilterCount() } }}
          }
        </p>

        @if (job(); as j) {
          <div class="job" role="status" aria-live="polite">
            <div class="row">
              <strong>{{ 'EVALUATIONS.JOB.' + j.status.toUpperCase() | translate }}</strong>
              <span class="spacer"></span>
              <span class="mono small">{{ j.processed }} / {{ j.total }}</span>
            </div>
            <div
              class="progress"
              role="progressbar"
              aria-valuemin="0"
              aria-valuemax="100"
              [attr.aria-valuenow]="percent()"
              [attr.aria-label]="'EVALUATIONS.JOB.PROGRESS' | translate"
            >
              <span [style.width.%]="percent()" [class.failed]="j.status === 'failed'"></span>
            </div>
            @if (j.skipped) {
              <p class="muted small">{{ 'EVALUATIONS.JOB.SKIPPED' | translate: { count: j.skipped } }}</p>
            }
            @if (j.status === 'failed') {
              <p class="panel-error" role="alert">{{ 'EVALUATIONS.JOB.FAILED_DETAIL' | translate: { code: j.error_code ?? '—' } }}</p>
            }
            <p class="mono small muted">{{ 'EVALUATIONS.JOB.ID' | translate }} {{ j.job_id }}</p>
          </div>
        } @else {
          <hermes-evaluation-bulk-form
            idPrefix="bbf"
            [canCcc]="canEdit()"
            [canDatr]="actor().isDatr"
            [taxonomy]="taxonomy()"
            [comments]="comments()"
            [busy]="busy()"
            [disabled]="!expectedTotal() || (needsConfirm() && !confirmed())"
            submitLabel="EVALUATIONS.BY_FILTER.APPLY"
            [submitParams]="{ count: expectedTotal() }"
            (submitted)="start($event)"
          >
            @if (needsConfirm()) {
              <label class="confirm">
                <input type="checkbox" [checked]="confirmed()" (change)="confirmed.set($any($event.target).checked)" />
                {{ 'EVALUATIONS.BY_FILTER.CONFIRM' | translate: { count: expectedTotal() } }}
              </label>
            }
          </hermes-evaluation-bulk-form>
        }

        @if (error(); as e) {
          <p class="panel-error" role="alert">{{ e.key | translate: e.params }}</p>
        }
      </div>

      <footer class="modal-foot">
        <button type="button" class="btn" (click)="close()">
          {{ (running() ? 'EVALUATIONS.BY_FILTER.CLOSE_RUNNING' : 'COMMON.CLOSE') | translate }}
        </button>
      </footer>
    </dialog>
  `,
  styles: `
    .modal {
      width: min(680px, calc(100vw - 32px));
      padding: 0;
      border: none;
      margin: 0;
      color: var(--text);
      overflow: hidden;
    }
    .modal:not([open]) {
      display: none;
    }
    .modal::backdrop {
      background: rgba(26, 19, 38, 0.32);
      backdrop-filter: blur(2px);
    }
    .scope {
      display: flex;
      align-items: center;
      gap: 8px;
      margin: 0;
      padding: 8px 12px;
      border-radius: var(--radius);
      background: var(--violet-50);
      color: var(--violet-800);
      font-size: var(--text-sm);
      font-weight: 600;
    }
    .confirm {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      font-size: var(--text-sm);
      color: var(--warn);
      font-weight: 600;
    }
    .confirm input {
      accent-color: var(--violet-700);
    }
    .job {
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .job p {
      margin: 0;
    }
    .progress {
      height: 8px;
      border-radius: 999px;
      background: var(--violet-100);
      overflow: hidden;
    }
    .progress span {
      display: block;
      height: 100%;
      background: var(--violet-700);
      transition: width 0.4s var(--ease-out);
    }
    .progress span.failed {
      background: var(--ko);
    }
    .panel-error {
      margin: 0;
    }
  `,
})
export class BulkByFilter {
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);
  private readonly destroyRef = inject(DestroyRef);

  readonly runId = input.required<string>();
  readonly filters = input.required<EvaluationFilters>();
  /** Rows matching the filters as the list last counted them; sent back as `expected_total`. */
  readonly total = input.required<number>();
  readonly actor = input.required<Actor>();
  readonly taxonomy = input<TaxonomyMacro[] | null>(null);
  readonly comments = input<CommentOption[]>([]);
  /** Operator the back matched to the user, sent for « my lines ». */
  readonly myOperatorId = input<string | null>(null);
  /** Column filters of the lines table (text per column, or the rows explorer filters), applied on top of the filters. */
  readonly columnFilters = input<ColumnFilters | null>(null);
  readonly closed = output<void>();
  readonly completed = output<void>();

  protected readonly busy = signal(false);
  protected readonly confirmed = signal(false);
  protected readonly job = signal<BulkJob | null>(null);
  protected readonly error = signal<Message | null>(null);
  /** Count returned by a `total_changed` conflict; replaces the list total for the retry. */
  private readonly serverTotal = signal<number | null>(null);
  private poll?: Subscription;
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');

  constructor() {
    afterNextRender(() => this.dialog().nativeElement.showModal());
  }

  protected readonly expectedTotal = computed(() => this.serverTotal() ?? this.total());
  protected readonly needsConfirm = computed(() => this.expectedTotal() > CONFIRM_THRESHOLD);
  protected readonly filterCount = computed(() => activeFilterCount(this.filters()));
  protected readonly columnFilterCount = computed(() => columnFilterCount(this.columnFilters()));
  protected readonly canEdit = computed(() => canEditCategories(this.actor()));
  protected readonly running = computed(() => !!this.job() && isJobActive(this.job()!.status));
  protected readonly percent = computed(() => (this.job() ? jobPercent(this.job()!) : 0));

  protected start(action: BulkAction): void {
    if (this.needsConfirm() && !this.confirmed()) return this.error.set({ key: 'EVALUATIONS.BY_FILTER.CONFIRM_REQUIRED' });
    this.error.set(null);
    this.busy.set(true);
    const base = {
      filters: filtersToWire(this.filters(), this.myOperatorId(), this.columnFilters()),
      expected_count: this.expectedTotal(),
    };
    const req =
      action.kind === 'ccc'
        ? this.api.startCategorizationBulkByFilter<BulkJob>(this.runId(), {
            ...base,
            ...action.fields,
          } satisfies EvaluationBulkByFilterRequest as unknown as Json)
        : this.api.startCategorizationDecisionByFilter<BulkJob>(this.runId(), {
            ...base,
            decision: action.decision,
            reason: action.reason,
          } satisfies WorkflowDecisionByFilterRequest as unknown as Json);
    req.subscribe({
      next: (job) => {
        this.busy.set(false);
        this.track(job);
      },
      error: (e) => {
        this.busy.set(false);
        const detail = httpErrorObject<{ code?: string; job_id?: string; actual?: number }>(e);
        if (httpStatus(e) === 409 && detail?.code === 'categorization_bulk_job_active' && detail.job_id) {
          // Another bulk job of this run is still writing: follow it instead of starting a second one.
          this.error.set({ key: 'EVALUATIONS.BY_FILTER.JOB_ACTIVE' });
          this.api.getCategorizationBulkJob<BulkJob>(this.runId(), detail.job_id).subscribe({
            next: (job) => this.track(job),
            error: () => this.error.set({ key: 'EVALUATIONS.JOB.POLL_ERROR' }),
          });
        } else if (httpStatus(e) === 409 && detail?.code === 'categorization_bulk_selection_changed') {
          this.serverTotal.set(detail.actual ?? null);
          this.confirmed.set(false);
          this.error.set({ key: 'EVALUATIONS.BY_FILTER.TOTAL_CHANGED', params: { count: detail.actual } });
        } else if (httpStatus(e) === 409) {
          this.error.set({ key: 'EVALUATIONS.ERRORS.ANALYSIS_CLOSED' });
        } else {
          this.error.set({ key: httpErrorDetail(e) ?? 'COMMON.SAVE_ERROR' });
        }
      },
    });
  }

  /** Polls the job until it ends; the server keeps running it if the modal is closed. */
  private track(job: BulkJob): void {
    this.job.set(job);
    this.poll?.unsubscribe();
    this.poll = timer(0, JOB_POLL_MS)
      .pipe(
        switchMap(() => this.api.getCategorizationBulkJob<BulkJob>(this.runId(), job.job_id)),
        takeWhile((j) => isJobActive(j.status), true),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe({
        next: (j) => {
          this.job.set(j);
          if (j.status === 'succeeded') {
            this.toast.success('EVALUATIONS.JOB.DONE', { count: j.processed, skipped: j.skipped });
            this.completed.emit();
          }
        },
        error: () => this.error.set({ key: 'EVALUATIONS.JOB.POLL_ERROR' }),
      });
  }

  protected close(): void {
    this.closed.emit();
  }
}
