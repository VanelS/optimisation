import { HttpErrorResponse } from '@angular/common/http';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  signal,
  untracked,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { Subscription, map, switchMap, takeWhile, timer } from 'rxjs';
import { Api } from '../../core/api';
import { InputFileUploaded } from '../../core/models';
import { FORMAT_PIPES } from '../format.pipes';
import { IconComponent } from '../icon.component';
import { SpinnerComponent } from '../spinner.component';
import { StatusBadgeComponent } from '../status-badge.component';
import {
  AssistantCapabilities,
  AssistantConfirmation,
  AssistantControlDetail,
  AssistantControlSummary,
  AssistantExecutionSummary,
  AssistantInputEntry,
  AssistantOperation,
  AssistantOperationStatus,
  AssistantPreparationResult,
  assistantErrorCode,
  confirmKey,
  confirmationKey,
  writeSession,
} from './assistant.models';

type Step = 'control' | 'sources' | 'prepared' | 'submitted';
const STATUS_POLL_MS = 2000;
const SEARCH_DEBOUNCE_MS = 250;

/** Prepare → confirm → follow a control run from the assistant. Confirmation is UI-only. */
@Component({
  selector: 'app-assistant-operation',
  imports: [TranslatePipe, RouterLink, IconComponent, SpinnerComponent, StatusBadgeComponent, ...FORMAT_PIPES],
  templateUrl: './assistant-operation.html',
  styleUrl: './assistant-operation.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AssistantOperationComponent {
  private readonly api = inject(Api);
  private readonly translate = inject(TranslateService);
  private readonly destroyRef = inject(DestroyRef);

  readonly conversationId = input.required<string>();
  readonly capabilities = input.required<AssistantCapabilities>();

  protected readonly steps: Step[] = ['control', 'sources', 'prepared', 'submitted'];

  // Previous operations of the conversation
  protected readonly operations = signal<AssistantOperation[]>([]);
  protected readonly operationsLoading = signal(false);

  // Control selection
  protected readonly query = signal('');
  protected readonly results = signal<AssistantControlSummary[]>([]);
  protected readonly searching = signal(false);
  protected readonly searchError = signal(false);
  protected readonly control = signal<AssistantControlSummary | null>(null);
  protected readonly version = signal('');
  protected readonly detail = signal<AssistantControlDetail | null>(null);
  protected readonly detailLoading = signal(false);
  protected readonly detailError = signal(false);
  protected readonly controlDate = signal('');

  // Operation
  protected readonly operation = signal<AssistantOperation | null>(null);
  protected readonly inputs = signal<AssistantInputEntry[]>([]);
  protected readonly inputsLoading = signal(false);
  protected readonly refs = signal<Record<string, string>>({});
  protected readonly uploading = signal<string | null>(null);
  protected readonly preparation = signal<AssistantPreparationResult | null>(null);
  protected readonly status = signal<AssistantOperationStatus | null>(null);
  protected readonly summary = signal<AssistantExecutionSummary | null>(null);
  protected readonly busy = signal<'create' | 'prepare' | 'confirm' | null>(null);
  protected readonly error = signal<{ key: string; code: string | null } | null>(null);

  protected readonly step = computed<Step>(() => {
    const op = this.operation();
    if (!op) return 'control';
    if (op.state === 'submitted') return 'submitted';
    return op.state === 'prepared' && this.preparation() ? 'prepared' : 'sources';
  });
  protected readonly missingRequired = computed(() =>
    (this.detail()?.sources ?? []).filter((s) => s.required && !this.refs()[s.name]).map((s) => s.name),
  );
  protected readonly canConfirm = computed(() => {
    const p = this.preparation();
    return (
      this.capabilities().can_confirm &&
      !!this.operation()?.can_confirm &&
      !!p?.ready &&
      !p.blockers.length &&
      !!this.operation()?.preparation
    );
  });
  protected readonly sourceRows = computed(() => {
    const prep = this.operation()?.preparation;
    if (!prep) return [];
    return Object.keys(prep.source_sha).map((name) => ({ name, sha: prep.source_sha[name], rows: prep.row_counts[name] ?? null }));
  });
  protected readonly counts = computed(() => Object.entries(this.summary()?.status_counts ?? {}));

  private searchTimer?: ReturnType<typeof setTimeout>;
  private searchSub?: Subscription;
  private pollSub?: Subscription;

  constructor() {
    effect(() => {
      const id = this.conversationId();
      untracked(() => {
        this.newOperation();
        this.control.set(null);
        this.detail.set(null);
        this.loadOperations(id);
        this.runSearch();
      });
    });
    this.destroyRef.onDestroy(() => {
      clearTimeout(this.searchTimer);
      this.searchSub?.unsubscribe();
      this.pollSub?.unsubscribe();
    });
  }

  // ---------- Operations list ----------
  private loadOperations(conversationId: string): void {
    this.operationsLoading.set(true);
    this.api
      .listAssistantOperations<AssistantOperation>(conversationId, 20)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (list) => {
          if (conversationId !== this.conversationId()) return;
          this.operations.set(list);
          this.operationsLoading.set(false);
        },
        error: () => this.operationsLoading.set(false),
      });
  }

  private remember(op: AssistantOperation): void {
    this.operation.set(op);
    this.operations.update((list) => [op, ...list.filter((o) => o.id !== op.id)]);
  }

  protected resume(op: AssistantOperation): void {
    this.newOperation();
    this.operation.set(op);
    this.refs.set({ ...op.sources });
    this.control.set({ control_id: op.control_id, label: op.control_id, champion: op.version, versions: [op.version], source_names: [] });
    this.version.set(op.version);
    this.loadDetail();
    if (op.state === 'submitted') {
      this.followStatus();
      return;
    }
    if (op.state === 'prepared' && op.preparation) {
      this.preparation.set({
        operation: op,
        ready: true,
        blockers: [],
        warnings: op.preparation.warnings,
        expected_exports: op.preparation.expected_exports,
        business_ai_calls: 0,
        business_ai_cost_eur: 0,
      });
    }
    if (op.state !== 'expired') this.loadInputs();
  }

  protected newOperation(): void {
    this.pollSub?.unsubscribe();
    this.operation.set(null);
    this.preparation.set(null);
    this.status.set(null);
    this.summary.set(null);
    this.refs.set({});
    this.error.set(null);
    this.busy.set(null);
  }

  // ---------- Control search and selection ----------
  protected onQuery(value: string): void {
    this.query.set(value);
    clearTimeout(this.searchTimer);
    this.searchTimer = setTimeout(() => this.runSearch(), SEARCH_DEBOUNCE_MS);
  }

  protected runSearch(): void {
    this.searchSub?.unsubscribe();
    this.searching.set(true);
    this.searchError.set(false);
    this.searchSub = this.api.searchAssistantControls(this.query().trim(), 20).subscribe({
      next: (list) => {
        this.results.set(list);
        this.searching.set(false);
      },
      error: () => {
        this.searching.set(false);
        this.searchError.set(true);
      },
    });
  }

  protected selectControl(c: AssistantControlSummary): void {
    this.control.set(c);
    this.version.set(c.champion ?? c.versions[c.versions.length - 1] ?? '');
    this.error.set(null);
    this.loadDetail();
  }

  protected setVersion(v: string): void {
    this.version.set(v);
    this.loadDetail();
  }

  protected loadDetail(): void {
    const c = this.control();
    if (!c || !this.version()) return;
    this.detailLoading.set(true);
    this.detailError.set(false);
    this.api
      .getAssistantControl<AssistantControlDetail>(c.control_id, this.version())
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (d) => {
          this.detail.set(d);
          this.detailLoading.set(false);
          if (this.control()?.label === d.control_id) this.control.update((x) => (x ? { ...x, label: d.label } : x));
        },
        error: () => {
          this.detail.set(null);
          this.detailLoading.set(false);
          this.detailError.set(true);
        },
      });
  }

  protected start(): void {
    const c = this.control();
    if (!c || this.busy()) return;
    this.busy.set('create');
    this.error.set(null);
    this.api
      .createAssistantOperation<AssistantOperation>({
        conversation_id: this.conversationId(),
        control_id: c.control_id,
        version: this.version(),
        control_date: this.controlDate() || null,
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (op) => {
          this.busy.set(null);
          this.remember(op);
          this.refs.set({});
          this.loadInputs();
        },
        error: (e) => this.fail(e),
      });
  }

  // ---------- Sources ----------
  protected loadInputs(): void {
    this.inputsLoading.set(true);
    this.api
      .listAssistantInputs<AssistantInputEntry>(100, 0)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (list) => {
          this.inputs.set(list);
          this.inputsLoading.set(false);
        },
        error: (e) => {
          this.inputsLoading.set(false);
          this.fail(e);
        },
      });
  }

  protected pick(source: string, ref: string): void {
    this.refs.update((r) => {
      const next = { ...r };
      if (ref) next[source] = ref;
      else delete next[source];
      return next;
    });
  }

  protected upload(source: string, sheet: string | null, event: Event): void {
    const el = event.target as HTMLInputElement;
    const file = el.files?.[0];
    el.value = '';
    const op = this.operation();
    if (!file || !op) return;
    this.uploading.set(source);
    this.error.set(null);
    this.api
      .uploadInputChunked(file, sheet, op.control_id)
      .pipe(
        switchMap((uploaded: InputFileUploaded) =>
          this.api.listAssistantInputs<AssistantInputEntry>(100, 0).pipe(map((list) => ({ uploaded, list }))),
        ),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe({
        next: ({ uploaded, list }) => {
          this.uploading.set(null);
          this.inputs.set(list);
          // POST /inputs answers { name, size, modified_at }; the assistant addresses files by ref.
          const name = uploaded.name ?? file.name;
          const entry = list.find((i) => i.name === name);
          if (entry) this.pick(source, entry.ref);
          else this.error.set({ key: 'ASSISTANT.RUN.UPLOAD_NOT_LISTED', code: null });
        },
        error: () => {
          this.uploading.set(null);
          this.error.set({ key: 'ASSISTANT.RUN.UPLOAD_FAILED', code: null });
        },
      });
  }

  // ---------- Prepare / confirm ----------
  protected prepare(): void {
    const op = this.operation();
    if (!op || this.busy() || this.missingRequired().length) return;
    this.busy.set('prepare');
    this.error.set(null);
    this.api
      .selectAssistantSources<AssistantOperation>(op.id, { revision: op.revision, refs: this.refs() })
      .pipe(
        switchMap((updated) => {
          this.remember(updated);
          return this.api.prepareAssistantOperation<AssistantPreparationResult>(updated.id, updated.revision);
        }),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe({
        next: (result) => {
          this.busy.set(null);
          this.remember(result.operation);
          this.preparation.set(result);
        },
        error: (e) => this.fail(e),
      });
  }

  protected editSources(): void {
    this.preparation.set(null);
    this.error.set(null);
    if (!this.inputs().length) this.loadInputs();
  }

  protected confirm(): void {
    const op = this.operation();
    const prep = op?.preparation;
    if (!op || !prep || this.busy() || !this.canConfirm()) return;
    const key = confirmationKey(op.id, op.revision, prep.fingerprint);
    this.busy.set('confirm');
    this.error.set(null);
    this.api
      .confirmAssistantOperation<AssistantConfirmation>(op.id, {
        revision: op.revision,
        preparation_fingerprint: prep.fingerprint,
        key,
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (res) => {
          this.busy.set(null);
          writeSession(confirmKey(op.id, op.revision, prep.fingerprint), null);
          this.remember(res.operation);
          this.followStatus();
        },
        // The key stays in sessionStorage: a retry replays the same submission.
        error: (e) => this.fail(e),
      });
  }

  // ---------- Status ----------
  private followStatus(): void {
    const op = this.operation();
    if (!op) return;
    this.pollSub?.unsubscribe();
    this.pollSub = timer(0, STATUS_POLL_MS)
      .pipe(
        switchMap(() => this.api.getAssistantOperationStatus<AssistantOperationStatus>(op.id)),
        takeWhile((s) => !s.is_terminal, true),
      )
      .subscribe({
        next: (s) => {
          this.status.set(s);
          this.operation.set(s.operation);
          if (s.is_terminal) this.loadSummary(op.id);
        },
        error: (e) => this.fail(e),
      });
  }

  private loadSummary(id: string): void {
    this.api
      .getAssistantExecutionSummary<AssistantExecutionSummary>(id)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({ next: (s) => this.summary.set(s), error: (e) => this.fail(e) });
  }

  protected retryStatus(): void {
    this.error.set(null);
    this.followStatus();
  }

  private fail(e: unknown): void {
    this.busy.set(null);
    const code = assistantErrorCode(e);
    const err = { key: errorKey(this.translate, code, (e as HttpErrorResponse)?.status), code };
    this.error.set(err);
    const op = this.operation();
    if (code === 'operation_conflict' && op) {
      // Another tab moved the operation on: show its real state, keep the explanation.
      this.api
        .getAssistantOperation<AssistantOperation>(op.id)
        .pipe(takeUntilDestroyed(this.destroyRef))
        .subscribe((fresh) => {
          this.resume(fresh);
          this.error.set(err);
        });
    }
  }

  protected issueKey(code: string): string {
    return errorKey(this.translate, code);
  }
  protected shortSha(sha: string | null | undefined): string {
    return sha ? sha.slice(0, 12) : '—';
  }
  protected inputName(ref: string | undefined): string {
    return this.inputs().find((i) => i.ref === ref)?.name ?? (ref ? ref.slice(0, 12) : '');
  }
}

/** ASSISTANT.ERRORS.<code> when translated, else a status-based message. */
export function errorKey(translate: TranslateService, code: string | null, status?: number): string {
  if (code) {
    const key = `ASSISTANT.ERRORS.${code}`;
    if (translate.instant(key) !== key) return key;
  }
  if (status === 0) return 'ASSISTANT.ERRORS.network';
  return code ? 'ASSISTANT.ERRORS.generic_with_code' : 'ASSISTANT.ERRORS.generic';
}
