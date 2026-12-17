import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { IconComponent } from '../../../shared/icon.component';
import { activeFilterCount } from './categorization-evaluation-logic';
import {
  EMPTY_FILTERS,
  EVALUATION_STATUSES,
  EvaluationFilters,
  EvaluationOrigin,
  EvaluationStatus,
  FILTER_ORIGINS,
  OperatorOption,
} from './evaluation.model';

/** Presentation only: emits the next filter set, the parent owns the state and the query. */
@Component({
  selector: 'hermes-evaluation-filters',
  imports: [TranslatePipe, IconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="filters">
      <div class="field">
        <span class="label" id="eval-filter-origins">{{ 'EVALUATIONS.FILTERS.ORIGIN' | translate }}</span>
        <div class="pill-group" role="group" aria-labelledby="eval-filter-origins">
          @for (o of origins; track o) {
            <button
              type="button"
              class="pill"
              [class.active]="filters().origins.includes(o)"
              [attr.aria-pressed]="filters().origins.includes(o)"
              (click)="toggleOrigin(o)"
            >
              {{ 'EVALUATIONS.ORIGINS.' + o | translate }}
            </button>
          }
        </div>
      </div>
      <div class="field">
        <label for="eval-filter-status">{{ 'EVALUATIONS.FILTERS.STATUS' | translate }}</label>
        <select id="eval-filter-status" class="input" (change)="patch({ status: $any($event.target).value || null })">
          <option value="" [selected]="!filters().status">{{ 'COMMON.ALL' | translate }}</option>
          @for (s of statuses; track s) {
            <option [value]="s" [selected]="filters().status === s">{{ 'EVALUATIONS.STATUS.' + s.toUpperCase() | translate }}</option>
          }
        </select>
      </div>
      <div class="field">
        <label for="eval-filter-modified">{{ 'EVALUATIONS.FILTERS.MODIFIED' | translate }}</label>
        <select id="eval-filter-modified" class="input" (change)="setModified($any($event.target).value)">
          <option value="" [selected]="filters().categories_modified === null">{{ 'COMMON.ALL' | translate }}</option>
          <option value="true" [selected]="filters().categories_modified === true">{{ 'EVALUATIONS.FILTERS.MODIFIED_YES' | translate }}</option>
          <option value="false" [selected]="filters().categories_modified === false">{{ 'EVALUATIONS.FILTERS.MODIFIED_NO' | translate }}</option>
        </select>
      </div>
      <div class="field operator">
        <label for="eval-filter-operator">{{ 'EVALUATIONS.FILTERS.OPERATOR' | translate }}</label>
        <select
          id="eval-filter-operator"
          class="input"
          [disabled]="filters().my_lines"
          (change)="patch({ operator_id: $any($event.target).value || null })"
        >
          <option value="" [selected]="!filters().operator_id">{{ 'COMMON.ALL' | translate }}</option>
          @for (o of operators(); track o.id) {
            <option [value]="o.id" [selected]="filters().operator_id === o.id">
              {{ o.label }}@if (o.count !== undefined) { ({{ o.count }}) }
            </option>
          }
        </select>
      </div>
      <label class="check" [class.disabled]="!myLinesAvailable()" [title]="myLinesAvailable() ? '' : ('EVALUATIONS.FILTERS.MY_LINES_NONE' | translate)">
        <input
          type="checkbox"
          [checked]="filters().my_lines"
          [disabled]="!myLinesAvailable()"
          (change)="patch({ my_lines: $any($event.target).checked })"
        />
        {{ 'EVALUATIONS.FILTERS.MY_LINES' | translate }}
      </label>
      @if (active()) {
        <button type="button" class="btn btn-ghost btn-sm clear" (click)="filtersChange.emit(empty)">
          <hermes-icon name="x" [size]="13" />{{ 'EVALUATIONS.FILTERS.CLEAR' | translate: { count: active() } }}
        </button>
      }
    </div>
  `,
  styles: `
    .filters {
      align-items: flex-end;
    }
    .field {
      min-width: 150px;
    }
    .field .label {
      font-size: var(--text-xs);
      font-weight: 600;
      color: var(--label);
    }
    .pill-group .pill {
      height: 34px;
      border-color: var(--border);
      background: rgba(255, 255, 255, 0.7);
    }
    .pill-group .pill.active {
      border-color: var(--violet-600);
      background: var(--violet-50);
      color: var(--violet-800);
      font-weight: 600;
    }
    .operator {
      min-width: 220px;
    }
    .check {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      height: 38px;
      font-size: var(--text-sm);
      color: var(--text);
      cursor: pointer;
    }
    .check.disabled {
      color: var(--muted);
      cursor: not-allowed;
    }
    .check input {
      accent-color: var(--violet-700);
    }
    .clear {
      height: 38px;
    }
  `,
})
export class EvaluationFiltersBar {
  readonly filters = input<EvaluationFilters>(EMPTY_FILTERS);
  readonly operators = input<OperatorOption[]>([]);
  readonly myLinesAvailable = input(false);
  readonly filtersChange = output<EvaluationFilters>();

  protected readonly origins = FILTER_ORIGINS;
  protected readonly statuses: EvaluationStatus[] = EVALUATION_STATUSES;
  protected readonly empty = EMPTY_FILTERS;
  protected readonly active = computed(() => activeFilterCount(this.filters()));

  protected patch(change: Partial<EvaluationFilters>): void {
    this.filtersChange.emit({ ...this.filters(), ...change });
  }

  protected setModified(value: string): void {
    this.patch({ categories_modified: value === '' ? null : value === 'true' });
  }

  protected toggleOrigin(o: EvaluationOrigin): void {
    const current = this.filters().origins;
    this.patch({ origins: current.includes(o) ? current.filter((x) => x !== o) : [...current, o] });
  }
}
