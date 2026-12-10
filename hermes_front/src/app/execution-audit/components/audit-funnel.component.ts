import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { IconComponent } from '../../shared/icon.component';
import { KNOWN_CHECKS } from '../audit-utils';
import { CampaignSummary } from '../models/audit.model';

const ORIGIN_ORDER = ['PREEXISTING', 'Q1', 'RULES_1', 'RULES_2', 'ML', 'AI', 'DISCARDED', 'NONE'];

@Component({
  selector: 'app-audit-funnel',
  imports: [TranslatePipe, IconComponent, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card">
      <header class="card-head">
        <div>
          <h2>{{ 'AUDIT.FUNNEL.TITLE' | translate }}</h2>
          <p class="sub">{{ 'AUDIT.FUNNEL.SUB' | translate }}</p>
        </div>
        <span class="chip" [class.chip-ok]="failedChecks() === 0" [class.chip-ko]="failedChecks() > 0">
          {{ 'AUDIT.FUNNEL.CHECKS_STATUS' | translate: { failed: failedChecks(), total: summary().checks.length } }}
        </span>
      </header>

      <div class="table-wrap">
        <table class="table">
          <thead>
            <tr>
              <th scope="col">{{ 'AUDIT.FUNNEL.STEP' | translate }}</th>
              <th scope="col" class="num">{{ 'AUDIT.FUNNEL.DURATION' | translate }}</th>
              <th scope="col" class="num">{{ 'AUDIT.FUNNEL.ROWS_IN' | translate }}</th>
              <th scope="col" class="num">{{ 'AUDIT.FUNNEL.RESOLVED' | translate }}</th>
              <th scope="col" class="num">{{ 'AUDIT.FUNNEL.UNRESOLVED' | translate }}</th>
              <th scope="col">{{ 'AUDIT.FUNNEL.REASONS' | translate }}</th>
              <th scope="col" class="cumul">{{ 'AUDIT.FUNNEL.CUMULATIVE_PAIR' | translate }}</th>
            </tr>
          </thead>
          <tbody>
            @for (s of summary().steps; track s.id) {
              <tr>
                <td>
                  <span class="step-name">{{ 'AUDIT.STEPS.' + s.id.toUpperCase() | translate }}</span>
                </td>
                <td class="num mono">{{ s.duration_s | hDuration }}</td>
                <td class="num">{{ s.rows_in | hNumber }}</td>
                <td class="num">
                  <span class="text-ok">{{ (s.id === 'rules_pass2' ? s.resolved.macro : s.resolved.pair) | hNumber }}</span>
                  <span class="muted small dims">
                    M {{ s.resolved.macro | hNumber }} · S {{ s.resolved.submacro | hNumber }}
                  </span>
                </td>
                <td class="num">{{ s.unresolved.count | hNumber }}</td>
                <td>
                  <div class="reasons">
                    @for (r of reasons(s.unresolved.reasons); track r[0]) {
                      <span class="chip">{{ r[0] | formatLabel }} · {{ r[1] | hNumber }}</span>
                    } @empty {
                      <span class="muted">—</span>
                    }
                  </div>
                </td>
                <td class="cumul">
                  <div class="cumul-cell">
                    <div class="bar"><span [style.width.%]="s.cumulative.pair.pct"></span></div>
                    <span class="mono small">{{ s.cumulative.pair.pct }} %</span>
                  </div>
                </td>
              </tr>
            }
          </tbody>
        </table>
      </div>
      <p class="muted small legend">{{ 'AUDIT.FUNNEL.LEGEND' | translate }}</p>

      <div class="grid">
        <div>
          <h3 class="subhead">{{ 'AUDIT.FUNNEL.ORIGINS' | translate }}</h3>
          <div class="table-wrap">
            <table class="table">
              <thead>
                <tr>
                  <th scope="col">{{ 'AUDIT.FUNNEL.ORIGIN' | translate }}</th>
                  <th scope="col" class="num">{{ 'AUDIT.MACRO' | translate }}</th>
                  <th scope="col" class="num">{{ 'AUDIT.SUBMACRO' | translate }}</th>
                </tr>
              </thead>
              <tbody>
                @for (o of origins(); track o) {
                  <tr>
                    <td>{{ originOrder.includes(o) ? ('AUDIT.ORIGINS.' + o | translate) : o }}</td>
                    <td class="num">{{ summary().final.origin.macro[o] ?? 0 | hNumber }}</td>
                    <td class="num">{{ summary().final.origin.submacro[o] ?? 0 | hNumber }}</td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
        </div>
        <div>
          <h3 class="subhead">{{ 'AUDIT.FUNNEL.Q1' | translate }}</h3>
          <dl class="kv">
            <dt>{{ 'AUDIT.FUNNEL.Q1_HISTORY' | translate }}</dt>
            <dd>
              <span class="chip" [class.chip-ok]="summary().q1.history_available" [class.chip-warn]="!summary().q1.history_available">
                {{ summary().q1.history_available | formatCell }}
              </span>
            </dd>
            <dt>{{ 'AUDIT.FUNNEL.Q1_MAPPING' | translate }}</dt>
            <dd>{{ summary().q1.mapping_size | hNumber }}</dd>
            <dt>{{ 'AUDIT.FUNNEL.Q1_AMBIGUOUS' | translate }}</dt>
            <dd>{{ summary().q1.ambiguous_keys_excluded | hNumber }}</dd>
          </dl>

          <h3 class="subhead">{{ 'AUDIT.FUNNEL.CHECKS' | translate }}</h3>
          <div class="checks">
            @for (c of summary().checks; track c.id) {
              <span class="check" [class.ko]="!c.ok" [title]="c.id">
                <hermes-icon [name]="c.ok ? 'check' : 'x'" [size]="12" [stroke]="2.4" />
                {{ known.has(c.id) ? ('AUDIT.CHECKS.' + c.id.toUpperCase() | translate) : c.id }}
                @if (!c.ok) {
                  <span class="mono">{{ c.actual | hNumber }} ≠ {{ c.expected | hNumber }}</span>
                }
              </span>
            }
          </div>
        </div>
      </div>
    </section>
  `,
  styleUrl: './audit-panel.scss',
  styles: `
    .step-name {
      font-weight: 600;
      color: var(--ink);
    }
    .dims {
      display: block;
    }
    .reasons {
      display: flex;
      flex-wrap: wrap;
      gap: 4px;
      max-width: 340px;
    }
    .cumul {
      min-width: 150px;
    }
    .cumul-cell {
      display: grid;
      grid-template-columns: 1fr auto;
      align-items: center;
      gap: 8px;
    }
    .legend {
      margin: 8px 0 0;
    }
    .grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: var(--space-6);
    }
    @media (max-width: 900px) {
      .grid {
        grid-template-columns: 1fr;
      }
    }
  `,
})
export class AuditFunnelComponent {
  readonly summary = input.required<CampaignSummary>();
  protected readonly known = KNOWN_CHECKS;
  protected readonly originOrder = ORIGIN_ORDER;
  protected readonly failedChecks = computed(() => this.summary().checks.filter((c) => !c.ok).length);
  /** Known origins in pipeline order, then any key the server adds later. */
  protected readonly origins = computed(() => {
    const keys = new Set([
      ...Object.keys(this.summary().final.origin.macro),
      ...Object.keys(this.summary().final.origin.submacro),
    ]);
    return [...ORIGIN_ORDER.filter((o) => keys.has(o)), ...[...keys].filter((k) => !ORIGIN_ORDER.includes(k))];
  });

  protected reasons(reasons: Record<string, number>): [string, number][] {
    return Object.entries(reasons).sort((a, b) => b[1] - a[1]);
  }
}
