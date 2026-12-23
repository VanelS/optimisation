import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { FilterReport, PHASE_GAP } from './fused-gate';

/** Filters that have their own label. Any other key the back counts is shown by its key. */
const NAMED = new Set([
  'empty_rows',
  'entity',
  'section_nt',
  'entry_type_auto',
  'pci_excluded',
  'account_typology',
  'normative_code',
  'not_fdi',
  'blank_key',
  PHASE_GAP,
]);

/**
 * Entries removed filter by filter, in the order the filters apply: from the dropped file down to the volume that
 * is categorized. An entry is counted once, at the first filter that removes it, so the lines add up.
 */
@Component({
  selector: 'hermes-filter-report',
  imports: [TranslatePipe, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<div class="table-wrap">
    <table class="table">
      <caption class="sr-only">
        {{
          'EXECUTIONS.FILTERS.TITLE' | translate
        }}
      </caption>
      <thead>
        <tr>
          <th scope="col">{{ 'EXECUTIONS.FILTERS.FILTER' | translate }}</th>
          <th scope="col" class="num">{{ 'EXECUTIONS.FILTERS.REMOVED' | translate }}</th>
          <th scope="col" class="num">{{ 'EXECUTIONS.FILTERS.REMAINING' | translate }}</th>
        </tr>
      </thead>
      <tbody>
        <tr class="edge" data-filter="start">
          <th scope="row">{{ 'EXECUTIONS.FILTERS.START' | translate }}</th>
          <td class="num"></td>
          <td class="num">{{ report().start | hNumber }}</td>
        </tr>
        @for (f of rows(); track $index) {
          <tr [attr.data-filter]="f.key" [class.none]="!f.removed">
            <th scope="row">{{ f.label ? (f.label | translate) : f.key }}</th>
            <td class="num">{{ f.removed ? '−' : '' }}{{ f.removed | hNumber }}</td>
            <td class="num">{{ f.remaining | hNumber }}</td>
          </tr>
        }
        <tr class="edge" data-filter="final">
          <th scope="row">{{ 'EXECUTIONS.FILTERS.FINAL' | translate }}</th>
          <td class="num">{{ removed() ? '−' : '' }}{{ removed() | hNumber }}</td>
          <td class="num">{{ report().final | hNumber }}</td>
        </tr>
      </tbody>
    </table>
  </div>`,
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
      font-weight: 400;
    }
    .edge th[scope='row'],
    .edge td {
      font-weight: 600;
    }
    .none {
      color: var(--muted);
    }
  `,
})
export class FilterReportTable {
  readonly report = input.required<FilterReport>();

  protected readonly rows = computed(() =>
    this.report().filters.map((f) => ({ ...f, label: NAMED.has(f.key) ? `EXECUTIONS.FILTERS.KEY.${f.key.toUpperCase()}` : null })),
  );
  protected readonly removed = computed(() => this.report().start - this.report().final);
}
