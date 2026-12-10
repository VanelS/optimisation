import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { pct } from '../audit-utils';
import { CampaignBlockers } from '../models/audit.model';

const ORDER: (keyof CampaignBlockers)[] = [
  'ai_technical_failure',
  'ai_rejected',
  'ai_pending',
  'missing',
  'rule_conflict',
  'categorized_as_other',
];

@Component({
  selector: 'app-audit-blockers',
  imports: [TranslatePipe, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card">
      <header class="card-head">
        <div>
          <h2>{{ 'AUDIT.BLOCKERS.TITLE' | translate }}</h2>
          <p class="sub">{{ 'AUDIT.BLOCKERS.SUB' | translate: { count: (total() | hNumber) } }}</p>
        </div>
      </header>
      <div class="table-wrap">
        <table class="table">
          <thead>
            <tr>
              <th scope="col">{{ 'AUDIT.BLOCKERS.REASON' | translate }}</th>
              <th scope="col">{{ 'AUDIT.BLOCKERS.JUDGED' | translate }}</th>
              <th scope="col" class="num">{{ 'AUDIT.BLOCKERS.ROWS' | translate }}</th>
              <th scope="col" class="share">{{ 'AUDIT.BLOCKERS.SHARE' | translate }}</th>
            </tr>
          </thead>
          <tbody>
            @for (b of rows(); track b.key) {
              <tr [class.zero]="!b.count">
                <td>{{ 'AUDIT.BLOCKERS.' + b.key.toUpperCase() | translate }}</td>
                <td>
                  <span class="chip" [class.chip-ko]="b.judged === 'ko'" [class.chip-warn]="b.judged === 'pending'">
                    {{ 'STATUS.' + b.judged.toUpperCase() | translate }}
                  </span>
                </td>
                <td class="num">{{ b.count | hNumber }}</td>
                <td class="share">
                  <div class="bar" [class.warn]="b.judged === 'pending'"><span [style.width.%]="b.share"></span></div>
                </td>
              </tr>
            }
          </tbody>
        </table>
      </div>
    </section>
  `,
  styleUrl: './audit-panel.scss',
  styles: `
    .share {
      width: 30%;
      min-width: 120px;
    }
    tr.zero td {
      color: var(--muted);
    }
  `,
})
export class AuditBlockersComponent {
  readonly blockers = input.required<CampaignBlockers>();
  protected readonly total = computed(() => ORDER.reduce((n, k) => n + (this.blockers()[k]?.count ?? 0), 0));
  protected readonly rows = computed(() =>
    ORDER.filter((k) => this.blockers()[k]).map((key) => {
      const b = this.blockers()[key];
      return { key, count: b.count, judged: b.judged_status, share: pct(b.count, this.total()) };
    }),
  );
}
