import { ChangeDetectionStrategy, Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { RuleSummary } from '../../../../core/models';
import { ExecutionChat } from '../../../../shared/execution-chat/execution-chat';
import { FORMAT_PIPES } from '../../../../shared/format.pipes';
import { SpinnerComponent } from '../../../../shared/spinner.component';
import { StatusBadgeComponent } from '../../../../shared/status-badge.component';
import { SectionSettingResults } from '../../section-setting-results/section-setting-results';
import { ControlDetailStore } from '../control-detail.store';

type Outcome = 'failed' | 'warning' | 'passed';
type Filter = 'all' | Outcome;

interface ResultRow {
  name: string;
  /** Status the rule assigns to matching lines: 'ko' (KO expected) or 'pending' (under observation). */
  status: string;
  summary: RuleSummary | null;
  outcome: Outcome | null;
}

const BADGE: Record<Outcome, string> = { failed: 'ko', warning: 'pending', passed: 'ok' };

@Component({
  selector: 'hermes-control-results-tab',
  imports: [RouterLink, TranslatePipe, StatusBadgeComponent, SpinnerComponent, ExecutionChat, SectionSettingResults, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './results-tab.html',
  styleUrl: './panes.scss',
})
export class ResultsTab {
  /** `?assistant=1` / `ia-assistant`: the execution chat is shown inline instead of as a floating button. */
  readonly assistant = input(false);

  protected readonly store = inject(ControlDetailStore);
  protected readonly badge = BADGE;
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
    const base = rules.length
      ? rules.map((r) => ({ name: r.name, status: r.status }))
      : summary.map((s) => ({ name: s.rule_name, status: 'ko' }));
    return base.map((r) => {
      const s = byName.get(r.name) ?? null;
      const outcome: Outcome | null = !s ? null : s.n_ko === 0 ? 'passed' : r.status === 'ko' ? 'failed' : 'warning';
      return { ...r, summary: s, outcome };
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
