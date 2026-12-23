import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { AnomalyOrigin, OriginText, originText } from './anomaly-origins';

/**
 * Where the anomalies of a coherence check come from, under the check or under the file to act on: one line per
 * cause, saying what to do, in which file and for how many entries. The values and the reason open under the line, on demand: the list stays a
 * to-do list a controller reads at a glance, biggest cause first. Listed as what to fix (`prominent`), each cause
 * leads with its count, written large: the size of the work is read before the instruction.
 */
@Component({
  selector: 'hermes-anomaly-origins',
  imports: [TranslatePipe, ...FORMAT_PIPES, IconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `@if (views().length) {
    <ul class="origins" [class.lead]="prominent()" [attr.aria-label]="'EXECUTIONS.ORIGINS.HEADING' | translate">
      @for (v of views(); track $index) {
        <li class="origin">
          <details>
            <summary>
              @if (prominent()) {
                <span class="count" [class.review]="v.origin.review">
                  <strong>{{ v.origin.rows | hNumber }}</strong>
                  <span class="unit">{{ v.unitKey | translate }}</span>
                </span>
              } @else {
                <hermes-icon name="chevron-right" [size]="14" class="caret" />
              }
              <span class="what">
                <span class="line">{{ v.text.line | translate: v.text.params }}</span>
                @if (showFile()) {
                  <span class="file">{{ v.origin.file ?? v.origin.source }}</span>
                }
              </span>
              @if (v.origin.review) {
                <span class="review chip">{{ 'EXECUTIONS.ORIGINS.REVIEW' | translate }}</span>
              }
              @if (v.owner; as owner) {
                <span class="owner chip">{{ owner | translate }}</span>
              }
              @if (prominent()) {
                <!-- The whole line opens the values: this only says so, where a button is expected. -->
                <span class="toggle btn btn-sm" aria-hidden="true">
                  <span class="show">{{ 'EXECUTIONS.ORIGINS.SHOW_VALUES' | translate }}</span>
                  <span class="hide">{{ 'EXECUTIONS.ORIGINS.HIDE_VALUES' | translate }}</span>
                </span>
              } @else {
                <span class="rows">{{ v.rowsKey | translate: { count: (v.origin.rows | hNumber) } }}</span>
              }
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
              @if (v.origin.checks?.length) {
                <p class="checks">
                  <span class="why-label">{{ v.checksKey | translate }}</span
                  >{{ ' ' }}<span class="mono">{{ v.origin.checks!.join(', ') }}</span>
                </p>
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
    /* Listed as what to fix: the count first and large, then the instruction, then the way in to the values. */
    .origins.lead {
      padding: 0;
    }
    .lead summary {
      display: flex;
      flex-wrap: wrap;
      column-gap: var(--space-4);
      row-gap: var(--space-2);
      padding: var(--space-3) var(--space-4);
    }
    .lead .what {
      flex: 1 1 260px;
      min-width: 0;
      color: var(--ink);
      font-size: var(--text-base);
    }
    .count {
      flex: 0 0 76px;
      display: flex;
      flex-direction: column;
      gap: 2px;
    }
    .count strong {
      color: var(--ko);
      font: 700 30px / 1 var(--font-brand);
      font-variant-numeric: tabular-nums;
      letter-spacing: -0.01em;
    }
    .count.review strong {
      color: var(--warn);
    }
    .count .unit {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .toggle {
      pointer-events: none;
    }
    details[open] > summary .toggle .show,
    details:not([open]) > summary .toggle .hide {
      display: none;
    }
    .lead .detail {
      padding: var(--space-2) var(--space-4) var(--space-4) calc(76px + var(--space-4) * 2);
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
    /* The file to open, beside what to do in it: data to read, quieter than the instruction. */
    .file {
      margin-left: var(--space-2);
      color: var(--muted);
    }
    .file::before {
      content: '·';
      margin-right: var(--space-2);
    }
    .why,
    .note,
    .checks {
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
    .checks .mono {
      color: var(--text);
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
  /** Off when the list already sits under its file (the view by file). */
  readonly showFile = input(true);
  /** The list is what to fix on a halted run: each cause leads with its count, written large. */
  readonly prominent = input(false);

  protected readonly views = computed<
    { origin: AnomalyOrigin; text: OriginText; owner: string | null; rowsKey: string; unitKey: string; checksKey: string }[]
  >(
    () =>
      this.origins().map((origin) => ({
        origin,
        text: originText(origin),
        // Correcting their own files is the usual case: only a finding to check or a gap for the team is labelled.
        owner: origin.owner === 'business' ? null : `EXECUTIONS.ORIGINS.OWNER.${origin.owner.toUpperCase()}`,
        rowsKey: origin.rows <= 1 ? 'EXECUTIONS.ORIGINS.ROW' : 'EXECUTIONS.ORIGINS.ROWS',
        unitKey: origin.rows <= 1 ? 'EXECUTIONS.ORIGINS.UNIT_ONE' : 'EXECUTIONS.ORIGINS.UNIT_MANY',
        // Listed by file: the checks the cause explains are KO checks, or checks to review that block nothing.
        checksKey: `EXECUTIONS.ORIGINS.CHECK${(origin.checks?.length ?? 0) > 1 ? 'S' : ''}${origin.review ? '_REVIEW' : ''}`,
      })),
  );
}
