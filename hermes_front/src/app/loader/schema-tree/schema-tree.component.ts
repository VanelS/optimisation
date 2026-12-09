import { UpperCasePipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, input, output, signal } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { NumberPipe } from '../../shared/format.pipes';
import { IconComponent } from '../../shared/icon.component';
import { DbTable } from '../models/sources.model';

/** Filterable table/column tree; clicking a name asks the editor to insert it. */
@Component({
  selector: 'app-schema-tree',
  imports: [TranslatePipe, IconComponent, NumberPipe, UpperCasePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <label class="sr-only" for="schema-filter">{{ 'LOADER.DB.FILTER' | translate }}</label>
    <div class="filter">
      <hermes-icon name="search" [size]="14" />
      <input
        id="schema-filter"
        class="input"
        type="search"
        [placeholder]="'LOADER.DB.FILTER' | translate"
        [value]="query()"
        (input)="query.set(filterInput.value)"
        #filterInput
      />
    </div>
    <ul class="tree" role="tree" [attr.aria-label]="'LOADER.DB.SCHEMA' | translate">
      @for (t of visible(); track t.nom) {
        <li role="treeitem" [attr.aria-expanded]="isOpen(t.nom)">
          <div class="table-row">
            <button
              type="button"
              class="btn btn-ghost btn-icon btn-sm"
              [attr.aria-label]="(isOpen(t.nom) ? 'LOADER.DB.COLLAPSE' : 'LOADER.DB.EXPAND') | translate"
              (click)="toggle(t.nom)"
            >
              <hermes-icon [name]="isOpen(t.nom) ? 'chevron-down' : 'chevron-right'" [size]="14" />
            </button>
            <button type="button" class="name mono" [title]="'LOADER.DB.INSERT' | translate" (click)="insert.emit(t.nom)">
              <hermes-icon name="database" [size]="13" />{{ t.nom }}
            </button>
            <span class="muted small">{{ t.lignes | hNumber }}</span>
          </div>
          @if (isOpen(t.nom)) {
            <ul role="group">
              @for (c of t.cols; track c.nom) {
                <li role="treeitem">
                  <button type="button" class="name col mono" [title]="'LOADER.DB.INSERT' | translate" (click)="insert.emit(c.nom)">
                    {{ c.nom }}
                  </button>
                  <span class="type mono">{{ c.type }}</span>
                  @if (c.cle) {
                    <span class="chip chip-violet mono">{{ c.cle | uppercase }}</span>
                  }
                </li>
              }
            </ul>
          }
        </li>
      } @empty {
        <li class="muted small empty-row">{{ 'LOADER.DB.NO_MATCH' | translate }}</li>
      }
    </ul>
  `,
  styles: `
    :host {
      display: flex;
      flex-direction: column;
      gap: 8px;
      min-width: 0;
    }
    .filter {
      position: relative;
      hermes-icon {
        position: absolute;
        left: 10px;
        top: 12px;
        color: var(--muted);
      }
      .input {
        padding-left: 30px;
      }
    }
    .tree,
    .tree ul {
      list-style: none;
      margin: 0;
      padding: 0;
    }
    .tree {
      overflow: auto;
      max-height: 360px;
    }
    .tree ul {
      padding-left: 30px;
    }
    .table-row,
    .tree ul li {
      display: flex;
      align-items: center;
      gap: 6px;
      min-height: 28px;
    }
    .name {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      border: none;
      background: none;
      padding: 2px 4px;
      border-radius: 6px;
      color: var(--ink);
      font-size: var(--text-xs);
      cursor: pointer;
      text-align: left;
      &:hover {
        background: var(--violet-50);
        color: var(--violet-800);
      }
      &.col {
        color: var(--text);
      }
    }
    .table-row .muted {
      margin-left: auto;
    }
    .type {
      font-size: 10px;
      color: var(--muted);
    }
    .empty-row {
      padding: 8px 4px;
    }
  `,
})
export class SchemaTreeComponent {
  readonly tables = input.required<DbTable[]>();
  readonly insert = output<string>();

  protected readonly query = signal('');
  private readonly opened = signal<ReadonlySet<string>>(new Set());

  /** Tables whose name matches, or that have matching columns (only those columns shown). */
  protected readonly visible = computed(() => {
    const q = this.query().trim().toLowerCase();
    if (!q) return this.tables();
    return this.tables()
      .map((t) => (t.nom.toLowerCase().includes(q) ? t : { ...t, cols: t.cols.filter((c) => c.nom.toLowerCase().includes(q)) }))
      .filter((t) => t.nom.toLowerCase().includes(q) || t.cols.length > 0);
  });

  protected isOpen(name: string): boolean {
    return !!this.query().trim() || this.opened().has(name);
  }

  protected toggle(name: string): void {
    this.opened.update((s) => {
      const copy = new Set(s);
      if (!copy.delete(name)) copy.add(name);
      return copy;
    });
  }
}
