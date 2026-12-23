import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { AnomalyOrigin } from './anomaly-origins';
import { AnomalyOrigins } from './anomaly-origins.component';
import { CoherenceCheck } from './fused-gate';

/** Checks that have their own texts. Any other key the back declares is shown by its key, with the general advice. */
const DESCRIBED = new Set([
  'pci_missing',
  'typology_missing',
  'department_missing',
  'bu_missing',
  'section_not_t',
  'entry_type_missing',
  'pci_exclusion_missing',
  'typology_not_standard',
  'operator_name_missing',
  'validator_name_missing',
  'four_eyes',
  'app_description_missing',
]);

/** Translation key of the name of a check that has its own texts; null for any other key the back declares. */
export function checkLabel(key: string): string | null {
  return DESCRIBED.has(key) ? `EXECUTIONS.CHECKS.ITEM.${key.toUpperCase()}.LABEL` : null;
}

/**
 * Coherence checks of the enrichment that found entries: which ones block the run and which are only to review,
 * for how many entries, and what to do about each. The causes the page gives for a check (file to open, values)
 * open right under it, with the rule of the control that judged its entries KO: the check and that rule are the
 * same anomaly under two names, said here in one place.
 */
@Component({
  selector: 'hermes-coherence-checks',
  imports: [TranslatePipe, ...FORMAT_PIPES, AnomalyOrigins],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `@if (rows().length) {
    <div class="table-wrap">
      <table class="table">
        <caption class="sr-only">
          {{
            'EXECUTIONS.CHECKS.TITLE' | translate
          }}
        </caption>
        <thead>
          <tr>
            <th scope="col">{{ 'EXECUTIONS.CHECKS.CHECK' | translate }}</th>
            <th scope="col">{{ 'EXECUTIONS.CHECKS.STATUS' | translate }}</th>
            <th scope="col" class="num">{{ 'EXECUTIONS.CHECKS.ROWS' | translate }}</th>
            <th scope="col">{{ 'EXECUTIONS.CHECKS.ACTION' | translate }}</th>
          </tr>
        </thead>
        <tbody>
          @for (c of rows(); track c.key) {
            <tr [attr.data-check]="c.key">
              <th scope="row">{{ c.label ? (c.label | translate) : c.key }}</th>
              <td>
                <span class="chip" [class.chip-ko]="c.status === 'ko'" [class.chip-warn]="c.status === 'pending'">
                  {{ (c.status === 'ko' ? 'EXECUTIONS.CHECKS.BLOCKING' : 'EXECUTIONS.CHECKS.TO_REVIEW') | translate }}
                </span>
                @if (c.escalated) {
                  <span class="why small muted">{{ 'EXECUTIONS.CHECKS.ESCALATED' | translate }}</span>
                }
              </td>
              <td class="num">{{ c.rows | hNumber }}</td>
              <td class="action">{{ c.action | translate }}</td>
            </tr>
            @let causes = origins()[c.key];
            @let judged = rules()[c.key] ?? [];
            @if (causes || judged.length) {
              <tr class="causes" [attr.data-causes]="c.key">
                <td colspan="4">
                  @if (causes) {
                    <hermes-anomaly-origins [origins]="causes" [moreHref]="moreHref()" />
                  }
                  @if (judged.length) {
                    <p class="judged small">
                      <span class="muted">{{ 'EXECUTIONS.CHECKS.JUDGED_BY' | translate }}</span>
                      @for (rule of judged; track rule.rule_name) {
                        <span class="rule">
                          <button
                            type="button"
                            class="link-btn mono"
                            [attr.data-rule]="rule.rule_name"
                            [attr.title]="'EXECUTIONS.DETAIL.RULE_ROWS' | translate: { rule: rule.rule_name }"
                            (click)="ruleRows.emit(rule.rule_name)"
                          >
                            {{ rule.rule_name }}
                          </button>
                          <span class="chip chip-ko">{{ rule.n_ko | hNumber }} {{ 'STATUS.KO' | translate }}</span>
                        </span>
                      }
                    </p>
                  }
                </td>
              </tr>
            }
          }
        </tbody>
      </table>
    </div>
  }`,
  styles: `
    :host {
      display: block;
    }
    /* A row header reads as the name of its row, not as a column heading. */
    th[scope='row'] {
      background: none;
      color: var(--text);
      font-size: inherit;
      letter-spacing: normal;
      text-transform: none;
      white-space: normal;
      font-weight: 500;
    }
    .why {
      display: block;
      margin-top: var(--space-1);
    }
    .action {
      max-width: 60ch;
      text-wrap: pretty;
    }
    .causes td {
      padding: 0;
    }
    /* The rule that judged the entries of the check: its name is data, read after the causes. */
    .judged {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1) var(--space-3);
      margin: 0;
      padding: 0 var(--space-4) var(--space-3) calc(var(--space-4) + var(--space-2));
    }
    .rule {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
    }
  `,
})
export class CoherenceChecks {
  /** Checks to list, blocking ones first (`coherenceChecks`). */
  readonly checks = input.required<CoherenceCheck[]>();
  /** Causes to open under a check, by check key (`reviewOrigins`). */
  readonly origins = input<Record<string, AnomalyOrigin[]>>({});
  /** Link to the file that lists every value, when the run has it. */
  readonly moreHref = input<string | null>(null);
  /** Rules of the control that judged the entries of a check KO, by check key (`rulesByCheck`). */
  readonly rules = input<Record<string, { rule_name: string; n_ko: number }[] | undefined>>({});

  /** The user asks for the rows a rule judged KO: the page shows them. */
  readonly ruleRows = output<string>();

  protected readonly rows = computed(() =>
    this.checks().map((check) => {
      const base = `EXECUTIONS.CHECKS.ITEM.${check.key.toUpperCase()}`;
      const described = DESCRIBED.has(check.key);
      const fallback = check.status === 'ko' ? 'EXECUTIONS.CHECKS.ACTION_BLOCKING' : 'EXECUTIONS.CHECKS.ACTION_TO_REVIEW';
      return { ...check, label: checkLabel(check.key), action: described ? `${base}.ACTION` : fallback };
    }),
  );
}
