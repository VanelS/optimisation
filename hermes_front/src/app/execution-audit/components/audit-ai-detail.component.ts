import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { CampaignAi } from '../models/audit.model';

@Component({
  selector: 'app-audit-ai-detail',
  imports: [TranslatePipe, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card">
      <header class="card-head">
        <div>
          <h2>{{ 'AUDIT.AI.TITLE' | translate }}</h2>
          <p class="sub">
            @if (ai().enabled) {
              {{ 'AUDIT.AI.MODEL' | translate }} <span class="mono">{{ ai().model || '—' }}</span> ·
              {{ 'AUDIT.AI.THRESHOLD' | translate }} <span class="mono">{{ ai().threshold }}</span>
            } @else {
              {{ 'AUDIT.AI.DISABLED' | translate }}
            }
          </p>
        </div>
        <span class="chip" [class.chip-violet]="ai().enabled">
          {{ (ai().enabled ? 'AUDIT.AI.ENABLED' : 'AUDIT.AI.OFF') | translate }}
        </span>
      </header>

      <div class="metrics">
        @for (m of counters(); track m.key) {
          <div class="metric">
            <div class="metric-value" [class.ok]="m.tone === 'ok'" [class.ko]="m.tone === 'ko' && m.value > 0" [class.warn]="m.tone === 'warn' && m.value > 0">
              {{ m.value | hNumber }}
            </div>
            <div class="metric-label">{{ 'AUDIT.AI.' + m.key | translate }}</div>
          </div>
        }
      </div>

      <dl class="kv details">
        <dt>{{ 'AUDIT.AI.CONFIDENCE_MEAN' | translate }}</dt>
        <dd class="mono">{{ ai().confidence_mean ?? '—' }}</dd>
        <dt>{{ 'AUDIT.AI.CONFIDENCE_MEDIAN' | translate }}</dt>
        <dd class="mono">{{ ai().confidence_median ?? '—' }}</dd>
        <dt>{{ 'AUDIT.AI.BORDERLINE' | translate: { margin: ai().borderline_margin } }}</dt>
        <dd>{{ ai().borderline_accepted | hNumber }}</dd>
        <dt>{{ 'AUDIT.AI.CONFLICTS_RESOLVED' | translate }}</dt>
        <dd>{{ ai().initial_conflicts_resolved | hNumber }}</dd>
        <dt>{{ 'AUDIT.AI.BATCHES' | translate }}</dt>
        <dd>{{ ai().batches | hNumber }}</dd>
        <dt>{{ 'AUDIT.AI.DURATION' | translate }}</dt>
        <dd class="mono">{{ ai().duration_s | hDuration }}</dd>
      </dl>

      @if (ai().submacro_completion; as sc) {
        <h3 class="subhead">{{ 'AUDIT.AI.COMPLETION' | translate }}</h3>
        @if (sc.enabled) {
          <dl class="kv">
            <dt>{{ 'AUDIT.AI.COMPLETION_ELIGIBLE' | translate }}</dt>
            <dd>{{ sc.eligible | hNumber }}</dd>
            <dt>{{ 'AUDIT.AI.COMPLETION_REQUESTED' | translate }}</dt>
            <dd>{{ sc.requested | hNumber }}</dd>
            <dt>{{ 'AUDIT.AI.COMPLETION_ACCEPTED' | translate }}</dt>
            <dd>{{ sc.accepted | hNumber }}</dd>
            <dt>{{ 'AUDIT.AI.COMPLETION_NO_CATALOGUE' | translate }}</dt>
            <dd>{{ sc.skipped_no_catalogue | hNumber }}</dd>
            <dt>{{ 'AUDIT.AI.COMPLETION_Q1' | translate }}</dt>
            <dd>{{ sc.resolved_by_q1 | hNumber }}</dd>
            <dt>{{ 'AUDIT.AI.COMPLETION_RULES' | translate }}</dt>
            <dd>{{ sc.resolved_by_rules | hNumber }}</dd>
          </dl>
        } @else {
          <p class="muted">{{ 'AUDIT.AI.COMPLETION_OFF' | translate }}</p>
        }
      }
    </section>
  `,
  styleUrl: './audit-panel.scss',
  styles: `
    .details {
      margin-top: var(--space-4);
    }
  `,
})
export class AuditAiDetailComponent {
  readonly ai = input.required<CampaignAi>();
  protected readonly counters = computed(() => {
    const a = this.ai();
    return [
      { key: 'REQUESTED', value: a.requested, tone: '' },
      { key: 'ACCEPTED', value: a.accepted, tone: 'ok' },
      { key: 'REJECTED_BELOW', value: a.rejected_below_threshold, tone: 'warn' },
      { key: 'REJECTED_INCOMPLETE', value: a.rejected_incomplete, tone: 'warn' },
      { key: 'TECHNICAL_FAILURE', value: a.technical_failure, tone: 'ko' },
      { key: 'NOT_SOLICITED', value: a.not_solicited, tone: '' },
    ];
  });
}
