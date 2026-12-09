import { ChangeDetectionStrategy, Component, computed, input, linkedSignal } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { IconComponent } from '../../shared/icon.component';
import { conditionValue, ruleMode } from '../audit-utils';
import { AuditRule } from '../models/audit.model';

@Component({
  selector: 'app-audit-rules-panel',
  imports: [TranslatePipe, IconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card">
      <header class="card-head">
        <div>
          <h2>{{ 'AUDIT.RULES.TITLE' | translate: { count: rules().length } }}</h2>
          <p class="sub">{{ 'AUDIT.RULES.SUB' | translate }}</p>
        </div>
      </header>
      <ul class="rules">
        @for (r of view(); track r.rule.name; let i = $index) {
          <li [class.open]="open().has(i)">
            <button
              type="button"
              class="rule-head"
              [attr.aria-expanded]="open().has(i)"
              [attr.aria-controls]="'audit-rule-' + i"
              (click)="toggle(i)"
            >
              <hermes-icon [name]="open().has(i) ? 'chevron-down' : 'chevron-right'" [size]="14" />
              <span class="name">{{ r.rule.name }}</span>
              <span
                class="chip"
                [class.chip-ko]="r.status === 'ko'"
                [class.chip-warn]="r.status === 'pending'"
                [class.chip-ok]="r.status === 'ok'"
                >{{ r.rule.status }}</span
              >
              @if (r.rule.enabled === false) {
                <span class="chip">{{ 'AUDIT.RULES.DISABLED' | translate }}</span>
              }
              <span class="spacer"></span>
              <span class="muted small">{{ 'AUDIT.RULES.CONDITIONS' | translate: { count: r.conditions.length } }}</span>
            </button>
            @if (open().has(i)) {
              <div class="rule-body" [id]="'audit-rule-' + i">
                <p class="mode">{{ 'AUDIT.RULES.MODE_' + r.mode.toUpperCase() | translate }}</p>
                <ul class="conds">
                  @for (c of r.conditions; track $index) {
                    <li>
                      <span class="mono col">{{ c.column }}</span>
                      <span class="op">{{ 'AUDIT.OPERATORS.' + c.op.toUpperCase() | translate }}</span>
                      @if (c.other_column) {
                        <span class="mono col">{{ c.other_column }}</span>
                      } @else if (c.value !== undefined && c.value !== null) {
                        <span class="mono val">{{ value(c) }}</span>
                      }
                    </li>
                  }
                </ul>
              </div>
            }
          </li>
        }
      </ul>
    </section>
  `,
  styleUrl: './audit-panel.scss',
  styles: `
    .rules {
      list-style: none;
      margin: 0;
      padding: 0;
      border: 1px solid var(--border);
      border-radius: var(--radius);
      overflow: hidden;
      background: rgba(255, 255, 255, 0.55);
    }
    .rules > li + li {
      border-top: 1px solid var(--border);
    }
    .rule-head {
      display: flex;
      align-items: center;
      gap: 8px;
      width: 100%;
      padding: 10px 14px;
      border: none;
      background: transparent;
      font: inherit;
      color: var(--text);
      text-align: left;
      cursor: pointer;
    }
    .rule-head:hover {
      background: var(--row-hover);
    }
    .name {
      font-weight: 600;
      color: var(--ink);
    }
    .rule-body {
      padding: 0 14px 12px 36px;
    }
    .mode {
      margin: 0 0 6px;
      font-size: var(--text-xs);
      color: var(--muted);
    }
    .conds {
      margin: 0;
      padding: 0;
      list-style: none;
      display: flex;
      flex-direction: column;
      gap: 4px;
      font-size: var(--text-sm);
    }
    .conds li {
      display: flex;
      gap: 8px;
      align-items: baseline;
      flex-wrap: wrap;
    }
    .col {
      color: var(--violet-800);
    }
    .op {
      color: var(--body);
    }
    .val {
      padding: 1px 6px;
      border-radius: 4px;
      background: var(--violet-50);
    }
  `,
})
export class AuditRulesPanelComponent {
  readonly rules = input<AuditRule[]>([]);

  protected readonly view = computed(() =>
    this.rules().map((rule) => ({ rule, status: rule.status.toLowerCase(), ...ruleMode(rule) })),
  );
  /** KO rules start expanded; reset when the rule list changes. */
  protected readonly open = linkedSignal(
    () => new Set(this.view().flatMap((r, i) => (r.status === 'ko' ? [i] : []))),
  );
  protected readonly value = conditionValue;

  protected toggle(i: number): void {
    this.open.update((s) => {
      const next = new Set(s);
      if (next.has(i)) next.delete(i);
      else next.add(i);
      return next;
    });
  }
}
