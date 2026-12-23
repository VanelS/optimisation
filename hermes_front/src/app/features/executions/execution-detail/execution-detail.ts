import { NgTemplateOutlet } from '@angular/common';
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
  viewChild,
  WritableSignal,
} from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { Observable, Subscription, catchError, of } from 'rxjs';
import { Api } from '../../../core/api';
import {
  ArtifactEntry,
  ExecutionDetail as ExecutionDetailModel,
  JudgedRow,
  RuleSummary,
  StepProgress,
} from '../../../core/models';
import { LocalStorage } from '../../../services/local-storage';
import { UrlStateService } from '../../../services/url-state.service';
import { EmptyStateComponent } from '../../../shared/empty-state.component';
import { ExecutionChat } from '../../../shared/execution-chat/execution-chat';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { NodeTimeline } from '../../../shared/node-timeline/node-timeline';
import { SpinnerComponent } from '../../../shared/spinner.component';
import { StatusBadgeComponent } from '../../../shared/status-badge.component';
import { SectionSettingResults } from '../../controls/section-setting-results/section-setting-results';
import { DispositionPanel } from '../../disposition/disposition-panel';
import { EvaluationPanel } from '../categorization-evaluations/evaluation-panel';
import { EvaluationView } from '../categorization-evaluations/evaluation-view';
import { RerunConfirmation } from '../rerun-confirmation/rerun-confirmation';
import { EvaluateRequest } from '../rows-grid/evaluation-rows';
import { RowsGrid } from '../rows-grid/rows-grid';
import { splitArtifacts } from './artifact-groups';
import {
  OriginsView,
  blockingOrigins,
  causesByFile,
  originsView,
  reviewOrigins,
  ruleOrigins,
  splitCauses,
  withoutCause,
} from './anomaly-origins';
import { AnomalyOrigins } from './anomaly-origins.component';
import { OriginsByFile } from './origins-by-file.component';
import { CategorizationSteps } from './categorization-steps.component';
import { CoherenceChecks, checkLabel } from './coherence-checks.component';
import { FilterReportTable } from './filter-report.component';
import { chosenSteps, coherenceChecks, filterReport, fusedGate, rulesByCheck, runPass2 } from './fused-gate';
import { FusedPhase, fusedRun, haltRules, phaseGroups, timelineItems } from './fused-run';
import { FusedRunApi } from './fused-run-api';
import { HaltCard } from './halt-card';
import { HaltVerdict } from './halt-verdict.component';
import { PerimetersApi, perimetersFailure, regenerationError } from './perimeters-api';
import { RunSource, RunSourcesApi, shortSha } from './run-sources-api';

const POLL_MS = 2000;
/** Rules shown in the synthesis, worst first. */
const TOP_RULES = 5;
/** Every value to fix, by source: written by the OD generation next to its synthesis when it has anomalies. */
const ORIGINS_FILE = 'anomaly_origins.csv';
/** The user's choice of listing the causes of a halted run by check or by file, kept from one run to the next. */
const ORIGINS_VIEW_KEY = 'executions.origins-view';
const CATEGORIZATION = 'manual_entries_categorization';
/** Failures the user repairs by correcting the mapping and relaunching from the control. */
export const isMappingError = (error: string | null | undefined): boolean =>
  /mapping|contradict|correspondance/i.test(error ?? '');

type Load<T> = { data: T | null; error: boolean };
interface StepView extends StepProgress {
  depth: number;
  pct: number | null;
}

/** Steps in display order (ordinal), children right under their parent. */
export function orderSteps(steps: StepProgress[]): StepView[] {
  const sorted = [...steps].sort((a, b) => a.ordinal - b.ordinal);
  const keys = new Set(sorted.map((s) => s.step_key));
  const view = (s: StepProgress, depth: number): StepView => ({
    ...s,
    depth,
    pct: s.total ? Math.min(100, Math.round((s.done / s.total) * 100)) : null,
  });
  const out: StepView[] = [];
  for (const root of sorted.filter((s) => !s.parent_key || !keys.has(s.parent_key))) {
    out.push(view(root, 0));
    for (const child of sorted.filter((s) => s.parent_key === root.step_key)) out.push(view(child, 1));
  }
  return out;
}

/** One run: live progress until terminal, then results, rows, judgements and artifacts. */
@Component({
  selector: 'hermes-execution-detail',
  imports: [
    NgTemplateOutlet,
    RouterLink,
    TranslatePipe,
    ...FORMAT_PIPES,
    IconComponent,
    SpinnerComponent,
    StatusBadgeComponent,
    EmptyStateComponent,
    NodeTimeline,
    AnomalyOrigins,
    OriginsByFile,
    RowsGrid,
    DispositionPanel,
    RerunConfirmation,
    EvaluationPanel,
    EvaluationView,
    ExecutionChat,
    SectionSettingResults,
    HaltCard,
    HaltVerdict,
    CoherenceChecks,
    FilterReportTable,
    CategorizationSteps,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './execution-detail.html',
  styleUrl: './execution-detail.scss',
})
export class ExecutionDetail {
  protected readonly api = inject(Api);
  private readonly perimetersApi = inject(PerimetersApi);
  protected readonly sourcesApi = inject(RunSourcesApi);
  private readonly fusedApi = inject(FusedRunApi);
  private readonly storage = inject(LocalStorage);
  protected readonly shortSha = shortSha;
  private readonly fragment = toSignal(inject(ActivatedRoute).fragment, { initialValue: null });
  /** Back to where the user came from, not always the executions list. */
  protected readonly backUrl = inject(Router).parseUrl(inject(UrlStateService).executionBackUrl());
  protected readonly backLabel = this.backUrl.toString().startsWith('/executions') ? 'NAV.EXECUTIONS' : 'COMMON.BACK';

  /** Bound from the `:runId` route parameter. */
  readonly runId = input.required<string>();

  protected readonly exec = signal<ExecutionDetailModel | null>(null);
  /** The run id says nothing to a controller: the page is titled by its control. */
  protected readonly controlLabel = signal('');
  protected readonly loadError = signal<string | null>(null);
  protected readonly artifacts = signal<Load<ArtifactEntry[]>>({ data: null, error: false });
  /** Files the run read, with their fingerprint: to compare runs and hand the same files back. */
  protected readonly sources = signal<Load<RunSource[]>>({ data: null, error: false });
  protected readonly rules = signal<Load<RuleSummary[]>>({ data: null, error: false });
  /** Files of the enrichment phase of a fused run that went on to its categorization. */
  protected readonly enrichmentArtifacts = signal<Load<ArtifactEntry[]>>({ data: null, error: false });

  protected readonly panelRows = signal<JudgedRow[] | null>(null);
  /** Row of the lines table open in the analysis panel, with its entry values. */
  protected readonly evaluating = signal<EvaluateRequest | null>(null);
  protected readonly rerunOpen = signal(false);
  protected readonly rowsMode = signal<'judged' | 'evaluation'>('judged');
  protected readonly focusKo = signal(0);
  /** Rules and Rows open as a synthesis; the full tables come on demand. */
  protected readonly rulesOpen = signal(false);
  protected readonly rowsOpen = signal(false);
  protected readonly focusRule = signal('');
  protected readonly grid = viewChild(RowsGrid);

  protected readonly controlId = computed(() => this.exec()?.control_id ?? '');
  protected readonly isCategorization = computed(() => this.controlId() === CATEGORIZATION);
  protected readonly isManualEntries = computed(
    () => this.controlId().includes('manual_entries') || this.controlId().startsWith('ME-'),
  );
  protected readonly isSectionSetting = computed(() => this.controlId() === 'section_setting');
  protected readonly succeeded = computed(() => this.exec()?.status === 'succeeded');
  /** A fused run (enrichment then categorization in one execution), or null. */
  protected readonly fused = computed(() => fusedRun(this.exec()));
  /** Stopped at the enrichment: its enriched rows are read here, a decision is awaited. */
  protected readonly halted = computed(() => this.exec()?.status === 'halted');
  /** Phases of a fused run as they are read: loading, enrichment, categorization. */
  protected readonly stepGroups = computed(() => (this.fused() ? phaseGroups(this.exec()?.steps ?? []) : []));
  /** Why a fused run stopped after its enrichment, and the categorization steps that may be chosen there. */
  protected readonly gate = computed(() => (this.fused() ? fusedGate(this.exec()) : null));
  /** Coherence checks of the enrichment that found entries, while the run waits at its gate. */
  protected readonly checks = computed(() => (this.gate() ? coherenceChecks(this.exec()) : []));
  /** Causes of the checks to review: those of the blocking checks are under the rules that judged them KO. */
  protected readonly checkOrigins = computed(() => reviewOrigins(this.exec(), this.checks()));
  /** The declared checks on each side of the gate: those that block the run, named for a glance, and those only to review. */
  protected readonly blockingChecks = computed(() =>
    this.checks()
      .filter((check) => check.status === 'ko')
      .map((check) => ({ ...check, label: checkLabel(check.key) })),
  );
  protected readonly reviewChecks = computed(() => this.checks().filter((check) => check.status !== 'ko'));
  /** Entries removed filter by filter, from the dropped file to what is categorized. */
  protected readonly filters = computed(() => (this.fused() ? filterReport(this.exec()) : null));
  /** Categorization steps chosen when the run was resumed, with what became of the proposals of pass 2. */
  protected readonly chosen = computed(() => (this.fused() ? chosenSteps(this.exec()) : null));
  protected readonly pass2 = computed(() => runPass2(this.exec()));
  protected readonly timelineItems = timelineItems;
  /** Counts shown with the rows: the run's own, or the enrichment's while the run is halted. */
  protected readonly counts = computed(() => {
    const e = this.exec();
    const by = this.fused()?.koByStatus ?? {};
    return this.halted()
      ? { rows: this.fused()?.rows ?? null, ok: by['ok'] ?? 0, ko: by['ko'] ?? 0, pending: by['pending'] ?? 0 }
      : { rows: e?.n_rows ?? null, ok: e?.n_ok ?? 0, ko: e?.n_ko ?? 0, pending: e?.n_pending ?? 0 };
  });
  protected readonly toJudge = computed(() => (this.succeeded() ? (this.exec()?.n_new_ko ?? 0) : 0));
  protected readonly mappingError = computed(() => isMappingError(this.exec()?.error));
  protected readonly steps = computed(() => orderSteps(this.exec()?.steps ?? []));
  protected readonly rulesSorted = computed(() =>
    [...(this.rules().data ?? [])].sort((a, b) => b.n_ko - a.n_ko || a.rule_name.localeCompare(b.rule_name)),
  );
  protected readonly rulesKo = computed(() => this.rulesSorted().filter((r) => r.n_ko > 0));
  /**
   * Worst rules first. On a halted run: every coherence check that stopped it (not the `pending` ones), because
   * each one has something to fix.
   */
  protected readonly topRules = computed(() =>
    this.halted() ? haltRules(this.exec(), this.rulesKo()) : this.rulesKo().slice(0, TOP_RULES),
  );
  /** Excel and CSV in view; parquet, archives and the rest folded: the business does not use them. */
  /** Where the anomalies of each listed rule come from (an OD run, or the enrichment of a halted fused run). */
  protected readonly originsByRule = computed(() => {
    const origins = this.topRules().map((rule) => [rule.rule_name, ruleOrigins(this.exec(), rule.columns)] as const);
    return new Map(origins.filter(([, found]) => found.length > 0));
  });
  /**
   * The same causes grouped by the file to open, for the one who corrects: those of the KO rules, and at the gate of
   * a fused run those of the checks to review, marked as blocking nothing (unless the check blocks this run).
   */
  protected readonly fileOrigins = computed(() => {
    const review = this.checkOrigins();
    return causesByFile([
      ...this.topRules().map((rule) => ({ name: rule.rule_name, origins: ruleOrigins(this.exec(), rule.columns) })),
      ...this.checks().flatMap((check) => (review[check.key] ? [{ name: check.key, origins: review[check.key], review: !check.escalated }] : [])),
    ]);
  });
  /** The same causes on each side of the gate: what blocks, to fix first, and what only explains checks to review. */
  protected readonly causes = computed(() => splitCauses(this.fileOrigins()));
  protected readonly originsView = signal<OriginsView>(originsView(this.storage.get(ORIGINS_VIEW_KEY)));
  /** Causes shown under the file to open rather than under their check: the user's choice, when there are causes. */
  protected readonly byFile = computed(() => this.originsView() === 'file' && this.fileOrigins().length > 0);
  /** One view at a time: by file, the checks to review keep their line without their causes under it. */
  protected readonly tableOrigins = computed(() => (this.byFile() ? {} : this.checkOrigins()));
  /**
   * Listed by check, each check that blocks has its causes right under it (those of a check to review that blocks
   * this run come with the checks to review), and the rule of the control that judged its entries KO beside them:
   * the declared check and that rule are the same entries under two names, said in one place.
   */
  protected readonly blockingTableOrigins = computed(() => ({ ...blockingOrigins(this.exec(), this.checks()), ...this.checkOrigins() }));
  protected readonly checkRules = computed(() => rulesByCheck(this.blockingChecks(), this.topRules()));
  /** Checks that block and that the run ties to no file: listed by file, they are named on their own. */
  protected readonly unlocatedChecks = computed(() => withoutCause(this.blockingChecks(), this.blockingTableOrigins()));
  /** Link to the file that lists every value to fix, when the run wrote it. */
  protected readonly originsHref = computed(() => {
    const exec = this.exec();
    const written = this.artifacts().data?.some((file) => file.name === ORIGINS_FILE);
    return exec && written ? this.artifactHref(exec.run_id, ORIGINS_FILE, null) : null;
  });
  protected readonly artifactGroups = computed(() => splitArtifacts(this.artifacts().data));
  protected readonly enrichmentGroups = computed(() => splitArtifacts(this.enrichmentArtifacts().data));
  /** Cause when the perimeter workbook, the only Excel of a categorization run, could not be written; null otherwise. */
  protected readonly perimetersFailure = computed(() => perimetersFailure(this.exec()));
  protected readonly regenerating = signal(false);
  /** Server reason of a failed regeneration, '' when it gives none, null when nothing failed. */
  protected readonly regenerateError = signal<string | null>(null);

  private timer?: ReturnType<typeof setTimeout>;
  private subs = new Subscription();
  private focusedFor: string | null = null;

  constructor() {
    effect(() => {
      const id = this.runId();
      untracked(() => this.start(id));
    });
    effect(() => {
      if (this.fragment() === 'dispositions' && this.succeeded()) untracked(() => this.focusDispositions(false));
    });
    inject(DestroyRef).onDestroy(() => this.stop());
  }

  private start(id: string): void {
    this.stop();
    this.subs = new Subscription();
    this.exec.set(null);
    this.controlLabel.set('');
    this.loadError.set(null);
    this.artifacts.set({ data: null, error: false });
    this.sources.set({ data: null, error: false });
    this.rules.set({ data: null, error: false });
    this.enrichmentArtifacts.set({ data: null, error: false });
    this.panelRows.set(null);
    this.evaluating.set(null);
    this.rerunOpen.set(false);
    this.regenerating.set(false);
    this.regenerateError.set(null);
    this.rowsMode.set('judged');
    this.rulesOpen.set(false);
    this.rowsOpen.set(false);
    this.focusRule.set('');
    this.focusedFor = null;
    this.poll(id);
  }

  private stop(): void {
    clearTimeout(this.timer);
    this.subs.unsubscribe();
  }

  private poll(id: string): void {
    this.subs.add(
      this.api.getExecution(id).subscribe({
        next: (d) => {
          const wasTerminal = this.exec()?.is_terminal;
          if (!this.exec()) {
            this.subs.add(
              this.api.getControl(d.control_id).subscribe({ next: (c) => this.controlLabel.set(c.label), error: () => undefined }),
            );
          }
          this.exec.set(d);
          if (!d.is_terminal) this.timer = setTimeout(() => this.poll(id), POLL_MS);
          else if (!wasTerminal) this.loadResults(d);
        },
        error: (e: HttpErrorResponse) => {
          if (this.exec()) this.timer = setTimeout(() => this.poll(id), POLL_MS);
          else this.loadError.set(e.status === 404 ? 'EXECUTIONS.DETAIL.NOT_FOUND' : 'EXECUTIONS.DETAIL.LOAD_ERROR');
        },
      }),
    );
  }

  private loadResults(d: ExecutionDetailModel): void {
    this.fetchInto(this.api.listArtifacts(d.run_id), this.artifacts);
    this.fetchInto(this.sourcesApi.list(d.run_id), this.sources);
    // A fused run past its enrichment lists the categorization files by default: its enrichment files are asked for.
    if (fusedRun(d)?.phase === 'categorization') {
      this.fetchInto(this.fusedApi.artifacts(d.run_id, 'enrichment'), this.enrichmentArtifacts);
    }
    // A failed run has no judged parquet: its summaries answer 404, so do not ask.
    // A halted run has the judged rows of its enrichment: its rules are the coherence checks.
    if (d.status !== 'succeeded' && d.status !== 'halted') return;
    this.fetchInto(this.api.getRulesSummary(d.run_id), this.rules);
  }

  private fetchInto<T>(source: Observable<T>, target: WritableSignal<Load<T>>): void {
    this.subs.add(
      source
        .pipe(catchError((e: HttpErrorResponse) => of(e.status === 404 ? ([] as T) : null)))
        .subscribe((data) => target.set({ data, error: data === null })),
    );
  }

  protected retryResults(): void {
    const d = this.exec();
    if (d) this.loadResults(d);
  }

  protected reloadExecution(): void {
    this.start(this.runId());
  }

  /** Download link of a file of the run; `phase` only for the enrichment files of a fused run. */
  protected artifactHref(runId: string, name: string, phase: FusedPhase | null): string {
    return phase ? this.fusedApi.artifactUrl(runId, name, phase) : this.api.artifactUrl(runId, name);
  }

  /** Rebuilds the perimeter workbook from the judged rows, then reloads the run: its card and Excel export follow. */
  protected regeneratePerimeters(): void {
    const id = this.runId();
    this.regenerating.set(true);
    this.regenerateError.set(null);
    this.subs.add(
      this.perimetersApi.regenerate(id).subscribe({
        next: () => this.start(id),
        error: (e: HttpErrorResponse) => {
          this.regenerating.set(false);
          this.regenerateError.set(regenerationError(e) ?? '');
        },
      }),
    );
  }

  /** `#dispositions`: show KO rows and open the first unjudged one. */
  protected focusDispositions(force: boolean): void {
    if (!force && this.focusedFor === this.runId()) return;
    this.focusedFor = this.runId();
    this.rowsMode.set('judged');
    this.focusRule.set('');
    this.rowsOpen.set(true);
    this.focusKo.update((n) => n + 1);
    setTimeout(() => document.getElementById('dispositions')?.scrollIntoView({ behavior: 'smooth', block: 'start' }));
  }

  /** In-page jump: a plain #anchor would resolve against <base href> and reload the app. */
  protected jump(id: string): void {
    if (id === 'dispositions') this.rowsOpen.set(true);
    document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  /** From the rules synthesis: the KO rows of that rule. */
  protected setOriginsView(view: OriginsView): void {
    this.originsView.set(view);
    this.storage.set(ORIGINS_VIEW_KEY, view);
  }

  protected showRule(rule: string): void {
    this.focusRule.set(rule);
    this.rowsMode.set('judged');
    this.jump('dispositions');
  }

  protected openRows(rows: JudgedRow[]): void {
    if (rows.length) this.panelRows.set(rows);
  }

  protected onJudged(): void {
    this.grid()?.clearSelection();
    this.grid()?.reload();
  }

  /** « Next entry » of the analysis panel: the following row of the lines table page. */
  protected evaluateNext(): void {
    const current = this.evaluating();
    this.evaluating.set(current ? this.grid()?.nextEntry(current.uid) ?? null : null);
  }

  protected onEvaluationSaved(): void {
    this.grid()?.reload();
  }
}
