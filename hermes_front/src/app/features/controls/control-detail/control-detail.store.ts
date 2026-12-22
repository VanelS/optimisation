import { HttpErrorResponse } from '@angular/common/http';
import { DestroyRef, Injectable, computed, inject, signal } from '@angular/core';
import { Observable, Subscription } from 'rxjs';
import { Api } from '../../../core/api';
import { ControlSummary, Disposition, EvidenceListResponse, RuleSummary } from '../../../core/models';
import {
  ControlDefinition,
  SECTION_SETTING_ID,
  isCategorizationControl,
  judgeRules,
} from './control-definition';

export type SummaryState = 'none' | 'loading' | 'ready' | 'unavailable';

/**
 * State shared by the control-detail tabs (provided by ControlDetail). Tabs read from here and
 * perform their own writes through Api, then call one of the refresh methods.
 */
@Injectable()
export class ControlDetailStore {
  private readonly api = inject(Api);
  private readonly subs = new Map<string, Subscription>();

  readonly controlId = signal('');
  readonly control = signal<ControlSummary | null>(null);
  readonly loading = signal(false);
  readonly error = signal<'not_found' | 'load' | null>(null);

  readonly definition = signal<ControlDefinition | null>(null);
  readonly definitionVersion = signal<string | null>(null);
  readonly definitionState = signal<'idle' | 'loading' | 'ready' | 'error'>('idle');

  readonly dispositions = signal<Disposition[] | null>(null);
  readonly dispositionsError = signal(false);
  readonly evidence = signal<EvidenceListResponse | null>(null);
  readonly evidenceError = signal(false);

  readonly rulesSummary = signal<RuleSummary[] | null>(null);
  readonly rulesSummaryState = signal<SummaryState>('none');
  private rulesSummaryRunId: string | null = null;

  /** Launch draft (persisted by the 'control-detail' session draft). */
  readonly controlDate = signal('');
  readonly selectedVersion = signal<string | null>(null);

  readonly champion = computed(() => this.control()?.champion ?? null);
  /** False when the administration console reserves the promotion to other roles than the reader's. */
  readonly canPromote = computed(() => this.control()?.can_promote ?? true);
  readonly versions = computed(() => this.control()?.versions ?? []);
  readonly lastRun = computed(() => this.control()?.last_execution ?? null);
  readonly lastRunId = computed(() => this.lastRun()?.run_id ?? null);
  readonly lastRunSucceeded = computed(() => this.lastRun()?.status === 'succeeded');
  readonly isSectionSetting = computed(() => this.controlId() === SECTION_SETTING_ID);
  readonly isCategorization = computed(() => isCategorizationControl(this.controlId()));
  readonly rules = computed(() => judgeRules(this.definition()));
  readonly activeDispositionCount = computed(() => this.dispositions()?.filter((d) => !d.revoked_at).length ?? 0);

  constructor() {
    inject(DestroyRef).onDestroy(() => this.subs.forEach((s) => s.unsubscribe()));
  }

  load(id: string): void {
    this.controlId.set(id);
    this.control.set(null);
    this.definition.set(null);
    this.definitionVersion.set(null);
    this.definitionState.set('idle');
    this.dispositions.set(null);
    this.evidence.set(null);
    this.rulesSummary.set(null);
    this.rulesSummaryState.set('none');
    this.rulesSummaryRunId = null;
    this.refreshControl();
    this.refreshDispositions();
    this.refreshEvidence();
  }

  /** Reloads the summary, and the champion definition when the champion changed. */
  refreshControl(): void {
    const id = this.controlId();
    this.loading.set(true);
    this.error.set(null);
    this.track('control', this.api.getControl(id), {
      next: (c) => {
        this.control.set(c);
        this.loading.set(false);
        if (c.champion && c.champion !== this.definitionVersion()) this.loadDefinition(c.champion);
      },
      error: (e) => {
        this.loading.set(false);
        this.error.set(e.status === 404 ? 'not_found' : 'load');
      },
    });
  }

  loadDefinition(version: string): void {
    this.definitionState.set('loading');
    this.track('definition', this.api.getVersion(this.controlId(), version), {
      next: (doc) => {
        this.definition.set(doc as unknown as ControlDefinition);
        this.definitionVersion.set(version);
        this.definitionState.set('ready');
      },
      error: () => this.definitionState.set('error'),
    });
  }

  refreshDispositions(): void {
    this.dispositionsError.set(false);
    this.track('dispositions', this.api.listDispositions(this.controlId()), {
      next: (list) => this.dispositions.set(list),
      error: () => this.dispositionsError.set(true),
    });
  }

  refreshEvidence(): void {
    this.evidenceError.set(false);
    this.track('evidence', this.api.listEvidence(this.controlId()), {
      next: (res) => this.evidence.set(res),
      error: () => this.evidenceError.set(true),
    });
  }

  /** Rule counts of the last execution, when it succeeded (idempotent per run). */
  ensureRulesSummary(): void {
    const runId = this.lastRunSucceeded() ? this.lastRunId() : null;
    if (runId === this.rulesSummaryRunId && this.rulesSummaryState() !== 'none') return;
    this.rulesSummaryRunId = runId;
    this.rulesSummary.set(null);
    if (!runId) {
      this.rulesSummaryState.set('none');
      return;
    }
    this.rulesSummaryState.set('loading');
    this.track('rulesSummary', this.api.getRulesSummary(runId), {
      next: (rows) => {
        this.rulesSummary.set(rows);
        this.rulesSummaryState.set('ready');
      },
      // The summary is optional context: the rules stay visible without figures.
      error: () => this.rulesSummaryState.set('unavailable'),
    });
  }

  private track<T>(
    key: string,
    source: Observable<T>,
    handlers: { next: (value: T) => void; error: (e: HttpErrorResponse) => void },
  ): void {
    this.subs.get(key)?.unsubscribe();
    this.subs.set(key, source.subscribe(handlers));
  }
}
