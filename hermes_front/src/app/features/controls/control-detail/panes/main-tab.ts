import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, ElementRef, computed, effect, inject, input, signal, viewChild } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { Api } from '../../../../core/api';
import { ToastService } from '../../../../core/toast.service';
import { FORMAT_PIPES } from '../../../../shared/format.pipes';
import { IconComponent } from '../../../../shared/icon.component';
import { ExecutionsList } from '../../../executions/executions-list/executions-list';
import { ControlDetailStore } from '../control-detail.store';
import { errorDetail } from './pane-utils';

const FREQUENCIES = new Set(['monthly', 'quarterly', 'semi-annual', 'annual']);
const text = (v: unknown): string | null => (typeof v === 'string' && v.trim() ? v : null);

@Component({
  selector: 'hermes-control-main-tab',
  imports: [TranslatePipe, IconComponent, ExecutionsList, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './main-tab.html',
  styleUrl: './panes.scss',
})
export class MainTab {
  readonly focusControlSpace = input(false);

  protected readonly store = inject(ControlDetailStore);
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);
  private readonly space = viewChild<ElementRef<HTMLElement>>('space');

  protected readonly meta = computed(() => {
    const c = this.store.control()!;
    return {
      id: c.control_id,
      category: text(c['category']) ?? c.section_code ?? c.planning?.category ?? null,
      manager: c.manager ?? null,
      owner: text(c['owner']),
      createdAt: text(c['created_at']),
      description: text(c['description']),
      frequency: c.periodicity ?? null,
    };
  });
  protected readonly frequencyKey = computed(() => {
    const f = this.meta().frequency;
    return f && FREQUENCIES.has(f) ? `CONTROLS.FREQUENCY.${f.toUpperCase().replace('-', '_')}` : null;
  });
  protected readonly deadline = computed(() => this.store.control()?.planning?.end_date ?? null);

  protected readonly editing = signal(false);
  protected readonly draft = signal('');
  protected readonly saving = signal(false);
  protected readonly saveError = signal<string | null>(null);

  constructor() {
    effect(() => {
      if (this.focusControlSpace()) this.space()?.nativeElement.scrollIntoView({ block: 'start' });
    });
  }

  protected edit(): void {
    this.draft.set(this.deadline()?.slice(0, 10) ?? '');
    this.saveError.set(null);
    this.editing.set(true);
  }

  protected save(): void {
    const c = this.store.control()!;
    const planning = c.planning ?? { steps: [] };
    this.saving.set(true);
    this.saveError.set(null);
    this.api
      .updatePlanning(c.control_id, {
        planning: { ...planning, steps: planning.steps ?? [], end_date: this.draft() || null },
        make_champion: true,
      })
      .subscribe({
        next: (res) => {
          this.saving.set(false);
          this.editing.set(false);
          this.toast.success('CONTROLS.MAIN.DEADLINE_SAVED', { version: res.version });
          this.store.refreshControl();
        },
        error: (e: HttpErrorResponse) => {
          this.saving.set(false);
          this.saveError.set(errorDetail(e) ?? 'COMMON.SAVE_ERROR');
        },
      });
  }
}
