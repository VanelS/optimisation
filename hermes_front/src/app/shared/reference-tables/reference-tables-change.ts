import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, computed, inject, input, output, signal } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { Api } from '../../core/api';
import { ControlVersionResponse } from '../../core/models';
import { AuthService } from '../../services/auth.service';
import { ReferenceTablesPreview, changeSides } from './reference-tables.models';

const SHOWN = 30;

/**
 * A proposed change to a control's settings tables: its row-by-row diff, its errors, and the
 * only button that saves it. Nothing is written until the user confirms here.
 */
@Component({
  selector: 'hermes-reference-tables-change',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @let p = preview();
    @if (p.errors.length) {
      <div class="panel-error" role="alert">
        <p>{{ 'CONTROLS.SETTINGS.ERRORS' | translate: { n: p.errors.length } }}</p>
        <ul>
          @for (e of p.errors; track $index) {
            <li>{{ e }}</li>
          }
        </ul>
      </div>
    }
    @if (!p.diff.length) {
      <p class="muted">{{ 'CONTROLS.SETTINGS.NO_CHANGE' | translate }}</p>
    } @else {
      <p class="summary">{{ 'CONTROLS.SETTINGS.CHANGES' | translate: { n: p.diff.length, version: p.base_version ?? '—' } }}</p>
      <div class="table-wrap">
        <table class="table">
          <thead>
            <tr>
              <th scope="col">{{ 'CONTROLS.SETTINGS.CHANGE' | translate }}</th>
              <th scope="col">{{ 'CONTROLS.SETTINGS.SHEET' | translate }}</th>
              <th scope="col">{{ 'CONTROLS.SETTINGS.RULE' | translate }}</th>
              <th scope="col">{{ 'CONTROLS.SETTINGS.BEFORE' | translate }}</th>
              <th scope="col">{{ 'CONTROLS.SETTINGS.AFTER' | translate }}</th>
            </tr>
          </thead>
          <tbody>
            @for (c of rows(); track $index) {
              <tr>
                <td>
                  <span class="chip">{{ 'CONTROLS.SETTINGS.KIND.' + c.change | translate }}</span>
                </td>
                <td>{{ c.sheet }}</td>
                <td>{{ c.key }}</td>
                <td class="mono">{{ c.before }}</td>
                <td class="mono">{{ c.after }}</td>
              </tr>
            }
          </tbody>
        </table>
      </div>
      @if (p.diff.length > rows().length) {
        <p class="muted small">{{ 'CONTROLS.SETTINGS.MORE' | translate: { n: p.diff.length - rows().length } }}</p>
      }
    }
    @if (canSave()) {
      <label class="field">
        <span>{{ 'CONTROLS.SETTINGS.REASON' | translate }}</span>
        <input
          class="input"
          maxlength="500"
          [value]="reason()"
          [placeholder]="'CONTROLS.SETTINGS.REASON_HINT' | translate"
          (input)="reason.set($any($event.target).value)"
        />
      </label>
    }
    @if (error(); as e) {
      <p class="field-error" role="alert">{{ e | translate }}</p>
    }
    <div class="foot">
      @if (!isAdmin()) {
        <span class="muted small">{{ 'CONTROLS.SETTINGS.ADMIN_ONLY' | translate }}</span>
      } @else if (canSave()) {
        <label class="option">
          <input type="checkbox" [checked]="makeChampion()" (change)="makeChampion.set($any($event.target).checked)" />
          {{ 'CONTROLS.RULES.MAKE_CHAMPION' | translate }}
        </label>
      }
      <span class="spacer"></span>
      <button type="button" class="btn btn-sm" (click)="dismissed.emit()">{{ 'COMMON.CANCEL' | translate }}</button>
      <button type="button" class="btn btn-sm" [class.btn-primary]="primary()" [disabled]="!canSave() || busy()" (click)="save()">
        {{ 'CONTROLS.SETTINGS.CONFIRM' | translate }}
      </button>
    </div>
  `,
  styles: `
    :host {
      display: flex;
      flex-direction: column;
      gap: var(--space-3);
    }
    p,
    ul {
      margin: 0;
    }
    ul {
      padding-left: var(--space-5);
    }
    .summary {
      color: var(--ink);
      font-weight: 500;
    }
    .table-wrap {
      max-height: 320px;
      overflow: auto;
    }
    .table {
      font-size: var(--text-xs);
    }
    .table td {
      vertical-align: top;
      white-space: normal;
    }
    .foot {
      display: flex;
      align-items: center;
      gap: var(--space-3);
      flex-wrap: wrap;
    }
    .option {
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: var(--text-sm);
    }
  `,
})
export class ReferenceTablesChange {
  readonly controlId = input.required<string>();
  readonly preview = input.required<ReferenceTablesPreview>();
  /** False where the surrounding view already has its primary action (the assistant panel). */
  readonly primary = input(true);
  readonly saved = output<ControlVersionResponse>();
  readonly dismissed = output<void>();

  private readonly api = inject(Api);
  protected readonly isAdmin = inject(AuthService).isSuperUser;
  protected readonly makeChampion = signal(true);
  /** Why the change is made, or who asked for it: kept in the journal with the before/after rows. */
  protected readonly reason = signal('');
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);

  protected readonly rows = computed(() =>
    this.preview()
      .diff.slice(0, SHOWN)
      .map((c) => ({ ...c, ...changeSides(c) })),
  );
  protected readonly canSave = computed(() => this.isAdmin() && !this.preview().errors.length && this.preview().diff.length > 0);

  protected save(): void {
    const p = this.preview();
    this.busy.set(true);
    this.error.set(null);
    this.api
      .saveReferenceTables(this.controlId(), {
        tables: p.tables,
        base_version: p.base_version,
        make_champion: this.makeChampion(),
        reason: this.reason().trim() || undefined,
      })
      .subscribe({
        next: (res) => {
          this.busy.set(false);
          this.saved.emit(res);
        },
        error: (e: HttpErrorResponse) => {
          this.busy.set(false);
          const detail: unknown = e.error?.detail;
          this.error.set(typeof detail === 'string' ? detail : Array.isArray(detail) ? detail.join(' ') : 'COMMON.SAVE_ERROR');
        },
      });
  }
}
