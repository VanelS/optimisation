import { ChangeDetectionStrategy, Component, model } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { PlanningStep } from '../../../core/models';
import { IconComponent } from '../../../shared/icon.component';
import { STEP_STATUSES, STEP_TRIGGERS, moveStep, stepError } from './planning-logic';

/** Inline editor of planning steps: add, edit, reorder, delete. */
@Component({
  selector: 'hermes-list-view',
  imports: [TranslatePipe, IconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (steps().length) {
      <div class="table-wrap">
        <table class="table">
          <thead>
            <tr>
              <th scope="col">#</th>
              <th scope="col">{{ 'PLANNING.COL.NAME' | translate }}</th>
              <th scope="col">{{ 'PLANNING.COL.RESPONSIBLE' | translate }}</th>
              <th scope="col">{{ 'PLANNING.COL.START' | translate }}</th>
              <th scope="col">{{ 'PLANNING.COL.END' | translate }}</th>
              <th scope="col">{{ 'PLANNING.COL.STATUS' | translate }}</th>
              <th scope="col">{{ 'PLANNING.COL.TRIGGER' | translate }}</th>
              <th scope="col"><span class="sr-only">{{ 'COMMON.ACTIONS' | translate }}</span></th>
            </tr>
          </thead>
          <tbody>
            @for (s of steps(); track s.id; let i = $index, first = $first, last = $last) {
              @let err = error(s);
              <tr [class.invalid]="err">
                <td class="mono muted">{{ i + 1 }}</td>
                <td class="name">
                  <input
                    class="input"
                    [class.invalid]="err === 'NAME_REQUIRED' || err === 'NAME_TOO_LONG'"
                    [value]="s.name"
                    maxlength="200"
                    required
                    [attr.aria-label]="'PLANNING.COL.NAME' | translate"
                    [attr.aria-invalid]="!!err"
                    [placeholder]="'PLANNING.LIST.NAME_PLACEHOLDER' | translate"
                    (input)="set(i, 'name', $event)"
                  />
                  @if (err) {
                    <span class="field-error" role="alert">{{ 'PLANNING.ERR.' + err | translate }}</span>
                  }
                </td>
                <td>
                  <input
                    class="input"
                    [value]="s.responsible ?? ''"
                    [attr.aria-label]="'PLANNING.COL.RESPONSIBLE' | translate"
                    (change)="set(i, 'responsible', $event)"
                  />
                </td>
                <td>
                  <input
                    type="date"
                    class="input"
                    [value]="s.start_date ?? ''"
                    [attr.aria-label]="'PLANNING.COL.START' | translate"
                    (change)="set(i, 'start_date', $event)"
                  />
                </td>
                <td>
                  <input
                    type="date"
                    class="input"
                    [class.invalid]="err === 'END_BEFORE_START'"
                    [value]="s.end_date ?? ''"
                    [min]="s.start_date ?? ''"
                    [attr.aria-label]="'PLANNING.COL.END' | translate"
                    (change)="set(i, 'end_date', $event)"
                  />
                </td>
                <td>
                  <select class="input" [attr.aria-label]="'PLANNING.COL.STATUS' | translate" (change)="set(i, 'status', $event)">
                    @for (st of statuses; track st) {
                      <option [value]="st" [selected]="st === s.status">{{ 'PLANNING.STEP_STATUS.' + st | translate }}</option>
                    }
                  </select>
                </td>
                <td>
                  <select class="input" [attr.aria-label]="'PLANNING.COL.TRIGGER' | translate" (change)="set(i, 'trigger', $event)">
                    <option value="" [selected]="!s.trigger">{{ 'PLANNING.TRIGGER.NONE' | translate }}</option>
                    @for (t of triggers; track t) {
                      <option [value]="t" [selected]="t === s.trigger">{{ 'PLANNING.TRIGGER.' + t | translate }}</option>
                    }
                  </select>
                </td>
                <td class="actions">
                  <button type="button" class="btn btn-sm btn-icon btn-ghost" [disabled]="first" (click)="move(i, -1)" [attr.aria-label]="'PLANNING.LIST.MOVE_UP' | translate">
                    <hermes-icon name="arrow-up" [size]="14" />
                  </button>
                  <button type="button" class="btn btn-sm btn-icon btn-ghost" [disabled]="last" (click)="move(i, 1)" [attr.aria-label]="'PLANNING.LIST.MOVE_DOWN' | translate">
                    <hermes-icon name="arrow-down" [size]="14" />
                  </button>
                  <button type="button" class="btn btn-sm btn-icon btn-ghost del" (click)="remove(i)" [attr.aria-label]="'PLANNING.LIST.REMOVE' | translate">
                    <hermes-icon name="trash" [size]="14" />
                  </button>
                </td>
              </tr>
            }
          </tbody>
        </table>
      </div>
    } @else {
      <p class="empty">{{ 'PLANNING.LIST.EMPTY' | translate }}</p>
    }
    <button type="button" class="btn btn-sm add" (click)="add()">
      <hermes-icon name="plus" [size]="14" />{{ 'PLANNING.LIST.ADD' | translate }}
    </button>
  `,
  styles: `
    .table td {
      padding: 6px 6px;
      vertical-align: top;
    }
    .table .input {
      height: 32px;
      padding: 0 8px;
      min-width: 110px;
    }
    .name .input {
      min-width: 200px;
    }
    .name .field-error {
      margin-top: 4px;
    }
    select.input {
      min-width: 130px;
    }
    tr.invalid {
      background: #fff7f8;
    }
    .actions {
      white-space: nowrap;
    }
    .del:hover:not(:disabled) {
      color: var(--ko);
    }
    .add {
      margin-top: 12px;
    }
    .empty {
      padding: 24px;
    }
  `,
})
export class ListViewComponent {
  readonly steps = model.required<PlanningStep[]>();
  protected readonly statuses = STEP_STATUSES;
  protected readonly triggers = STEP_TRIGGERS;
  protected readonly error = stepError;

  /** Name keeps the raw text while typing; other fields store trimmed text or null. */
  protected set(index: number, key: 'name' | 'responsible' | 'start_date' | 'end_date' | 'status' | 'trigger', e: Event): void {
    const raw = (e.target as HTMLInputElement | HTMLSelectElement).value;
    const value = key === 'name' ? raw : raw.trim() || null;
    this.steps.update((list) => list.map((s, i) => (i === index ? { ...s, [key]: value } : s)));
  }
  protected move(index: number, delta: -1 | 1): void {
    this.steps.update((list) => moveStep(list, index, delta));
  }
  protected remove(index: number): void {
    this.steps.update((list) => list.filter((_, i) => i !== index));
  }
  protected add(): void {
    const step: PlanningStep = {
      id: crypto.randomUUID(),
      name: '',
      responsible: null,
      start_date: null,
      end_date: null,
      status: 'pending',
      trigger: null,
    };
    this.steps.update((list) => [...list, step]);
  }
}
