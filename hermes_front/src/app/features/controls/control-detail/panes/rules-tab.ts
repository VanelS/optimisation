import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, computed, effect, inject, signal, untracked } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { Observable, map } from 'rxjs';
import { Api, saveBlob } from '../../../../core/api';
import { CategorizationRule } from '../../../../core/categorization-expression';
import { ControlVersionResponse } from '../../../../core/models';
import { ToastService } from '../../../../core/toast.service';
import { AuthService } from '../../../../services/auth.service';
import {
  CategorizationRulesPanel,
  ColumnsValidation,
  PreviewState,
  RuleActivityResponse,
} from '../../../../shared/categorization-rules-panel/categorization-rules-panel';
import { FORMAT_PIPES } from '../../../../shared/format.pipes';
import { SpinnerComponent } from '../../../../shared/spinner.component';
import { JudgeRule, describeConditions, isRuleEnabled, ruleConditions, ruleMode } from '../control-definition';
import { ConfirmDialogComponent } from '../confirm-dialog';
import { ControlDetailStore } from '../control-detail.store';
import { localIsoDay } from '../../planning/planning-logic';
import { MappingImport } from '../rules-import/mapping-import';
import { RulesImportApi } from '../rules-import/rules-import-api';
import { RuleEditorApi, RuleToSave } from '../rule-editor/rule-editor-api';
import { RuleFormulaDialog } from '../rule-editor/rule-formula-dialog';
import { writtenDescription } from '../rule-text';
import { errorDetail } from './pane-utils';
import { SettingsPane } from './settings-pane';

type SubTab = 'analysis' | 'categorization' | 'settings';

const versionNumber = (version: string): number => Number(version.replace(/^v/, '')) || 0;

/** A change that creates a new version, awaiting confirmation. */
type PendingChange =
  | { kind: 'judge-toggle'; rule: JudgeRule; enable: boolean }
  | { kind: 'cat-toggle'; ruleId: number; enable: boolean }
  | { kind: 'cat-delete'; rule: CategorizationRule }
  | { kind: 'promote'; version: string };

@Component({
  selector: 'hermes-control-rules-tab',
  imports: [
    RouterLink,
    TranslatePipe,
    SpinnerComponent,
    ConfirmDialogComponent,
    CategorizationRulesPanel,
    RuleFormulaDialog,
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
  private readonly ruleEditor = inject(RuleEditorApi);
  private readonly auth = inject(AuthService);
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
  protected readonly catRules = signal<CategorizationRule[] | null>(null);
  protected readonly catError = signal(false);
  protected readonly activity = signal<RuleActivityResponse | null>(null);
  protected readonly previewState = signal<PreviewState>('idle');
  protected readonly previewError = signal<string | null>(null);
  protected readonly columnsCheck = signal<ColumnsValidation | null>(null);
  protected readonly checkingColumns = signal(false);
  protected readonly saving = signal(false);
  protected readonly saveError = signal<string | null>(null);
  protected readonly exporting = signal(false);
  /** The rule being written in the formula editor (`rule: null` = a new one). */
  protected readonly editing = signal<{ rule: CategorizationRule | null } | null>(null);
  /**
   * Version whose rules are shown and changed when it is not the champion. A change creates a version that is
   * not promoted: the next change starts from it, otherwise it would start again from the champion and lose it.
   */
  protected readonly working = signal<string | null>(null);
  protected readonly shownVersion = computed(() => this.working() ?? this.store.champion());
  /**
   * A version more recent than the champion that was never promoted: rules saved earlier, by anyone. The page
   * does not remember the version being worked on once it is closed, so this is how the work is found again.
   */
  protected readonly pendingVersion = computed(() => {
    const champion = this.store.champion();
    if (!champion || this.working()) return null;
    const latest = [...this.store.versions()].sort((a, b) => versionNumber(b) - versionNumber(a))[0];
    return latest && versionNumber(latest) > versionNumber(champion) ? latest : null;
  });
  /** Promoting categorization rules is for managers and administrators (the back end refuses anyone else). */
  protected readonly canPromote = computed(() => this.auth.hasRole(['manager', 'admin']));

  constructor() {
    effect(() => {
      this.store.lastRun();
      untracked(() => this.store.ensureRulesSummary());
    });
    // Categorization rules follow the champion, unless a version is being worked on.
    effect(() => {
      const champion = this.store.champion();
      if (champion && this.store.isCategorization()) {
        untracked(() => {
          if (this.working() === champion) this.working.set(null);
          this.loadCategorizationRules();
        });
      }
    });
  }

  protected loadCategorizationRules(): void {
    this.catError.set(false);
    this.ruleEditor.rules(this.store.controlId(), this.working()).subscribe({
      next: (rules) => {
        this.catRules.set(rules);
        if (this.previewState() === 'success') this.previewState.set('stale');
      },
      error: () => this.catError.set(true),
    });
  }

  protected preview(rules: CategorizationRule[] | null): void {
    this.previewState.set('loading');
    this.previewError.set(null);
    // Without a list the back end replays the champion: the version being worked on is sent as a draft.
    const shown = rules ?? (this.working() ? this.catRules() : null);
    const body = shown ? { rules: shown as unknown as Record<string, unknown>[] } : {};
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
    this.ruleEditor.checkColumns<ColumnsValidation>(this.store.controlId(), this.working()).subscribe({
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
    const version = this.shownVersion() ?? 'champion';
    this.exporting.set(true);
    this.rulesApi.export(this.store.controlId(), ruleIds, this.working()).subscribe({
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

  protected openEditor(rule: CategorizationRule | null): void {
    this.saveError.set(null);
    this.editing.set({ rule });
  }

  /** The formulas are compiled again by the back end, which saves them in a new version (not promoted unless asked). */
  protected saveRule(rule: RuleToSave): void {
    this.saving.set(true);
    this.saveError.set(null);
    this.ruleEditor.save(this.store.controlId(), rule, this.working()).subscribe({
      next: (res) => {
        this.saving.set(false);
        this.editing.set(null);
        this.afterRulesVersion(res);
      },
      error: (e: HttpErrorResponse) => {
        this.saveError.set(errorDetail(e) ?? 'COMMON.SAVE_ERROR');
        this.saving.set(false);
      },
    });
  }

  protected confirm(change: PendingChange, makeChampion: boolean): void {
    const id = this.store.controlId();
    const categorization = change.kind !== 'judge-toggle';
    // The confirmation's option is ticked by default, also when it is not shown.
    const promote = makeChampion && (!categorization || this.canPromote());
    let request: Observable<ControlVersionResponse>;
    if (change.kind === 'promote') {
      request = this.api.setChampion(id, change.version);
    } else if (change.kind === 'judge-toggle') {
      const names = this.store
        .rules()
        .filter((r) => (r.name === change.rule.name ? change.enable : isRuleEnabled(r)))
        .map((r) => r.name);
      request = this.api.toggleRules(id, this.store.champion()!, names, promote);
    } else if (change.kind === 'cat-toggle') {
      const ids = (this.catRules() ?? [])
        .filter((r) => (r.rule_id === change.ruleId ? change.enable : r.enabled !== false))
        .map((r) => r.rule_id);
      request = this.ruleEditor.toggle(id, ids, promote, this.working());
    } else {
      request = this.ruleEditor.remove(id, change.rule.rule_id, promote, this.working());
    }
    this.busy.set(true);
    request.subscribe({
      next: (res) => {
        this.busy.set(false);
        this.pending.set(null);
        if (change.kind === 'promote') this.afterPromotion(res);
        else if (categorization) this.afterRulesVersion(res);
        else this.afterNewVersion(res);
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

  /** A version of the categorization rules was created: unless it is the champion, it becomes the one worked on. */
  protected afterRulesVersion(res: ControlVersionResponse): void {
    this.toast.success(res.is_champion ? 'CONTROLS.RULES.VERSION_CHAMPION' : 'CONTROLS.RULES.VERSION_CREATED', {
      version: res.version,
    });
    this.working.set(res.is_champion ? null : res.version);
    // The champion did not change: its effect will not reload the rules.
    if (!res.is_champion) this.loadCategorizationRules();
    this.store.refreshControl();
  }

  private afterPromotion(res: ControlVersionResponse): void {
    this.toast.success('CONTROLS.VERSIONS.PROMOTED', { version: res.version });
    this.working.set(null);
    this.store.refreshControl();
  }

  /** Back to the champion's rules; the version worked on stays in the Versions tab. */
  protected leaveWorking(): void {
    this.working.set(null);
    this.loadCategorizationRules();
  }

  protected resume(version: string): void {
    this.working.set(version);
    this.loadCategorizationRules();
  }

  protected afterNewVersion(res: ControlVersionResponse): void {
    this.toast.success(res.is_champion ? 'CONTROLS.RULES.VERSION_CHAMPION' : 'CONTROLS.RULES.VERSION_CREATED', {
      version: res.version,
    });
    // A champion change reloads the definition, which reloads the categorization rules.
    this.store.refreshControl();
  }
}
