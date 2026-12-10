import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { EmptyStateComponent } from '../../shared/empty-state.component';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { IconComponent } from '../../shared/icon.component';
import { SpinnerComponent } from '../../shared/spinner.component';
import { ConfigPanelComponent } from '../config-panel/config-panel.component';
import { DatasetRailComponent } from '../dataset-rail/dataset-rail.component';
import { ExcelGridComponent } from '../excel-grid/excel-grid.component';
import { CellRange, SourceKind } from '../models/sources.model';
import { DatasetStoreService } from '../services/dataset-store.service';
import { RangeService } from '../services/range.service';
import { SchemaTreeComponent } from '../schema-tree/schema-tree.component';
import { SourceSelectionService } from '../services/source-selection.service';

const RESULT_ROWS = 200;

/** Data loader: demo / Excel / SQLite sources → range or query → validated datasets (rail). */
@Component({
  selector: 'app-loader-page',
  imports: [
    TranslatePipe,
    IconComponent,
    SpinnerComponent,
    EmptyStateComponent,
    ExcelGridComponent,
    SchemaTreeComponent,
    ConfigPanelComponent,
    DatasetRailComponent,
    ...FORMAT_PIPES,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './loader-page.component.html',
  styleUrl: './loader-page.component.scss',
})
export class LoaderPageComponent {
  /** True inside the wizard: the wizard already shows the page title. */
  readonly embedded = input(false);

  protected readonly store = inject(DatasetStoreService);
  protected readonly sources = inject(SourceSelectionService);
  private readonly ranges = inject(RangeService);

  protected readonly kinds: readonly { kind: SourceKind; label: string; icon: 'sparkles' | 'file-sheet' | 'database' }[] = [
    { kind: 'demo', label: 'LOADER.SOURCE.DEMO', icon: 'sparkles' },
    { kind: 'excel', label: 'LOADER.SOURCE.EXCEL', icon: 'file-sheet' },
    { kind: 'sqlite', label: 'LOADER.SOURCE.SQLITE', icon: 'database' },
  ];
  protected readonly dragOver = signal<'excel' | 'sqlite' | null>(null);
  protected readonly rangeDraft = signal<string | null>(null);
  protected readonly selectionText = computed(() => {
    const s = this.store.selection();
    return s ? this.ranges.formatRange(s) : '';
  });
  /** A dataset needs a header row and at least one data row. */
  protected readonly canBuildExcel = computed(() => {
    const s = this.store.selection();
    return !!s && s.r1 > s.r0;
  });
  protected readonly resultRows = computed(() => this.store.queryResult()?.lignes.slice(0, RESULT_ROWS) ?? []);
  protected readonly resultLimit = RESULT_ROWS;

  constructor() {
    this.sources.init();
  }

  protected retry(): void {
    const id = this.sources.activeWorkbookId();
    if (this.store.source() === 'demo') this.sources.loadDemo();
    else if (id) this.sources.openWorkbook(id);
  }

  protected setSelection(range: CellRange | null): void {
    this.store.selection.set(range);
  }

  /** Typed range ('B4:H20'), applied on Enter/blur; invalid text is flagged and not applied. */
  protected applyRangeText(text: string): void {
    const t = text.trim();
    if (!t) {
      this.rangeDraft.set(null);
      return;
    }
    const r = this.ranges.parseRange(t);
    this.rangeDraft.set(r ? null : t);
    if (r) this.store.selection.set(r);
  }

  protected onFiles(kind: 'excel' | 'sqlite', list: FileList | null, input?: HTMLInputElement): void {
    this.dragOver.set(null);
    const files = list ? Array.from(list) : [];
    if (kind === 'excel') this.sources.uploadWorkbooks(files);
    else if (files[0]) this.sources.uploadDatabase(files[0]);
    if (input) input.value = '';
  }

  protected onDrop(kind: 'excel' | 'sqlite', e: DragEvent): void {
    e.preventDefault();
    this.onFiles(kind, e.dataTransfer?.files ?? null);
  }

  protected insertIntoSql(editor: HTMLTextAreaElement, text: string): void {
    editor.focus();
    const { selectionStart: start, selectionEnd: end, value } = editor;
    // Keep the name from gluing onto its neighbours ("FROM ecritures", "e.compte" stay valid).
    const before = start > 0 && !/[\s(,.]/.test(value[start - 1]) ? ' ' : '';
    const after = end < value.length && !/[\s),.;]/.test(value[end]) ? ' ' : '';
    editor.setRangeText(before + text + after, start, end, 'end');
    this.store.sql.set(editor.value);
  }

  protected onSqlKey(e: KeyboardEvent): void {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
      e.preventDefault();
      this.sources.runQuery();
    }
  }
}
