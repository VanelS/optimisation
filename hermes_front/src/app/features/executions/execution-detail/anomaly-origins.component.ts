import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { AnomalyOrigin, OriginText, originText } from './anomaly-origins';

/**
 * Where the anomalies of a coherence check come from, under the check: for each cause, the file to act on, the
 * lookup that found nothing, what to do, how many entries and which values. A plain list, biggest cause first.
 */
@Component({
  selector: 'hermes-anomaly-origins',
  imports: [TranslatePipe, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `@if (views().length) {
    <ul class="origins" [attr.aria-label]="'EXECUTIONS.ORIGINS.HEADING' | translate">
      @for (v of views(); track $index) {
        <li class="origin">
          <div class="head">
            <span class="title">{{ v.text.title | translate: v.text.params }}</span>
            @if (v.origin.file; as file) {
              <span class="file small muted">{{ 'EXECUTIONS.ORIGINS.FILE' | translate: { file } }}</span>
            }
            <span class="spacer"></span>
            <span class="owner chip">{{ v.owner | translate }}</span>
            <span class="rows small">{{ 'EXECUTIONS.ORIGINS.ROWS' | translate: { count: (v.origin.rows | hNumber) } }}</span>
          </div>
          <p class="operation">{{ v.text.operation | translate: v.text.params }}</p>
          <p class="action">{{ v.text.action | translate: v.text.params }}</p>
          @if (v.note; as note) {
            <p class="note small muted">{{ note | translate }}</p>
          }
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
                <li class="more small muted">
                  {{ 'EXECUTIONS.ORIGINS.MORE' | translate: { count: (v.origin.more | hNumber) } }}
                  @if (moreHref(); as href) {
                    <a [href]="href" download>{{ 'EXECUTIONS.ORIGINS.MORE_FILE' | translate }}</a>
                  }
                </li>
              }
            </ul>
          }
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
    .origins {
      display: flex;
      flex-direction: column;
      gap: var(--space-4);
      padding: var(--space-3) var(--space-2) var(--space-4) var(--space-5);
    }
    .origin {
      display: flex;
      flex-direction: column;
      gap: var(--space-1);
      font-size: var(--text-sm);
    }
    .head {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: var(--space-1) var(--space-3);
    }
    .title {
      color: var(--text);
      font-weight: 600;
    }
    .rows {
      color: var(--body);
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
    }
    p {
      max-width: 85ch;
      margin: 0;
      color: var(--body);
    }
    .action {
      color: var(--text);
      font-weight: 500;
    }
    .note {
      margin-top: 2px;
    }
    .values {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1) var(--space-2);
      margin-top: var(--space-1);
    }
    .value {
      gap: var(--space-2);
    }
    .value .count,
    .value .found {
      color: var(--muted);
    }
    .more a {
      margin-left: var(--space-1);
    }
  `,
})
export class AnomalyOrigins {
  /** Origins to list, biggest first (`ruleOrigins`). */
  readonly origins = input.required<AnomalyOrigin[]>();
  /** Link to the file that lists every value, when the run has it. */
  readonly moreHref = input<string | null>(null);

  protected readonly views = computed<{ origin: AnomalyOrigin; text: OriginText; owner: string; note: string | null }[]>(() => {
    const noted = new Set<string>();
    return this.origins().map((origin) => {
      const text = originText(origin);
      // What to know about a column is said once, under its first cause.
      const note = noted.has(origin.column) ? null : text.note;
      noted.add(origin.column);
      return { origin, text, owner: `EXECUTIONS.ORIGINS.OWNER.${origin.owner.toUpperCase()}`, note };
    });
  });
}
