import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { IconComponent } from '../../shared/icon.component';
import { KNOWN_CHECKS, RuleSortKey, sortRules } from '../audit-utils';
import { RuleActivity } from '../models/audit.model';

const COLUMNS: { key: RuleSortKey; label: string; num: boolean }[] = [
  { key: 'rule_id', label: 'RULE', num: true },
  { key: 'pass', label: 'PASS', num: true },
  { key: 'macro_category', label: 'MACRO', num: false },
  { key: 'submacro_category', label: 'SUBMACRO', num: false },
  { key: 'hits', label: 'HITS', num: true },
  { key: 'exclusive_hits', label: 'EXCLUSIVE', num: true },
  { key: 'multi_hits', label: 'MULTI', num: true },
  { key: 'overlap_partners', label: 'OVERLAPS', num: true },
  { key: 'conflict_partners', label: 'CONFLICTS', num: true },
];

@Component({
  selector: 'app-audit-rule-activity',
  imports: [TranslatePipe, IconComponent, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card">
      <header class="card-head">
        <div>
          <h2>{{ 'AUDIT.ACTIVITY.TITLE' | translate }}</h2>
          <p class="sub">
            {{ 'AUDIT.ACTIVITY.SUB' | translate: { hit: (activity().rows_with_hit | hNumber), evaluated: (activity().rows_evaluated | hNumber) } }}
          </p>
        </div>
      </header>

      <div class="metrics">
        @for (m of summary(); track m.key) {
          <div class="metric">
            <div class="metric-value" [class.ko]="m.ko && m.value > 0">{{ m.value | hNumber }}</div>
            <div class="metric-label">{{ 'AUDIT.ACTIVITY.' + m.key | translate }}</div>
          </div>
        }
      </div>

      <h3 class="subhead">{{ 'AUDIT.ACTIVITY.RULES' | translate }}</h3>
      <div class="table-wrap scroll">
        <table class="table">
          <thead>
            <tr>
              @for (c of columns; track c.key) {
                <th scope="col"
                  class="sortable"
                  [class.num]="c.num"
                  [attr.aria-sort]="sortKey() === c.key ? (sortDir() === 'asc' ? 'ascending' : 'descending') : 'none'"
                >
                  <button type="button" class="sort-btn" (click)="sortBy(c.key)">
                    {{ 'AUDIT.ACTIVITY.COL_' + c.label | translate }}
                    @if (sortKey() === c.key) {
                      <hermes-icon [name]="sortDir() === 'asc' ? 'arrow-up' : 'arrow-down'" [size]="11" />
                    }
                  </button>
                </th>
              }
            </tr>
          </thead>
          <tbody>
            @for (r of rules(); track r.rule_id) {
              <tr [class.idle]="!r.hits">
                <td class="num mono">{{ r.rule_id }}</td>
                <td class="num">{{ r.pass }}</td>
                <td>{{ r.macro_category }}</td>
                <td>{{ r.submacro_category }}</td>
                <td class="num">{{ r.hits | hNumber }}</td>
                <td class="num">{{ r.exclusive_hits | hNumber }}</td>
                <td class="num">{{ r.multi_hits | hNumber }}</td>
                <td class="num">{{ r.overlap_partners | hNumber }}</td>
                <td class="num" [class.text-ko]="r.conflict_partners > 0">{{ r.conflict_partners | hNumber }}</td>
              </tr>
            }
          </tbody>
        </table>
      </div>

      <h3 class="subhead">{{ 'AUDIT.ACTIVITY.OVERLAPS' | translate }}</h3>
      @if (activity().overlaps_truncated) {
        <p class="panel-warn">{{ 'AUDIT.ACTIVITY.TRUNCATED' | translate }}</p>
      }
      @if (activity().overlaps.length) {
        <div class="table-wrap scroll">
          <table class="table">
            <thead>
              <tr>
                <th scope="col">{{ 'AUDIT.ACTIVITY.PAIR' | translate }}</th>
                <th scope="col" class="num">{{ 'AUDIT.ACTIVITY.ROWS' | translate }}</th>
                <th scope="col" class="num">{{ 'AUDIT.ACTIVITY.COMPATIBLE' | translate }}</th>
                <th scope="col" class="num">{{ 'AUDIT.ACTIVITY.CONFLICT' | translate }}</th>
                <th scope="col">{{ 'AUDIT.ACTIVITY.DIMENSIONS' | translate }}</th>
              </tr>
            </thead>
            <tbody>
              @for (o of activity().overlaps; track o.rule_a + '-' + o.rule_b) {
                <tr>
                  <td class="mono">#{{ o.rule_a }} × #{{ o.rule_b }}</td>
                  <td class="num">{{ o.rows | hNumber }}</td>
                  <td class="num">{{ o.compatible_rows | hNumber }}</td>
                  <td class="num" [class.text-ko]="o.conflict_rows > 0">{{ o.conflict_rows | hNumber }}</td>
                  <td>
                    @for (d of o.conflict_dimensions; track d) {
                      <span class="chip chip-ko">{{ 'AUDIT.' + d.toUpperCase() | translate }}</span>
                    } @empty {
                      <span class="muted">—</span>
                    }
                  </td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      } @else {
        <p class="muted">{{ 'AUDIT.ACTIVITY.NO_OVERLAP' | translate }}</p>
      }

      @if (activity().checks.length) {
        <h3 class="subhead">{{ 'AUDIT.FUNNEL.CHECKS' | translate }}</h3>
        <div class="checks">
          @for (c of activity().checks; track c.id) {
            <span class="check" [class.ko]="!c.ok" [title]="c.id">
              <hermes-icon [name]="c.ok ? 'check' : 'x'" [size]="12" [stroke]="2.4" />
              {{ known.has(c.id) ? ('AUDIT.CHECKS.' + c.id.toUpperCase() | translate) : c.id }}
              @if (!c.ok) {
                <span class="mono">{{ c.actual | hNumber }} ≠ {{ c.expected | hNumber }}</span>
              }
            </span>
          }
        </div>
      }
    </section>
  `,
  styleUrl: './audit-panel.scss',
  styles: `
    .scroll {
      max-height: 420px;
      overflow: auto;
    }
    .scroll thead th {
      position: sticky;
      top: 0;
      z-index: 1;
    }
    .sort-btn {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      border: none;
      background: none;
      padding: 0;
      font: inherit;
      color: inherit;
      letter-spacing: inherit;
      text-transform: inherit;
      cursor: pointer;
    }
    th.num .sort-btn {
      flex-direction: row-reverse;
    }
    tr.idle td {
      color: var(--muted);
    }
  `,
})
export class AuditRuleActivityComponent {
  readonly activity = input.required<RuleActivity>();
  protected readonly columns = COLUMNS;
  protected readonly known = KNOWN_CHECKS;
  protected readonly sortKey = signal<RuleSortKey>('hits');
  protected readonly sortDir = signal<'asc' | 'desc'>('desc');
  protected readonly rules = computed(() => sortRules(this.activity().rules, this.sortKey(), this.sortDir()));
  protected readonly summary = computed(() => {
    const s = this.activity().summary;
    return [
      { key: 'ACTIVE_RULES', value: s.active_rules, ko: false },
      { key: 'WITHOUT_HIT', value: s.rules_without_hit, ko: true },
      { key: 'WITH_OVERLAP', value: s.rules_with_overlap, ko: false },
      { key: 'IN_CONFLICT', value: s.rules_in_conflict, ko: true },
      { key: 'OVERLAPPING_PAIRS', value: s.overlapping_pairs, ko: false },
      { key: 'CONFLICTING_PAIRS', value: s.conflicting_pairs, ko: true },
    ];
  });

  protected sortBy(key: RuleSortKey): void {
    if (this.sortKey() === key) this.sortDir.update((d) => (d === 'asc' ? 'desc' : 'asc'));
    else {
      this.sortKey.set(key);
      this.sortDir.set(key === 'macro_category' || key === 'submacro_category' || key === 'rule_id' ? 'asc' : 'desc');
    }
  }
}
