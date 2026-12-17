import { HttpErrorResponse } from '@angular/common/http';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  afterNextRender,
  inject,
  input,
  linkedSignal,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { TranslatePipe } from '@ngx-translate/core';
import { Identity } from '../../../core/identity';
import { Judgment, REASON_CATEGORIES, ReasonCategory } from '../../../core/models';
import { ToastService } from '../../../core/toast.service';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { SpinnerComponent } from '../../../shared/spinner.component';
import { COUNT_ONLY, ExplorerScope, scopeParams } from './explorer.model';
import { BatchJudgeResult, RowsExplorerApi } from './rows-explorer.service';

const JUDGMENTS: Judgment[] = ['accepted', 'rejected', 'to_follow'];

/**
 * One decision for every row still to judge under the current filters. The count is shown before
 * validating and sent back: if the batch changed meanwhile, the back refuses and the count is redone.
 */
@Component({
  selector: 'hermes-batch-judge-dialog',
  imports: [ReactiveFormsModule, TranslatePipe, ...FORMAT_PIPES, IconComponent, SpinnerComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './batch-judge-dialog.html',
  styleUrl: './batch-judge-dialog.scss',
})
export class BatchJudgeDialog {
  private readonly api = inject(RowsExplorerApi);
  private readonly identity = inject(Identity);
  private readonly toast = inject(ToastService);
  private readonly destroyRef = inject(DestroyRef);

  readonly runId = input.required<string>();
  readonly scope = input.required<ExplorerScope>();
  /** Rows still to judge, as counted when the dialog opened. */
  readonly count = input.required<number>();
  /** Rows passing the filters, judged or not. */
  readonly total = input.required<number>();
  /** The filters, already worded as the chips above the table. */
  readonly chips = input<string[]>([]);
  readonly done = output<BatchJudgeResult>();
  readonly closed = output<void>();

  protected readonly judgments = JUDGMENTS;
  protected readonly categories = REASON_CATEGORIES;
  protected readonly expected = linkedSignal(() => this.count());
  protected readonly submitting = signal(false);
  protected readonly changedTo = signal<number | null>(null);
  protected readonly error = signal<string | null>(null);
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');

  protected readonly form = new FormGroup({
    judgment: new FormControl<Judgment | null>(null, Validators.required),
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
    // showModal(): focus moves in and stays in, Escape and the backdrop close it, the page behind is inert.
    afterNextRender(() => this.dialog().nativeElement.showModal());
  }

  protected close(): void {
    if (!this.submitting()) this.closed.emit();
  }

  protected submit(): void {
    if (this.submitting()) return;
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }
    const { judgment, reason, author, reason_category } = this.form.getRawValue();
    const scope = this.scope();
    this.submitting.set(true);
    this.error.set(null);
    this.changedTo.set(null);
    this.api
      .judge(this.runId(), {
        status: scope.status || null,
        filters: scope.filters,
        judgment: judgment!,
        reason: reason.trim(),
        author: author.trim(),
        reason_category,
        expected_count: this.expected(),
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (result) => {
          this.submitting.set(false);
          this.toast.success('EXECUTIONS.EXPLORER.BATCH_DONE', { count: result.created });
          if (result.conflicts) this.toast.show('EXECUTIONS.EXPLORER.BATCH_CONFLICTS', false, { count: result.conflicts });
          this.done.emit(result);
        },
        error: (e: HttpErrorResponse) => {
          this.submitting.set(false);
          if (e.status === 409) this.recount();
          else
            this.error.set(
              e.status === 422 && typeof e.error?.detail === 'string' ? e.error.detail : 'EXECUTIONS.EXPLORER.BATCH_ERROR',
            );
        },
      });
  }

  /** The batch moved since it was counted (someone judged a row, a run replaced the data): count again. */
  private recount(): void {
    this.api
      .page(this.runId(), { ...scopeParams(this.scope()), ...COUNT_ONLY, judgeable: true })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (p) => {
          this.expected.set(p.total);
          this.changedTo.set(p.total);
        },
        error: () => this.error.set('EXECUTIONS.EXPLORER.BATCH_ERROR'),
      });
  }
}
