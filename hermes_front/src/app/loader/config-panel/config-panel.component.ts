import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { ToastService } from '../../core/toast.service';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { IconComponent } from '../../shared/icon.component';
import { DatasetColumnType, PendingDataset } from '../models/sources.model';
import { DatasetStoreService } from '../services/dataset-store.service';
import { FilenamePatternService } from '../services/filename-pattern.service';
import { SourceSelectionService } from '../services/source-selection.service';

const PREVIEW_ROWS = 6;

/** Preview + column mapping of the pending dataset, then validation into the rail. */
@Component({
  selector: 'app-config-panel',
  imports: [TranslatePipe, IconComponent, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './config-panel.component.html',
  styleUrl: './config-panel.component.scss',
})
export class ConfigPanelComponent {
  protected readonly store = inject(DatasetStoreService);
  private readonly sources = inject(SourceSelectionService);
  private readonly patterns = inject(FilenamePatternService);
  private readonly toast = inject(ToastService);

  protected readonly error = signal<string | null>(null);
  protected readonly p = computed(() => this.store.pending());
  protected readonly preview = computed(() => this.p()?.rows.slice(0, PREVIEW_ROWS) ?? []);
  protected readonly patternMatches = computed(() => {
    const p = this.p();
    return !!p && this.patterns.matches(p.filenamePattern, p.fileName);
  });

  protected patch(patch: Partial<PendingDataset>): void {
    this.error.set(null);
    this.store.patchPending(patch);
  }

  protected setTarget(source: string, target: string): void {
    const p = this.p();
    if (p) this.patch({ mapping: { ...p.mapping, [source]: target } });
  }

  protected setType(index: number, type: string): void {
    const p = this.p();
    if (p) this.patch({ cols: p.cols.map((c, i) => (i === index ? { ...c, type: type as DatasetColumnType } : c)) });
  }

  protected validate(): void {
    const p = this.p();
    if (!p) return;
    if (p.saveAsReusable && !p.filenamePattern.trim()) {
      this.error.set('LOADER.CONFIG.ERR_PATTERN_REQUIRED');
      return;
    }
    const { dataset, error } = this.store.commit();
    if (error) {
      this.error.set(error);
      return;
    }
    if (!dataset) return;
    this.toast.success('LOADER.CONFIG.VALIDATED', { name: dataset.name });
    if (p.saveAsReusable) {
      this.sources.saveDescriptor(dataset.id, {
        name: dataset.name,
        source: dataset.kind,
        filename_pattern: p.filenamePattern.trim(),
        sheet_name: dataset.sheet,
        cell_range: dataset.range,
        sql: dataset.sql,
        cols: dataset.cols,
        mapping: dataset.mapping,
      });
    }
  }
}
