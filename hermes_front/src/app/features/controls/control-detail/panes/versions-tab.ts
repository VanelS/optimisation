import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, computed, effect, inject, signal, untracked } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { Observable, forkJoin } from 'rxjs';
import { Api } from '../../../../core/api';
import { DiffLine, diffLines, isDiffFallback } from '../../../../core/diff';
import { ControlVersionResponse } from '../../../../core/models';
import { ToastService } from '../../../../core/toast.service';
import { IconComponent } from '../../../../shared/icon.component';
import { RuleSuggestionChat } from '../../../../shared/rule-suggestion-chat/rule-suggestion-chat';
import { SpinnerComponent } from '../../../../shared/spinner.component';
import { ConfirmDialogComponent } from '../confirm-dialog';
import { ControlDetailStore } from '../control-detail.store';
import { errorDetail } from './pane-utils';

interface PendingAction {
  kind: 'promote' | 'delete';
  version: string;
}

interface Comparison {
  before: string;
  after: string;
  lines: DiffLine[];
  added: number;
  removed: number;
  fallback: boolean;
}

const MARK = { same: '  ', add: '+ ', del: '- ' } as const;

@Component({
  selector: 'hermes-control-versions-tab',
  imports: [TranslatePipe, IconComponent, SpinnerComponent, ConfirmDialogComponent, RuleSuggestionChat],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './versions-tab.html',
  styleUrl: './panes.scss',
})
export class VersionsTab {
  protected readonly store = inject(ControlDetailStore);
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);

  protected readonly mark = MARK;
  protected readonly pending = signal<PendingAction | null>(null);
  protected readonly busy = signal(false);

  protected readonly before = signal('');
  protected readonly after = signal('');
  protected readonly comparing = signal(false);
  protected readonly compareError = signal(false);
  protected readonly comparison = signal<Comparison | null>(null);
  protected readonly suggesting = signal(false);

  /** Newest first, as people scan for the latest version. */
  protected readonly versions = computed(() => [...this.store.versions()].sort().reverse());
  protected readonly canCompare = computed(
    () => !!this.before() && !!this.after() && this.before() !== this.after() && !this.comparing(),
  );

  constructor() {
    // Default comparison: the version just before the champion → the champion.
    effect(() => {
      const list = [...this.store.versions()].sort();
      const champion = this.store.champion();
      untracked(() => {
        if (list.includes(this.before()) && list.includes(this.after())) return;
        const after = champion && list.includes(champion) ? champion : (list.at(-1) ?? '');
        const idx = list.indexOf(after);
        this.after.set(after);
        this.before.set(idx > 0 ? list[idx - 1] : (list.find((v) => v !== after) ?? ''));
      });
    });
  }

  protected compare(): void {
    const id = this.store.controlId();
    const [before, after] = [this.before(), this.after()];
    this.comparing.set(true);
    this.compareError.set(false);
    forkJoin([this.api.getVersion(id, before), this.api.getVersion(id, after)]).subscribe({
      next: ([a, b]) => {
        const [ta, tb] = [JSON.stringify(a, null, 2), JSON.stringify(b, null, 2)];
        const lines = diffLines(ta, tb);
        this.comparison.set({
          before,
          after,
          lines,
          added: lines.filter((l) => l.op === 'add').length,
          removed: lines.filter((l) => l.op === 'del').length,
          fallback: isDiffFallback(ta, tb),
        });
        this.comparing.set(false);
      },
      error: () => {
        this.comparing.set(false);
        this.compareError.set(true);
      },
    });
  }

  protected confirm(action: PendingAction): void {
    const id = this.store.controlId();
    this.busy.set(true);
    const request: Observable<unknown> =
      action.kind === 'promote' ? this.api.setChampion(id, action.version) : this.api.deleteVersion(id, action.version);
    request.subscribe({
      next: () => {
        this.busy.set(false);
        this.pending.set(null);
        this.toast.success(action.kind === 'promote' ? 'CONTROLS.VERSIONS.PROMOTED' : 'CONTROLS.VERSIONS.DELETED', {
          version: action.version,
        });
        if (this.comparison()?.before === action.version || this.comparison()?.after === action.version) {
          this.comparison.set(null);
        }
        this.store.refreshControl();
      },
      error: (e: HttpErrorResponse) => {
        this.busy.set(false);
        this.pending.set(null);
        this.toast.error(errorDetail(e) ?? 'CONTROLS.VERSIONS.ACTION_ERROR');
      },
    });
  }

  protected onVersionCreated(res: ControlVersionResponse): void {
    this.toast.success('CONTROLS.VERSIONS.CREATED', { version: res.version });
    this.store.refreshControl();
  }
}
