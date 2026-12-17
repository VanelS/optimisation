import { ChangeDetectionStrategy, Component, computed, inject, input, output, signal } from '@angular/core';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { IconComponent } from '../../../shared/icon.component';
import { ExplorerColumn, GroupView, Overrides, columnLabel, groupsOf, isVisible, setVisibility } from './explorer.model';

interface PickerGroup extends GroupView {
  matches: ExplorerColumn[];
}

/** Which columns the table shows, group by group; the choice is remembered per control. */
@Component({
  selector: 'hermes-column-picker',
  imports: [TranslatePipe, IconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './column-picker.html',
  styleUrl: './column-picker.scss',
})
export class ColumnPicker {
  private readonly translate = inject(TranslateService);

  readonly columns = input.required<ExplorerColumn[]>();
  readonly overrides = input.required<Overrides>();
  /** Always shown: it anchors each row. */
  readonly pinned = input<string | null>(null);
  readonly changed = output<Overrides>();

  protected readonly search = signal('');
  protected readonly groups = computed<PickerGroup[]>(() => {
    const q = this.search().trim().toLocaleLowerCase();
    return groupsOf(this.columns(), this.overrides())
      .map((g) => ({
        ...g,
        matches: q
          ? g.columns.filter((c) => `${c.name} ${this.label(c.name)}`.toLocaleLowerCase().includes(q))
          : g.columns,
      }))
      .filter((g) => g.matches.length > 0);
  });
  protected readonly shownCount = computed(
    () => this.columns().filter((c) => isVisible(c, this.overrides()) || c.name === this.pinned()).length,
  );
  protected readonly hasChoices = computed(() => Object.keys(this.overrides()).length > 0);

  protected label(name: string): string {
    return columnLabel(name, (key) => this.translate.instant(key) as string);
  }

  protected visible(c: ExplorerColumn): boolean {
    return isVisible(c, this.overrides()) || c.name === this.pinned();
  }

  protected toggleColumn(c: ExplorerColumn): void {
    if (c.name === this.pinned()) return;
    this.changed.emit(setVisibility(this.overrides(), [c], !isVisible(c, this.overrides())));
  }

  protected toggleGroup(g: PickerGroup): void {
    const cols = g.matches.filter((c) => c.name !== this.pinned());
    const show = !cols.every((c) => isVisible(c, this.overrides()));
    this.changed.emit(setVisibility(this.overrides(), cols, show));
  }

  protected groupState(g: PickerGroup): 'all' | 'some' | 'none' {
    const on = g.matches.filter((c) => this.visible(c)).length;
    return on === 0 ? 'none' : on === g.matches.length ? 'all' : 'some';
  }

  protected reset(): void {
    this.changed.emit({});
  }
}
