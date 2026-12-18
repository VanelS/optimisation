import { ChangeDetectionStrategy, Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { map } from 'rxjs';
import { RuleSummary } from '../../../../core/models';
import { ExecutionChat } from '../../../../shared/execution-chat/execution-chat';
import { FORMAT_PIPES } from '../../../../shared/format.pipes';
import { IconComponent, IconName } from '../../../../shared/icon.component';
import { SpinnerComponent } from '../../../../shared/spinner.component';
import { StatusBadgeComponent } from '../../../../shared/status-badge.component';
import { SectionSettingResults } from '../../section-setting-results/section-setting-results';
import { JudgeRule } from '../control-definition';
import { ControlDetailStore } from '../control-detail.store';
import { ruleCondition, ruleText } from '../rule-text';

type Outcome = 'failed' | 'warning' | 'passed';
type Filter = 'all' | Outcome;

interface ResultRow {
  name: string;
  /** Status the rule assigns to matching lines: 'ko' (KO expected) or 'pending' (under observation). */
  status: string;
  /** What the rule does, in words: written in the control document, else built from its conditions. */
  description: string | null;
  /** What triggers it, in words, from its conditions (the server's expected_value as a fallback). */
  condition: string | null;
  summary: RuleSummary | null;
  outcome: Outcome | null;
}

/** Result of the last run, in business words: chip class and label. */
const RESULT: Record<Outcome, { chip: string; label: string; icon: IconName }> = {
  failed: { chip: 'chip-ko', label: 'CONTROLS.RESULTS.RESULT_FAILED', icon: 'x-circle' },
  warning: { chip: 'chip-warn', label: 'CONTROLS.RESULTS.RESULT_WARNING', icon: 'alert-triangle' },
  passed: { chip: 'chip-ok', label: 'CONTROLS.RESULTS.RESULT_PASSED', icon: 'check-circle' },
};

@Component({
  selector: 'hermes-control-results-tab',
  imports: [RouterLink, TranslatePipe, IconComponent, StatusBadgeComponent, SpinnerComponent, ExecutionChat, SectionSettingResults, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './results-tab.html',
  styleUrl: './panes.scss',
})
export class ResultsTab {
  /** `?assistant=1` / `ia-assistant`: the execution chat is shown inline instead of as a floating button. */
  readonly assistant = input(false);

  protected readonly store = inject(ControlDetailStore);
  private readonly translate = inject(TranslateService);
  private readonly lang = toSignal(this.translate.onLangChange.pipe(map((e) => e.lang)), {
    initialValue: this.translate.getCurrentLang() ?? 'fr',
  });
  protected readonly result = RESULT;
  protected readonly filter = signal<Filter>('all');
  protected readonly filters: { key: Filter; label: string; dot: string | null }[] = [
    { key: 'all', label: 'COMMON.ALL', dot: null },
    { key: 'failed', label: 'CONTROLS.RESULTS.FAILED', dot: 'ko' },
    { key: 'warning', label: 'CONTROLS.RESULTS.WARNING', dot: 'warn' },
    { key: 'passed', label: 'CONTROLS.RESULTS.PASSED', dot: 'ok' },
  ];

  protected readonly rows = computed<ResultRow[]>(() => {
    const summary = this.store.rulesSummary() ?? [];
    const byName = new Map(summary.map((s) => [s.rule_name, s]));
    const rules = this.store.rules();
    const lang = this.lang();
    const t = (key: string, params?: Record<string, unknown>) => this.translate.instant(key, params) as string;
    const base: { name: string; status: string; rule: JudgeRule | null }[] = rules.length
      ? rules.map((r) => ({ name: r.name, status: r.status, rule: r }))
      : summary.map((s) => ({ name: s.rule_name, status: 'ko', rule: null }));
    return base.map(({ rule, ...r }) => {
      const s = byName.get(r.name) ?? null;
      const outcome: Outcome | null = !s ? null : s.n_ko === 0 ? 'passed' : r.status === 'ko' ? 'failed' : 'warning';
      return {
        ...r,
        description: ruleText(rule, s?.description, lang, t),
        condition: ruleCondition(rule, t) ?? s?.expected_value ?? null,
        summary: s,
        outcome,
      };
    });
  });
  protected readonly counts = computed(() => {
    const rows = this.rows();
    return {
      all: rows.length,
      failed: rows.filter((r) => r.outcome === 'failed').length,
      warning: rows.filter((r) => r.outcome === 'warning').length,
      passed: rows.filter((r) => r.outcome === 'passed').length,
    };
  });
  protected readonly visible = computed(() => {
    const f = this.filter();
    return f === 'all' ? this.rows() : this.rows().filter((r) => r.outcome === f);
  });
  protected readonly kure = computed(() => this.store.control()?.kure_status ?? null);

  constructor() {
    effect(() => {
      this.store.lastRun();
      untracked(() => this.store.ensureRulesSummary());
    });
  }
}
