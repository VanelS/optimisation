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
import { writtenDescription } from '../rule-text';
import { errorDetail } from './pane-utils';
import { SettingsPane } from './settings-pane';

type SubTab = 'analysis' | 'categorization' | 'settings';

/** A change that creates a new version, awaiting confirmation. */
type PendingChange =
  | { kind: 'judge-toggle'; rule: JudgeRule; enable: boolean }
  | { kind: 'cat-toggle'; ruleId: number; enable: boolean }
  | { kind: 'cat-delete'; rule: CategorizationRule };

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
    this.api.getCategorizationRules<CategorizationRule>(this.store.controlId()).subscribe({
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
    const body = rules ? { rules: rules as unknown as Record<string, unknown>[] } : {};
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

  protected saveRule(event: { rule: CategorizationRule; isNew: boolean }): void {
    this.saving.set(true);
    this.saveError.set(null);
    const rule = event.rule as unknown as Record<string, unknown>;
    this.api.upsertCategorizationRule(this.store.controlId(), rule, true).subscribe({
      next: (res) => {
        this.saving.set(false);
        this.afterNewVersion(res);
      },
      error: (e: HttpErrorResponse) => {
        this.saveError.set(errorDetail(e) ?? 'COMMON.SAVE_ERROR');
        this.saving.set(false);
      },
    });
  }

  protected confirm(change: PendingChange, makeChampion: boolean): void {
    const id = this.store.controlId();
    let request: Observable<ControlVersionResponse>;
    if (change.kind === 'judge-toggle') {
      const names = this.store
        .rules()
        .filter((r) => (r.name === change.rule.name ? change.enable : isRuleEnabled(r)))
        .map((r) => r.name);
      request = this.api.toggleRules(id, this.store.champion()!, names, makeChampion);
    } else if (change.kind === 'cat-toggle') {
      const ids = (this.catRules() ?? [])
        .filter((r) => (r.rule_id === change.ruleId ? change.enable : r.enabled !== false))
        .map((r) => r.rule_id);
      request = this.api.toggleCategorizationRules(id, ids, makeChampion);
    } else {
      request = this.api.deleteCategorizationRule(id, change.rule.rule_id, makeChampion);
    }
    this.busy.set(true);
    request.subscribe({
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
    this.toast.success(res.is_champion ? 'CONTROLS.RULES.VERSION_CHAMPION' : 'CONTROLS.RULES.VERSION_CREATED', {
      version: res.version,
    });
    // A champion change reloads the definition, which reloads the categorization rules.
    this.store.refreshControl();
  }
}
