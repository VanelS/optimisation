import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, computed, effect, inject, signal, untracked } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { map } from 'rxjs';
import { Api, saveBlob } from '../../../../core/api';
import { CategorizationRule } from '../../../../core/categorization-expression';
import { ControlVersionResponse } from '../../../../core/models';
import {
  StoredDraft,
  changeCount,
  draftSummary,
  readStoredDraft,
  rebased,
  ruleChanges,
  storeDraft,
  withRemovedBack,
  withRule,
  withStatus,
  withoutRules,
} from '../../../../core/rules-draft';
import { ToastService } from '../../../../core/toast.service';
import {
  CategorizationRulesPanel,
  ColumnsValidation,
  PreviewRequest,
  PreviewState,
  RuleActivityResponse,
  RunOption,
} from '../../../../shared/categorization-rules-panel/categorization-rules-panel';
import { FORMAT_PIPES } from '../../../../shared/format.pipes';
import { SpinnerComponent } from '../../../../shared/spinner.component';
import { JudgeRule, describeConditions, isRuleEnabled, ruleConditions, ruleMode } from '../control-definition';
import { ConfirmDialogComponent } from '../confirm-dialog';
import { ControlDetailStore } from '../control-detail.store';
import { localIsoDay } from '../../planning/planning-logic';
import { MappingImport } from '../rules-import/mapping-import';
import { RulesImportApi } from '../rules-import/rules-import-api';
import { writtenDescription } from '../rule-text';
import { errorDetail } from './pane-utils';
import { SettingsPane } from './settings-pane';

type SubTab = 'analysis' | 'categorization' | 'settings';

/** A change that creates a new version, awaiting confirmation. */
type PendingChange = { kind: 'judge-toggle'; rule: JudgeRule; enable: boolean };

/** What the draft bar asks to confirm: saving the draft, dropping it, or saving it although the champion moved. */
type DraftQuestion = 'save' | 'discard' | { champion: string };

const RUNS_OFFERED = 20;

@Component({
  selector: 'hermes-control-rules-tab',
  imports: [
    RouterLink,
    TranslatePipe,
    SpinnerComponent,
    ConfirmDialogComponent,
    CategorizationRulesPanel,
    MappingImport,
    SettingsPane,
    ...FORMAT_PIPES,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './rules-tab.html',
  styleUrl: './panes.scss',
})
export class RulesTab {
  protected readonly store = inject(ControlDetailStore);
  private readonly api = inject(Api);
  private readonly rulesApi = inject(RulesImportApi);
  private readonly toast = inject(ToastService);
  private readonly translate = inject(TranslateService);
  private readonly lang = toSignal(this.translate.onLangChange.pipe(map((e) => e.lang)), {
    initialValue: this.translate.getCurrentLang() ?? 'fr',
  });

  protected readonly mode = ruleMode;
  protected readonly conditionCount = (r: JudgeRule) => ruleConditions(r).length;
  protected readonly enabled = isRuleEnabled;
  protected readonly describe = (r: JudgeRule) => writtenDescription(r.description, this.lang()) ?? describeConditions(r);

  protected readonly subTab = signal<SubTab>(this.store.isCategorization() ? 'categorization' : 'analysis');
  protected readonly pending = signal<PendingChange | null>(null);
  protected readonly busy = signal(false);

  protected readonly koByRule = computed(() => new Map((this.store.rulesSummary() ?? []).map((s) => [s.rule_name, s.n_ko])));
  protected readonly totalKo = computed(() => (this.store.rulesSummary() ?? []).reduce((sum, s) => sum + s.n_ko, 0));

  // ---- Categorization rules (parent side of CategorizationRulesPanel) ----
  /** Rules of the champion, as the server sent them. */
  protected readonly catRules = signal<CategorizationRule[] | null>(null);
  /** Changes not saved yet: one version when they are. null: the page shows the champion's rules. */
  protected readonly draft = signal<StoredDraft | null>(null);
  protected readonly shownRules = computed(() => this.draft()?.rules ?? this.catRules() ?? []);
  protected readonly summary = computed(() => draftSummary(this.catRules() ?? [], this.shownRules()));
  protected readonly changes = computed(() => ruleChanges(this.summary()));
  protected readonly draftCount = computed(() => (this.draft() ? changeCount(this.summary()) : 0));
  /** The champion moved since the draft began: saving asks first. */
  protected readonly outdated = computed(() => {
    const draft = this.draft();
    return draft !== null && draft.base !== this.store.champion();
  });
  protected readonly draftQuestion = signal<DraftQuestion | null>(null);
  protected readonly savingDraft = signal(false);
  protected readonly suggestions = signal<ColumnsValidation | null>(null);
  protected readonly runs = signal<RunOption[]>([]);
  protected readonly catError = signal(false);
  protected readonly activity = signal<RuleActivityResponse | null>(null);
  protected readonly previewState = signal<PreviewState>('idle');
  protected readonly previewError = signal<string | null>(null);
  protected readonly columnsCheck = signal<ColumnsValidation | null>(null);
  protected readonly checkingColumns = signal(false);
  protected readonly exporting = signal(false);

  constructor() {
    effect(() => {
      this.store.lastRun();
      untracked(() => this.store.ensureRulesSummary());
    });
    // Categorization rules follow the champion.
    effect(() => {
      const champion = this.store.champion();
      if (champion && this.store.isCategorization()) untracked(() => this.loadCategorizationRules());
    });
  }

  protected loadCategorizationRules(): void {
    this.catError.set(false);
    const id = this.store.controlId();
    this.api.getCategorizationRules<CategorizationRule>(id).subscribe({
      next: (rules) => {
        this.catRules.set(rules);
        // A draft of this page stays; else the one kept on this computer comes back, on the rules just read.
        const stored = this.draft() ?? readStoredDraft(id);
        this.setDraft(stored ? { base: stored.base, rules: rebased(rules, stored.rules) } : null);
        if (this.previewState() === 'success') this.previewState.set('stale');
      },
      error: () => this.catError.set(true),
    });
    if (!this.runs().length) this.loadRuns(id);
  }

  /** Runs the hits can be counted on: the last successful ones of this control. */
  private loadRuns(id: string): void {
    this.api.listExecutions({ control_id: id, status: 'succeeded', limit: RUNS_OFFERED }).subscribe({
      next: (runs) =>
        this.runs.set(
          runs.map((run) => ({
            run_id: run.run_id,
            label: [run.control_date, run.control_version, run.run_id].filter(Boolean).join(' · '),
          })),
        ),
      error: () => this.runs.set([]),
    });
  }

  /** Columns and sample values the builder offers; without them the fields stay free text. */
  protected loadSuggestions(): void {
    this.api.validateCategorizationRules<ColumnsValidation>(this.store.controlId()).subscribe({
      next: (res) => this.suggestions.set(res),
      error: () => this.suggestions.set(null),
    });
  }

  // ---- draft ----

  /** Keeps the draft, here and on this computer; a draft that changes nothing is no draft. */
  private setDraft(draft: StoredDraft | null): void {
    const kept = draft && changeCount(draftSummary(this.catRules() ?? [], draft.rules)) > 0 ? draft : null;
    this.draft.set(kept);
    storeDraft(this.store.controlId(), kept);
  }

  private change(rules: CategorizationRule[]): void {
    this.setDraft({ base: this.draft()?.base ?? this.store.champion() ?? '', rules });
    if (this.previewState() === 'success') this.previewState.set('stale');
  }

  protected keepRule(event: { rule: CategorizationRule; isNew: boolean }): void {
    this.change(withRule(this.shownRules(), event.rule));
  }

  protected setStatus(event: { ruleIds: number[]; enabled: boolean }): void {
    this.change(withStatus(this.shownRules(), event.ruleIds, event.enabled));
  }

  protected removeRules(ruleIds: number[]): void {
    this.change(withoutRules(this.shownRules(), ruleIds));
  }

  protected restoreRemoved(): void {
    this.change(withRemovedBack(this.catRules() ?? [], this.shownRules()));
  }

  protected answerDraft(question: DraftQuestion): void {
    if (question === 'discard') {
      this.setDraft(null);
      this.draftQuestion.set(null);
      return;
    }
    // Saved although the champion moved: no base version, the draft applies to the champion of the moment.
    this.saveDraft(question === 'save' ? (this.draft()?.base ?? null) : null);
  }

  private saveDraft(baseVersion: string | null): void {
    const draft = this.draft();
    if (!draft) return;
    this.savingDraft.set(true);
    this.rulesApi.saveRules(this.store.controlId(), draft.rules, baseVersion, this.store.canPromote()).subscribe({
      next: (res) => {
        this.savingDraft.set(false);
        this.draftQuestion.set(null);
        this.setDraft(null);
        this.afterNewVersion(res);
      },
      error: (e: HttpErrorResponse) => {
        this.savingDraft.set(false);
        const champion = (e.error as { detail?: { champion?: unknown } } | null)?.detail?.champion;
        if (e.status === 409 && typeof champion === 'string') {
          this.draftQuestion.set({ champion });
          return;
        }
        this.draftQuestion.set(null);
        this.toast.error(errorDetail(e) ?? 'COMMON.SAVE_ERROR');
      },
    });
  }

  /** Hits of the rules shown (the draft included) or of `request.rules`, on the run chosen. */
  protected preview(request: PreviewRequest): void {
    this.previewState.set('loading');
    this.previewError.set(null);
    const rules = request.rules ?? (this.draft() ? this.shownRules() : null);
    const body = {
      ...(request.runId ? { run_id: request.runId } : {}),
      ...(rules ? { rules: rules as unknown as Record<string, unknown>[] } : {}),
    };
    this.api.getCategorizationRuleActivity<RuleActivityResponse>(this.store.controlId(), body).subscribe({
      next: (res) => {
        this.activity.set(res);
        this.previewState.set('success');
      },
      error: (e: HttpErrorResponse) => {
        this.previewState.set(e.status === 404 ? 'unavailable' : 'error');
        this.previewError.set(errorDetail(e));
      },
    });
  }

  protected checkColumns(): void {
    this.checkingColumns.set(true);
    this.api.validateCategorizationRules<ColumnsValidation>(this.store.controlId()).subscribe({
      next: (res) => {
        this.checkingColumns.set(false);
        this.columnsCheck.set(res);
      },
      error: (e: HttpErrorResponse) => {
        this.checkingColumns.set(false);
        this.toast.error(errorDetail(e) ?? 'CONTROLS.CATEGORIZATION_RULES.CHECK_ERROR');
      },
    });
  }

  /** The rules shown by the panel (its filtered result) as a workbook the import reads back. */
  protected exportRules(ruleIds: number[]): void {
    const version = this.store.champion() ?? 'champion';
    this.exporting.set(true);
    this.rulesApi.export(this.store.controlId(), ruleIds).subscribe({
      next: (blob) => {
        this.exporting.set(false);
        saveBlob(blob, `regles_categorisation_${version}_${localIsoDay(new Date())}.xlsx`);
        this.toast.success('CONTROLS.CATEGORIZATION_RULES.EXPORT_DONE', { count: ruleIds.length });
      },
      error: (e: HttpErrorResponse) => {
        this.exporting.set(false);
        this.toast.error(errorDetail(e) ?? 'CONTROLS.CATEGORIZATION_RULES.EXPORT_ERROR');
      },
    });
  }

  protected confirm(change: PendingChange, makeChampion: boolean): void {
    const names = this.store
      .rules()
      .filter((r) => (r.name === change.rule.name ? change.enable : isRuleEnabled(r)))
      .map((r) => r.name);
    const promote = makeChampion && this.store.canPromote();
    this.busy.set(true);
    this.api.toggleRules(this.store.controlId(), this.store.champion()!, names, promote).subscribe({
      next: (res) => {
        this.busy.set(false);
        this.pending.set(null);
        this.afterNewVersion(res);
      },
      error: (e: HttpErrorResponse) => {
        this.busy.set(false);
        this.pending.set(null);
        this.toast.error(errorDetail(e) ?? 'COMMON.SAVE_ERROR');
      },
    });
  }

  /** The previous champion is back after an import: reload the control and its rules. */
  protected afterRestore(res: ControlVersionResponse): void {
    this.toast.success('CONTROLS.RULES.VERSION_CHAMPION', { version: res.version });
    this.store.refreshControl();
  }

  protected afterNewVersion(res: ControlVersionResponse): void {
    // A version saved by a role that may not promote waits: say so, the rules shown stay the champion's.
    const created = this.store.canPromote() ? 'CONTROLS.RULES.VERSION_CREATED' : 'CONTROLS.RULES.VERSION_WAITING';
    this.toast.success(res.is_champion ? 'CONTROLS.RULES.VERSION_CHAMPION' : created, {
      version: res.version,
    });
    // A champion change reloads the definition, which reloads the categorization rules.
    this.store.refreshControl();
  }
}
