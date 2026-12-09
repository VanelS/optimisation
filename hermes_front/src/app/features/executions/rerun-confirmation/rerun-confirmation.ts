import { A11yModule } from '@angular/cdk/a11y';
import { HttpErrorResponse } from '@angular/common/http';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Router } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { map, switchMap } from 'rxjs';
import { Api } from '../../../core/api';
import {
  DryRunResult,
  InputFileUploaded,
  RerunContext,
  RerunIssue,
  RerunSourceContext,
  RulesSource,
  ValidateSourceResult,
} from '../../../core/models';
import { ToastService } from '../../../core/toast.service';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { SpinnerComponent } from '../../../shared/spinner.component';
import {
  SourceAction,
  SourceChoice,
  activeSources,
  buildRerunRequest,
  canReuse,
  defaultChoice,
  dryRunSources,
  globalBlockers,
  clearRerunKey,
  requiredAcks,
  rerunIdempotencyKey,
  sourceProblem,
} from './rerun-logic';

const KNOWN_ISSUES = new Set([
  'full_execution',
  'dependencies',
  'llm',
  'categorization_semantics_changed',
  'source_choice_required',
  'historical_version_unavailable',
  'execution_capture_unavailable',
]);
export const ACCEPTED_INPUTS = '.xlsx,.xlsm,.xlsb,.csv,.dset';

/** Server error detail: a string, or {code, message}. */
function errorDetail(e: HttpErrorResponse): { code?: string; message?: string } {
  const d = (e.error as { detail?: unknown } | null)?.detail;
  if (typeof d === 'string') return { message: d };
  return (d as { code?: string; message?: string } | undefined) ?? {};
}

const uploadedName = (u: InputFileUploaded): string => u.name;

/** Modal confirming a rerun: per-source choice, acknowledgements, optional dry run, submit. */
@Component({
  selector: 'app-rerun-confirmation',
  imports: [A11yModule, TranslatePipe, ...FORMAT_PIPES, IconComponent, SpinnerComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '(document:keydown.escape)': 'close()' },
  templateUrl: './rerun-confirmation.html',
  styleUrl: './rerun-confirmation.scss',
})
export class RerunConfirmation {
  private readonly api = inject(Api);
  private readonly router = inject(Router);
  private readonly toast = inject(ToastService);
  private readonly destroyRef = inject(DestroyRef);

  readonly runId = input.required<string>();
  readonly closed = output<void>();

  protected readonly accepted = ACCEPTED_INPUTS;
  protected readonly actions: SourceAction[] = ['reuse', 'replace', 'remove'];
  protected readonly canReuse = canReuse;

  protected readonly ctx = signal<RerunContext | null>(null);
  protected readonly loading = signal(true);
  protected readonly loadError = signal<string | null>(null);
  protected readonly choices = signal<Record<string, SourceChoice>>({});
  protected readonly validations = signal<Record<string, ValidateSourceResult>>({});
  protected readonly acks = signal(new Set<string>());
  protected readonly controlDate = signal('');
  protected readonly rulesSource = signal<RulesSource | null>(null);
  protected readonly uploading = signal<string | null>(null);
  protected readonly uploadError = signal<Record<string, string>>({});
  protected readonly dryRun = signal<DryRunResult | null>(null);
  protected readonly dryRunning = signal(false);
  protected readonly dryRunError = signal(false);
  protected readonly submitting = signal(false);
  protected readonly submitError = signal<{ key: string; message?: string; refresh?: boolean } | null>(null);

  protected readonly sources = computed(() => {
    const c = this.ctx();
    return c ? activeSources(c, this.rulesSource()) : [];
  });
  protected readonly required = computed(() => {
    const c = this.ctx();
    return c ? requiredAcks(c, this.choices()) : [];
  });
  protected readonly blockers = computed(() => {
    const c = this.ctx();
    return c ? globalBlockers(c) : [];
  });
  protected readonly problems = computed(() =>
    Object.fromEntries(this.sources().map((s) => [s.source_name, sourceProblem(s, this.choices()[s.source_name])])),
  );
  protected readonly canSubmit = computed(
    () =>
      !!this.ctx() &&
      !this.blockers().length &&
      Object.values(this.problems()).every((p) => !p) &&
      this.required().every((code) => this.acks().has(code)) &&
      !this.uploading() &&
      !this.submitting(),
  );

  constructor() {
    effect(() => {
      const runId = this.runId();
      untracked(() => this.load(runId));
    });
  }

  protected load(runId = this.runId()): void {
    this.loading.set(true);
    this.loadError.set(null);
    this.submitError.set(null);
    this.dryRun.set(null);
    this.api
      .getRerunContext(runId)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (c) => {
          this.ctx.set(c);
          this.choices.set(Object.fromEntries(c.sources.map((s) => [s.source_name, defaultChoice(s)])));
          this.validations.set({});
          this.uploadError.set({});
          this.acks.set(new Set());
          this.controlDate.set(c.control_date ?? '');
          this.rulesSource.set(c.rules_source ?? null);
          this.loading.set(false);
        },
        error: (e: HttpErrorResponse) => {
          this.loading.set(false);
          this.loadError.set(
            errorDetail(e).code === 'ORIGIN_NOT_TERMINAL' ? 'EXECUTIONS.RERUN_FORM.ERR_NOT_TERMINAL' : 'EXECUTIONS.RERUN_FORM.ERR_LOAD',
          );
        },
      });
  }

  protected setAction(s: RerunSourceContext, action: SourceAction): void {
    this.choices.update((c) => ({ ...c, [s.source_name]: { action, filename: null, valid: null } }));
    this.validations.update(({ [s.source_name]: _drop, ...rest }) => rest);
    this.dryRun.set(null);
  }

  protected onFile(s: RerunSourceContext, event: Event): void {
    const el = event.target as HTMLInputElement;
    const file = el.files?.[0];
    el.value = '';
    const c = this.ctx();
    if (!file || !c) return;
    this.uploading.set(s.source_name);
    this.uploadError.update(({ [s.source_name]: _drop, ...rest }) => rest);
    this.dryRun.set(null);
    // uploadInputChunked sends files above 5 MiB in chunks and smaller ones in one request.
    this.api
      .uploadInputChunked(file, s.sheet ?? null, c.control_id)
      .pipe(
        map(uploadedName),
        switchMap((filename) =>
          this.api
            .validateSource(c.control_id, {
              source_name: s.source_name,
              filename,
              version: c.control_version,
              rules_source: this.rulesSource() ?? undefined,
            })
            .pipe(map((result) => ({ filename, result }))),
        ),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe({
        next: ({ filename, result }) => {
          this.uploading.set(null);
          this.choices.update((all) => ({ ...all, [s.source_name]: { action: 'replace', filename, valid: result.ok } }));
          this.validations.update((v) => ({ ...v, [s.source_name]: result }));
        },
        error: (e: HttpErrorResponse) => {
          this.uploading.set(null);
          this.uploadError.update((u) => ({ ...u, [s.source_name]: errorDetail(e).message ?? 'EXECUTIONS.RERUN_FORM.ERR_UPLOAD_FAILED' }));
        },
      });
  }

  protected toggleAck(code: string, checked: boolean): void {
    this.acks.update((s) => {
      const next = new Set(s);
      if (checked) next.add(code);
      else next.delete(code);
      return next;
    });
  }

  protected setRulesSource(value: RulesSource): void {
    this.rulesSource.set(value);
    this.dryRun.set(null);
  }

  protected runDryRun(): void {
    const c = this.ctx();
    if (!c || this.dryRunning()) return;
    this.dryRunning.set(true);
    this.dryRunError.set(false);
    this.api
      .dryRun(c.control_id, {
        sources: dryRunSources(c, this.choices(), this.rulesSource()),
        version: c.control_version,
        rules_source: this.rulesSource() ?? undefined,
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (r) => {
          this.dryRunning.set(false);
          this.dryRun.set(r);
        },
        error: () => {
          this.dryRunning.set(false);
          this.dryRunError.set(true);
        },
      });
  }

  protected submit(): void {
    const c = this.ctx();
    if (!c || !this.canSubmit()) return;
    const req = buildRerunRequest(c, this.choices(), this.acks(), this.controlDate(), this.rulesSource(), '');
    // Same payload → same key (kept in sessionStorage), so a retry can never start two runs.
    const key = rerunIdempotencyKey(this.runId(), JSON.stringify(req), sessionStorage, () => crypto.randomUUID());
    this.submitting.set(true);
    this.submitError.set(null);
    this.api
      .rerunExecution(this.runId(), { ...req, idempotency_key: key })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (accepted) => {
          this.submitting.set(false);
          clearRerunKey(this.runId(), sessionStorage);
          this.toast.success('EXECUTIONS.RERUN_FORM.SUBMITTED');
          void this.router.navigate(['/executions', accepted.run_id]);
          this.closed.emit();
        },
        error: (e: HttpErrorResponse) => {
          this.submitting.set(false);
          const d = errorDetail(e);
          if (d.code === 'RERUN_CONTEXT_CHANGED') this.submitError.set({ key: 'EXECUTIONS.RERUN_FORM.ERR_CONTEXT_CHANGED', refresh: true });
          else this.submitError.set({ key: 'EXECUTIONS.RERUN_FORM.ERR_SUBMIT', message: d.message });
        },
      });
  }

  /** i18n key for known issue codes; otherwise the server message is shown as is. */
  protected issueKey(issue: RerunIssue): string {
    if (issue.code.startsWith('unverifiable:')) return 'EXECUTIONS.RERUN_FORM.ISSUE.UNVERIFIABLE';
    return KNOWN_ISSUES.has(issue.code) ? `EXECUTIONS.RERUN_FORM.ISSUE.${issue.code.toUpperCase()}` : issue.message;
  }

  protected warningsFor(required: boolean): RerunIssue[] {
    const codes = new Set(this.required());
    return (this.ctx()?.warnings ?? []).filter((w) => codes.has(w.code) === required && (required || !w.requires_acknowledgement));
  }

  protected sourceBlocker(name: string): RerunIssue | undefined {
    return this.ctx()?.blockers.find((b) => b.source_name === name);
  }

  close(): void {
    this.closed.emit();
  }
}
