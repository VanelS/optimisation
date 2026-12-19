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
  signal,
  untracked,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { Subscription } from 'rxjs';
import { Api } from '../../../core/api';
import { ControlSummary, ExecutionSummary } from '../../../core/models';
import { ToastService } from '../../../core/toast.service';
import { UrlStateService } from '../../../services/url-state.service';
import { EmptyStateComponent } from '../../../shared/empty-state.component';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { SpinnerComponent } from '../../../shared/spinner.component';
import { StatusBadgeComponent } from '../../../shared/status-badge.component';
import { fusedRun } from '../execution-detail/fused-run';
import { RerunConfirmation } from '../rerun-confirmation/rerun-confirmation';

/** `halted` (stopped at the enrichment, waiting for a decision) no longer changes by itself: terminal for the poll. */
export const TERMINAL_STATUSES = new Set(['succeeded', 'failed', 'halted']);
export const isTerminal = (status: string | null | undefined): boolean => TERMINAL_STATUSES.has(status ?? '');
const LIMIT = 100;
const POLL_MS = 2000;
const STATUSES = ['succeeded', 'failed', 'halted', 'running', 'queued'];

/**
 * Applies a fresh first page to the loaded list: updated runs in place, new runs on top.
 * Under a status filter, an active run missing from the page has left the filter: drop it,
 * otherwise it would stay "running" forever and keep the poll alive.
 */
export function mergeRuns(current: ExecutionSummary[], fresh: ExecutionSummary[], statusFiltered = false): ExecutionSummary[] {
  const byId = new Map(fresh.map((e) => [e.run_id, e]));
  const known = new Set(current.map((e) => e.run_id));
  const kept = current.flatMap((e) => {
    const updated = byId.get(e.run_id);
    if (updated) return [updated];
    return statusFiltered && !isTerminal(e.status) ? [] : [e];
  });
  return [...fresh.filter((e) => !known.has(e.run_id)), ...kept];
}

/** Run history: filters (mirrored in the URL when not scoped), polling while runs are active. */
@Component({
  selector: 'hermes-executions-list',
  imports: [
    A11yModule,
    RouterLink,
    TranslatePipe,
    ...FORMAT_PIPES,
    IconComponent,
    SpinnerComponent,
    StatusBadgeComponent,
    EmptyStateComponent,
    RerunConfirmation,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[class.scoped]': 'scoped()', '(document:keydown.escape)': 'cancelDelete()' },
  templateUrl: './executions-list.html',
  styleUrl: './executions-list.scss',
})
export class ExecutionsList implements OnInit {
  private readonly api = inject(Api);
  private readonly route = inject(ActivatedRoute);
  private readonly urlState = inject(UrlStateService);
  private readonly toast = inject(ToastService);
  private readonly destroyRef = inject(DestroyRef);

  /** Set inside a control's space: no control filter, no URL state, no page heading. */
  readonly scopedControlId = input<string | null>(null);

  protected readonly statuses = STATUSES;
  protected readonly isTerminal = isTerminal;
  /** Coherence KO that stopped a fused run at its enrichment. */
  protected readonly haltedKo = (e: ExecutionSummary): number => fusedRun(e)?.koByStatus['ko'] ?? 0;
  protected readonly scoped = computed(() => !!this.scopedControlId());

  protected readonly controls = signal<ControlSummary[]>([]);
  protected readonly labels = computed(() => new Map(this.controls().map((c) => [c.control_id, c.label])));
  protected readonly controlFilter = signal('');
  protected readonly statusFilter = signal('');
  protected readonly from = signal('');
  protected readonly to = signal('');
  protected readonly hasFilters = computed(
    () => !!(this.statusFilter() || this.from() || this.to() || (!this.scoped() && this.controlFilter())),
  );

  protected readonly items = signal<ExecutionSummary[]>([]);
  protected readonly loaded = signal(false);
  protected readonly loading = signal(false);
  protected readonly loadingMore = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly hasMore = signal(false);

  protected readonly rerunId = signal<string | null>(null);
  protected readonly deleteTarget = signal<ExecutionSummary | null>(null);
  protected readonly deleting = signal(false);
  protected readonly deleteError = signal<string | null>(null);

  private readonly ready = signal(false);
  private readonly query = computed(() => ({
    control_id: this.scopedControlId() ?? (this.controlFilter() || null),
    status: this.statusFilter() || null,
    since: this.from() || null,
    // `until` is compared to full timestamps: make the "To" day inclusive.
    until: this.to() ? `${this.to()}T23:59:59` : null,
  }));
  private listSub?: Subscription;
  private pollSub?: Subscription;
  private pollTimer?: ReturnType<typeof setTimeout>;

  constructor() {
    effect(() => {
      if (!this.ready()) return;
      this.query();
      untracked(() => this.load());
    });
    this.destroyRef.onDestroy(() => this.stop());
  }

  ngOnInit(): void {
    if (!this.scoped()) {
      // Follow the URL, not only its first value: Back/Forward and deep links must move the filters.
      this.route.queryParamMap.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((q) => {
        this.controlFilter.set(q.get('control') ?? '');
        this.statusFilter.set(q.get('status') ?? '');
        this.from.set(q.get('from') ?? '');
        this.to.set(q.get('to') ?? '');
      });
      this.api.listControls().subscribe({ next: (c) => this.controls.set(c), error: () => this.controls.set([]) });
    }
    this.ready.set(true);
  }

  protected load(): void {
    this.stop();
    this.loading.set(true);
    this.error.set(null);
    this.listSub = this.api.listExecutions({ ...this.query(), limit: LIMIT, offset: 0 }).subscribe({
      next: (list) => {
        this.items.set(list);
        this.hasMore.set(list.length === LIMIT);
        this.loading.set(false);
        this.loaded.set(true);
        this.schedulePoll();
      },
      error: () => {
        this.loading.set(false);
        this.error.set('EXECUTIONS.LOAD_ERROR');
      },
    });
  }

  protected loadMore(): void {
    if (this.loadingMore()) return;
    this.loadingMore.set(true);
    this.api.listExecutions({ ...this.query(), limit: LIMIT, offset: this.items().length }).subscribe({
      next: (page) => {
        const known = new Set(this.items().map((e) => e.run_id));
        this.items.update((cur) => [...cur, ...page.filter((e) => !known.has(e.run_id))]);
        this.hasMore.set(page.length === LIMIT);
        this.loadingMore.set(false);
      },
      error: () => {
        this.loadingMore.set(false);
        this.toast.error('EXECUTIONS.LOAD_ERROR');
      },
    });
  }

  private schedulePoll(): void {
    clearTimeout(this.pollTimer);
    if (!this.items().some((e) => !isTerminal(e.status))) return;
    this.pollTimer = setTimeout(() => {
      this.pollSub = this.api.listExecutions({ ...this.query(), limit: LIMIT, offset: 0 }).subscribe({
        next: (fresh) => {
          this.items.update((cur) => mergeRuns(cur, fresh, !!this.statusFilter()));
          this.schedulePoll();
        },
        // Keep polling through transient failures; the next tick retries.
        error: () => this.schedulePoll(),
      });
    }, POLL_MS);
  }

  private stop(): void {
    clearTimeout(this.pollTimer);
    this.listSub?.unsubscribe();
    this.pollSub?.unsubscribe();
  }

  // ---- filters ----
  protected setFilter(which: 'control' | 'status' | 'from' | 'to', value: string): void {
    const target = { control: this.controlFilter, status: this.statusFilter, from: this.from, to: this.to }[which];
    target.set(value);
    this.syncUrl();
  }

  protected clear(): void {
    this.controlFilter.set('');
    this.statusFilter.set('');
    this.from.set('');
    this.to.set('');
    this.syncUrl();
  }

  private syncUrl(): void {
    if (this.scoped()) return;
    this.urlState.setParams(this.route, {
      control: this.controlFilter(),
      status: this.statusFilter(),
      from: this.from(),
      to: this.to(),
    });
  }

  // ---- delete ----
  protected askDelete(e: ExecutionSummary): void {
    this.deleteError.set(null);
    this.deleteTarget.set(e);
  }

  protected cancelDelete(): void {
    if (!this.deleting()) this.deleteTarget.set(null);
  }

  protected confirmDelete(): void {
    const target = this.deleteTarget();
    if (!target || this.deleting()) return;
    this.deleting.set(true);
    this.deleteError.set(null);
    this.api.deleteExecution(target.run_id).subscribe({
      next: () => {
        this.deleting.set(false);
        this.deleteTarget.set(null);
        this.items.update((list) => list.filter((e) => e.run_id !== target.run_id));
        this.toast.success('EXECUTIONS.DELETED');
      },
      error: (err: HttpErrorResponse) => {
        this.deleting.set(false);
        const code = (err.error as { detail?: { code?: string } } | null)?.detail?.code;
        this.deleteError.set(
          err.status !== 409
            ? 'EXECUTIONS.DELETE_ERROR'
            : code === 'audit_publication_retained'
              ? 'EXECUTIONS.DELETE_RETAINED'
              : 'EXECUTIONS.DELETE_RUNNING',
        );
      },
    });
  }

  protected rerunClosed(): void {
    this.rerunId.set(null);
    this.load();
  }
}
