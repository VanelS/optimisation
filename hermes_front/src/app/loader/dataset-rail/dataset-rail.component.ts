import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { EmptyStateComponent } from '../../shared/empty-state.component';
import { NumberPipe } from '../../shared/format.pipes';
import { IconComponent } from '../../shared/icon.component';
import { SpinnerComponent } from '../../shared/spinner.component';
import { paletteColor } from '../models/sources.model';
import { DatasetStoreService } from '../services/dataset-store.service';
import { SourceSelectionService } from '../services/source-selection.service';

/** Validated datasets (edit / delete) and "Consolidate all" over reusable descriptors. */
@Component({
  selector: 'app-dataset-rail',
  imports: [TranslatePipe, IconComponent, EmptyStateComponent, SpinnerComponent, NumberPipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card rail-card" aria-labelledby="rail-title">
      <header class="card-head">
        <div>
          <h3 id="rail-title">{{ 'LOADER.RAIL.TITLE' | translate }}</h3>
          <p class="sub">{{ 'LOADER.RAIL.COUNT' | translate: { count: store.datasets().length } }}</p>
        </div>
        @if (sources.consolidable().length) {
          <button
            type="button"
            class="btn btn-sm"
            [disabled]="sources.isBusy('consolidate')"
            [title]="'LOADER.RAIL.CONSOLIDATE_HINT' | translate"
            (click)="sources.consolidateAll()"
          >
            @if (sources.isBusy('consolidate')) {
              <app-spinner [size]="12" />
            } @else {
              <hermes-icon name="layers" [size]="13" />
            }
            {{ 'LOADER.RAIL.CONSOLIDATE' | translate: { count: sources.consolidable().length } }}
          </button>
        }
      </header>

      <ul class="list">
        @for (d of store.datasets(); track d.id; let i = $index) {
          <li class="ds" [class.editing]="store.editingId() === d.id">
            <span class="swatch" [style.background]="color(i)" aria-hidden="true"></span>
            <div class="body">
              <strong class="truncate" [title]="d.name">{{ d.name }}</strong>
              <span class="mono small where truncate" [title]="d.sql ?? ''">
                @if (d.kind === 'excel') {
                  {{ d.sheet }}!{{ d.range }}
                } @else {
                  {{ d.sql }}
                }
              </span>
              <span class="small muted truncate" [title]="d.fileName">{{ d.fileName }}</span>
              <span class="chips">
                <span class="chip">{{ 'LOADER.KIND.' + d.kind | translate }}</span>
                <span class="chip">{{ 'LOADER.RAIL.ROWS' | translate: { count: (d.rowCount | hNumber) } }}</span>
                <span class="chip">{{ 'LOADER.RAIL.COLS' | translate: { count: d.cols.length } }}</span>
                @if (d.contributions?.length) {
                  <span class="chip chip-info">{{ 'LOADER.RAIL.FILES' | translate: { count: d.contributions!.length } }}</span>
                }
                @if (d.descriptorId) {
                  <span class="chip chip-violet">{{ 'LOADER.RAIL.REUSABLE' | translate }}</span>
                }
                @if (!d.rows.length && d.rowCount) {
                  <span class="chip chip-warn" [title]="'LOADER.RAIL.NOT_RELOADED_HINT' | translate">
                    {{ 'LOADER.RAIL.NOT_RELOADED' | translate }}
                  </span>
                }
              </span>
            </div>
            <div class="actions">
              <button
                type="button"
                class="btn btn-ghost btn-icon btn-sm"
                [attr.aria-label]="'LOADER.RAIL.EDIT' | translate: { name: d.name }"
                (click)="store.edit(d.id)"
              >
                <hermes-icon name="edit" [size]="14" />
              </button>
              <button
                type="button"
                class="btn btn-ghost btn-icon btn-sm danger"
                [attr.aria-label]="'LOADER.RAIL.DELETE' | translate: { name: d.name }"
                (click)="store.remove(d.id)"
              >
                <hermes-icon name="trash" [size]="14" />
              </button>
            </div>
          </li>
        } @empty {
          <li>
            <hermes-empty-state icon="layers" title="LOADER.RAIL.EMPTY_TITLE" message="LOADER.RAIL.EMPTY_MESSAGE" />
          </li>
        }
      </ul>

      @for (zone of errorZones; track zone) {
        @if (sources.errors()[zone]; as err) {
          <p class="panel-error" role="alert">{{ err | translate }}</p>
        }
      }
    </section>
  `,
  styles: `
    :host {
      display: block;
    }
    .rail-card {
      display: flex;
      flex-direction: column;
      gap: var(--space-3);
    }
    .card-head {
      margin-bottom: 0;
    }
    .list {
      list-style: none;
      margin: 0;
      padding: 0;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .ds {
      display: grid;
      grid-template-columns: 6px minmax(0, 1fr) auto;
      gap: 10px;
      padding: 10px 10px 10px 0;
      border: 1px solid var(--border);
      border-radius: var(--radius);
      background: rgba(255, 255, 255, 0.8);
      overflow: hidden;
      transition: border-color var(--d-fast), box-shadow var(--d-fast);
      &.editing {
        border-color: var(--violet-600);
        box-shadow: 0 0 0 3px var(--violet-50);
      }
    }
    .swatch {
      border-radius: 0 4px 4px 0;
    }
    .body {
      display: flex;
      flex-direction: column;
      gap: 2px;
      min-width: 0;
      strong {
        color: var(--ink);
        font-size: var(--text-sm);
      }
    }
    .where {
      color: var(--violet-800);
    }
    .chips {
      display: flex;
      flex-wrap: wrap;
      gap: 4px;
      margin-top: 4px;
    }
    .actions {
      display: flex;
      align-items: flex-start;
      gap: 2px;
    }
    .danger:hover:not(:disabled) {
      color: var(--ko);
      background: var(--ko-bg);
    }
    .panel-error {
      margin: 0;
      white-space: pre-line;
    }
  `,
})
export class DatasetRailComponent {
  protected readonly store = inject(DatasetStoreService);
  protected readonly sources = inject(SourceSelectionService);
  protected readonly errorZones = ['consolidate', 'descriptor'] as const;
  protected readonly color = paletteColor;
}
