import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, DestroyRef, computed, effect, inject, signal, untracked } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { Api } from '../../../../core/api';
import { ControlVersionResponse } from '../../../../core/models';
import { PageContextService } from '../../../../core/page-context.service';
import { ToastService } from '../../../../core/toast.service';
import { FORMAT_PIPES } from '../../../../shared/format.pipes';
import { IconComponent } from '../../../../shared/icon.component';
import { ReferenceTablesChange } from '../../../../shared/reference-tables/reference-tables-change';
import {
  ACTIVE_COLUMN,
  ReferenceOperation,
  ReferenceRow,
  ReferenceTables,
  ReferenceTablesPreview,
  matchOf,
  rowOperation,
} from '../../../../shared/reference-tables/reference-tables.models';
import { SpinnerComponent } from '../../../../shared/spinner.component';
import { AuthService } from '../../../../services/auth.service';
import { ControlDetailStore } from '../control-detail.store';
import { errorDetail } from './pane-utils';

/** Columns with a closed list of values; any other column is free text. */
const CHOICES: Record<string, string[]> = {
  Mode: ['', 'Force', 'CMF/CMFR', 'NR/R'],
  Followed: ['', 'True', 'False'],
  Eligible: ['', 'True', 'False'],
  'Financing Tick': ['', 'True', 'False'],
};

interface RowEdit {
  sheet: string;
  columns: string[];
  /** Null for a new row. */
  original: ReferenceRow | null;
  values: ReferenceRow;
}

/** The settings tables the control reads (stored with its champion version), their import and their row editor. */
@Component({
  selector: 'hermes-control-settings-pane',
  imports: [TranslatePipe, SpinnerComponent, IconComponent, ReferenceTablesChange, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './settings-pane.html',
  styleUrl: './panes.scss',
})
export class SettingsPane {
  protected readonly store = inject(ControlDetailStore);
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);
  private readonly pageContext = inject(PageContextService);
  protected readonly isAdmin = inject(AuthService).isSuperUser;
  protected readonly active = ACTIVE_COLUMN;

  protected readonly data = signal<ReferenceTables | null>(null);
  protected readonly state = signal<'loading' | 'error' | 'ready'>('loading');
  protected readonly preview = signal<ReferenceTablesPreview | null>(null);
  protected readonly importing = signal(false);
  /** The row being added or edited; nothing is saved before the preview is confirmed. */
  protected readonly editing = signal<RowEdit | null>(null);
  /** Rows can be edited once the tables are stored: before that, an edit would start from empty tables. */
  protected readonly canEdit = computed(() => this.isAdmin() && !!this.data()?.stored);

  protected readonly sheets = computed(() => {
    const d = this.data();
    return d ? Object.entries(d.sheets).map(([name, columns]) => ({ name, columns, rows: d.tables[name] ?? [] })) : [];
  });

  constructor() {
    // The tables follow the champion: a new version reloads them.
    effect(() => {
      this.store.champion();
      untracked(() => this.load());
    });
    // What the assistant may read and propose changes to while this pane is open.
    effect(() => {
      const d = this.data();
      this.pageContext.set('settings', d ? { control_id: d.control_id, version: d.version, tables: d.tables } : null);
    });
    inject(DestroyRef).onDestroy(() => this.pageContext.set('settings', null));
  }

  protected load(): void {
    this.state.set('loading');
    this.api.getReferenceTables<ReferenceTables>(this.store.controlId()).subscribe({
      next: (d) => {
        this.data.set(d);
        this.state.set('ready');
      },
      error: () => this.state.set('error'),
    });
  }

  protected onFile(event: Event): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    input.value = '';
    if (!file) return;
    this.importing.set(true);
    this.api.previewReferenceTables<ReferenceTablesPreview>(this.store.controlId(), { file }).subscribe({
      next: (p) => {
        this.importing.set(false);
        this.preview.set(p);
      },
      error: (e: HttpErrorResponse) => {
        this.importing.set(false);
        this.toast.error(errorDetail(e) ?? 'CONTROLS.SETTINGS.IMPORT_ERROR');
      },
    });
  }

  protected startEdit(sheet: string, columns: string[], row: ReferenceRow | null): void {
    this.preview.set(null);
    this.editing.set({ sheet, columns, original: row, values: Object.fromEntries(columns.map((c) => [c, row?.[c] ?? ''])) });
  }
  protected setCell(column: string, event: Event): void {
    const value = (event.target as HTMLInputElement | HTMLSelectElement).value;
    this.editing.update((e) => (e ? { ...e, values: { ...e.values, [column]: value } } : e));
  }
  /** The closed list of a column, plus the current value when the workbook used another spelling. */
  protected choices(column: string, current: string): string[] | null {
    const list = CHOICES[column];
    return list ? (list.includes(current) ? list : [...list, current]) : null;
  }
  protected submitEdit(): void {
    const e = this.editing();
    if (!e) return;
    const operation = rowOperation(e.sheet, e.columns, e.original, e.values);
    if (operation) this.propose(operation);
    else this.toast.error('CONTROLS.SETTINGS.NO_CHANGE');
  }
  protected toggleActive(sheet: string, columns: string[], row: ReferenceRow): void {
    const op = row[ACTIVE_COLUMN] === 'False' ? 'activate' : 'deactivate';
    this.propose({ sheet, op, match: matchOf(columns, row) });
  }
  /** Same preview and confirmation as a workbook import. */
  private propose(operation: ReferenceOperation): void {
    this.importing.set(true);
    this.api.previewReferenceTables<ReferenceTablesPreview>(this.store.controlId(), { operations: [operation] }).subscribe({
      next: (p) => {
        this.importing.set(false);
        this.editing.set(null);
        this.preview.set(p);
      },
      error: (e: HttpErrorResponse) => {
        this.importing.set(false);
        this.toast.error(errorDetail(e) ?? 'CONTROLS.SETTINGS.IMPORT_ERROR');
      },
    });
  }

  protected onSaved(res: ControlVersionResponse): void {
    this.preview.set(null);
    this.toast.success(res.is_champion ? 'CONTROLS.RULES.VERSION_CHAMPION' : 'CONTROLS.RULES.VERSION_CREATED', {
      version: res.version,
    });
    this.store.refreshControl();
    this.load();
  }
}
