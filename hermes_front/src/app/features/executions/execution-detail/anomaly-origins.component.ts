import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { AnomalyOrigin, OriginText, originText } from './anomaly-origins';

/**
 * Where the anomalies of a coherence check come from, under the check: one line per cause, saying what to do in
 * which file and for how many entries. The values and the reason open under the line, on demand: the list stays a
 * to-do list a controller reads at a glance, biggest cause first.
 */
@Component({
  selector: 'hermes-anomaly-origins',
  imports: [TranslatePipe, ...FORMAT_PIPES, IconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `@if (views().length) {
    <ul class="origins" [attr.aria-label]="'EXECUTIONS.ORIGINS.HEADING' | translate">
      @for (v of views(); track $index) {
        <li class="origin">
          <details>
            <summary>
              <hermes-icon name="chevron-right" [size]="14" class="caret" />
              <span class="line">{{ v.text.line | translate: v.text.params }}</span>
              @if (v.owner; as owner) {
                <span class="owner chip">{{ owner | translate }}</span>
              }
              <span class="rows">{{ v.rowsKey | translate: { count: (v.origin.rows | hNumber) } }}</span>
            </summary>
            <div class="detail">
              @if (v.origin.values.length) {
                <ul class="values">
                  @for (value of v.origin.values; track value.value) {
                    @let spoken = 'EXECUTIONS.ORIGINS.VALUE_ROWS' | translate: { value: value.value, count: (value.rows | hNumber) };
                    <!-- Read aloud, the number says what it counts; with a found value, the chip is read as written. -->
                    <li class="value chip mono" [attr.title]="spoken" [attr.aria-label]="value.found ? null : spoken">
                      <span>{{ value.value }}</span>
                      @if (value.found; as found) {
                        <span class="found">{{ 'EXECUTIONS.ORIGINS.FOUND' | translate: { found } }}</span>
                      }
                      <span class="count">×{{ value.rows | hNumber }}</span>
                    </li>
                  }
                  @if (v.origin.more > 0) {
                    <li class="more">
                      {{ 'EXECUTIONS.ORIGINS.MORE' | translate: { count: (v.origin.more | hNumber) } }}
                      @if (moreHref(); as href) {
                        <a [href]="href" download>{{ 'EXECUTIONS.ORIGINS.MORE_FILE' | translate }}</a>
                      }
                    </li>
                  }
                </ul>
              }
              <p class="why">
                <span class="why-label">{{ 'EXECUTIONS.ORIGINS.WHY' | translate }}</span>
                {{ v.text.operation | translate: v.text.params }}
              </p>
              @if (v.text.note; as note) {
                <p class="note">{{ note | translate }}</p>
              }
            </div>
          </details>
        </li>
      }
    </ul>
  }`,
  styles: `
    :host {
      display: block;
    }
    .origins,
    .values {
      list-style: none;
      margin: 0;
      padding: 0;
    }
    /* Under the check it explains: indented on the left, counts in the column of the check's KO. */
    .origins {
      padding: 0 calc(14px + var(--space-3)) var(--space-2) var(--space-4);
    }
    summary {
      display: grid;
      grid-template-columns: 14px minmax(0, 1fr) auto auto;
      align-items: center;
      column-gap: var(--space-3);
      padding: 6px var(--space-2);
      border-radius: var(--radius-sm);
      color: var(--text);
      font-size: var(--text-sm);
      list-style: none;
      cursor: pointer;
      transition: background var(--d-fast) var(--ease-out);
    }
    summary::-webkit-details-marker {
      display: none;
    }
    summary:hover {
      background: var(--violet-50);
    }
    summary:focus-visible {
      outline: 2px solid var(--violet-600);
      outline-offset: -2px;
    }
    .caret {
      color: var(--muted);
      transition: transform var(--d-fast) var(--ease-out);
    }
    details[open] > summary .caret {
      transform: rotate(90deg);
    }
    details[open] > summary .line {
      font-weight: 500;
    }
    .rows {
      color: var(--muted);
      font-variant-numeric: tabular-nums;
      text-align: right;
      white-space: nowrap;
    }
    /* Aligned on the text of the line, under the caret's column. */
    .detail {
      display: flex;
      flex-direction: column;
      gap: var(--space-2);
      padding: var(--space-1) var(--space-2) var(--space-3) calc(14px + var(--space-3) + var(--space-2));
    }
    .values {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    .value {
      gap: var(--space-2);
    }
    .value .count,
    .value .found {
      color: var(--muted);
    }
    .more {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .more a {
      margin-left: var(--space-1);
    }
    .why,
    .note {
      max-width: 95ch;
      margin: 0;
      text-wrap: pretty;
      color: var(--body);
      font-size: var(--text-xs);
    }
    .why-label {
      color: var(--text);
      font-weight: 600;
    }
    .note {
      color: var(--muted);
    }
    @media (prefers-reduced-motion: reduce) {
      summary,
      .caret {
        transition: none;
      }
    }
  `,
})
export class AnomalyOrigins {
  /** Origins to list, biggest first (`ruleOrigins`). */
  readonly origins = input.required<AnomalyOrigin[]>();
  /** Link to the file that lists every value, when the run has it. */
  readonly moreHref = input<string | null>(null);

  protected readonly views = computed<{ origin: AnomalyOrigin; text: OriginText; owner: string | null; rowsKey: string }[]>(() =>
    this.origins().map((origin) => ({
      origin,
      text: originText(origin),
      // Correcting their own files is the usual case: only a finding to check or a gap for the team is labelled.
      owner: origin.owner === 'business' ? null : `EXECUTIONS.ORIGINS.OWNER.${origin.owner.toUpperCase()}`,
      rowsKey: origin.rows <= 1 ? 'EXECUTIONS.ORIGINS.ROW' : 'EXECUTIONS.ORIGINS.ROWS',
    })),
  );
}
