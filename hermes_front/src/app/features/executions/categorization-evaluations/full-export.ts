import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, input, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { TranslatePipe } from '@ngx-translate/core';
import { Subscription, filter, switchMap, takeWhile, tap, throwError, timer } from 'rxjs';
import { Api, saveBlob } from '../../../core/api';
import { ToastService } from '../../../core/toast.service';
import { httpErrorDetail } from '../../../execution-audit/audit-utils';
import { IconComponent } from '../../../shared/icon.component';
import { JOB_POLL_MS } from './bulk-by-filter';
import { filtersToParams, isJobActive, jobPercent } from './categorization-evaluation-logic';
import { EvaluationFilters, ExportJob } from './evaluation.model';

type Phase = 'idle' | 'running' | 'downloading' | 'done' | 'error';

class JobFailed extends Error {}

/** Server-side export of every matching row: start a job, poll it, then download the workbook. */
@Component({
  selector: 'hermes-full-export',
  imports: [TranslatePipe, IconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <button
      type="button"
      class="btn btn-sm"
      [attr.title]="'EVALUATIONS.EXPORT.FULL_HINT' | translate"
      [disabled]="busy()"
      (click)="start()"
    >
      <hermes-icon name="download" [size]="14" />
      {{ 'EVALUATIONS.EXPORT.FULL' | translate }}
    </button>
    <span class="status small" role="status" aria-live="polite">
      @switch (phase()) {
        @case ('running') {
          <span class="bar" aria-hidden="true"><span [style.width.%]="percent()"></span></span>
          {{ 'EVALUATIONS.EXPORT.RUNNING' | translate: { percent: percent() } }}
        }
        @case ('downloading') {
          {{ 'EVALUATIONS.EXPORT.DOWNLOADING' | translate }}
        }
        @case ('done') {
          <span class="text-ok">{{ 'EVALUATIONS.EXPORT.DONE' | translate: { count: job()?.total ?? 0 } }}</span>
        }
        @case ('error') {
          <span class="text-ko">{{ error() | translate: { code: job()?.error_code ?? '—' } }}</span>
        }
      }
    </span>
  `,
  styles: `
    :host {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
    }
    .status {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      color: var(--muted);
    }
    .bar {
      width: 64px;
      height: 6px;
      border-radius: 999px;
      background: var(--violet-100);
      overflow: hidden;
    }
    .bar span {
      display: block;
      height: 100%;
      background: var(--violet-700);
      transition: width 0.4s var(--ease-out);
    }
  `,
})
export class FullExport {
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);
  private readonly destroyRef = inject(DestroyRef);

  readonly runId = input.required<string>();
  readonly filters = input.required<EvaluationFilters>();
  readonly myOperatorId = input<string | null>(null);

  protected readonly phase = signal<Phase>('idle');
  protected readonly job = signal<ExportJob | null>(null);
  protected readonly error = signal('EVALUATIONS.EXPORT.FAILED');
  protected readonly busy = computed(() => this.phase() === 'running' || this.phase() === 'downloading');
  protected readonly percent = computed(() => (this.job() ? jobPercent(this.job()!) : 0));
  private sub?: Subscription;

  protected start(): void {
    const runId = this.runId();
    this.sub?.unsubscribe();
    this.job.set(null);
    this.phase.set('running');
    this.sub = this.api
      .startCategorizationFullExport<ExportJob>(runId, filtersToParams(this.filters(), this.myOperatorId()))
      .pipe(
        switchMap((started) =>
          timer(0, JOB_POLL_MS).pipe(
            switchMap(() => this.api.getCategorizationFullExport<ExportJob>(runId, started.job_id)),
            takeWhile((j) => isJobActive(j.status), true),
          ),
        ),
        tap((j) => this.job.set(j)),
        filter((j) => !isJobActive(j.status)),
        switchMap((j) => {
          if (j.status !== 'succeeded') return throwError(() => new JobFailed());
          this.phase.set('downloading');
          return this.api.downloadCategorizationFullExport(runId, j.job_id);
        }),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe({
        next: (blob) => {
          saveBlob(blob, `categorization-evaluations-${runId}.xlsx`);
          this.phase.set('done');
          this.toast.success('EVALUATIONS.EXPORT.DONE', { count: this.job()?.total ?? 0 });
        },
        error: (e) => {
          this.error.set(e instanceof JobFailed ? 'EVALUATIONS.EXPORT.FAILED' : (httpErrorDetail(e) ?? 'EVALUATIONS.EXPORT.ERROR'));
          this.phase.set('error');
        },
      });
  }
}
