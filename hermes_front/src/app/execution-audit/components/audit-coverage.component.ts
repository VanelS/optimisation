import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { CampaignFinal } from '../models/audit.model';

@Component({
  selector: 'app-audit-coverage',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card">
      <header class="card-head">
        <div>
          <h2>{{ 'AUDIT.COVERAGE.TITLE' | translate }}</h2>
          <p class="sub">{{ 'AUDIT.COVERAGE.SUB' | translate }}</p>
        </div>
      </header>
      <ul class="bars">
        @for (b of bars(); track b.key) {
          <li>
            <span class="label">{{ 'AUDIT.COVERAGE.' + b.key | translate }}</span>
            <div class="bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" [attr.aria-valuenow]="b.value">
              <span [style.width.%]="b.value"></span>
            </div>
            <span class="value mono">{{ b.value }} %</span>
          </li>
        }
      </ul>
      @if (final().coverage_value; as v) {
        <h3 class="subhead">{{ 'AUDIT.COVERAGE.VALUE_TITLE' | translate: { column: v.amount_column } }}</h3>
        <ul class="bars">
          <li>
            <span class="label">{{ 'AUDIT.COVERAGE.UNCOVERED_AMOUNT' | translate }}</span>
            <div class="bar warn"><span [style.width.%]="v.uncovered_amount_pct"></span></div>
            <span class="value mono">{{ v.uncovered_amount_pct }} %</span>
          </li>
          <li>
            <span class="label">{{ 'AUDIT.COVERAGE.OTHERS_AMOUNT' | translate }}</span>
            <div class="bar warn"><span [style.width.%]="v.others_amount_pct"></span></div>
            <span class="value mono">{{ v.others_amount_pct }} %</span>
          </li>
        </ul>
      }
    </section>
  `,
  styleUrl: './audit-panel.scss',
  styles: `
    .bars {
      list-style: none;
      margin: 0;
      padding: 0;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }
    .bars li {
      display: grid;
      grid-template-columns: 150px 1fr 64px;
      align-items: center;
      gap: 12px;
      font-size: var(--text-sm);
    }
    .bar {
      height: 10px;
    }
    .value {
      text-align: right;
      font-size: var(--text-xs);
      color: var(--ink);
    }
  `,
})
export class AuditCoverageComponent {
  readonly final = input.required<CampaignFinal>();
  protected readonly bars = computed(() => {
    const c = this.final().coverage;
    return [
      { key: 'MACRO', value: c.macro_pct },
      { key: 'SUBMACRO', value: c.submacro_pct },
      { key: 'PAIR', value: c.pair_pct },
    ];
  });
}
