import { ChangeDetectionStrategy, Component, DestroyRef, effect, inject, input, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { Subscription } from 'rxjs';
import { Api } from '../../../core/api';
import { humanize } from '../../../core/format';
import { HistoryEvent, HistoryResponse } from '../../../core/models';
import { EmptyStateComponent } from '../../../shared/empty-state.component';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { SpinnerComponent } from '../../../shared/spinner.component';

const RESULT_CHIP: Record<string, string> = {
  succeeded: 'chip-ok',
  completed: 'chip-ok',
  failed: 'chip-ko',
  interrupted: 'chip-warn',
  submitted: 'chip-info',
};

/** Durable business journal of one control, newest first, cursor-paginated ("Load more"). */
@Component({
  selector: 'hermes-control-history',
  imports: [TranslatePipe, RouterLink, IconComponent, EmptyStateComponent, SpinnerComponent, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card flush">
      <header class="card-head pad">
        <div>
          <h2>{{ 'PLANNING.HISTORY.TITLE' | translate }}</h2>
          <p class="sub">{{ 'PLANNING.HISTORY.SUB' | translate }}</p>
        </div>
      </header>

      @if (coverage(); as c) {
        <p class="panel-warn coverage" role="note">
          <hermes-icon name="alert-triangle" [size]="14" />
          <span>
            {{ 'PLANNING.HISTORY.COVERAGE' | translate }}
            @if (c.start) {
              {{ 'PLANNING.HISTORY.COVERAGE_SINCE' | translate: { date: (c.start | hDateTime) } }}
            }
          </span>
        </p>
      }

      @if (loading()) {
        <app-spinner [overlay]="true" />
      } @else if (error()) {
        <div class="pad">
          <p class="panel-error" role="alert">{{ 'COMMON.LOAD_ERROR' | translate }}</p>
          <button type="button" class="btn btn-sm retry" (click)="reload()">{{ 'COMMON.RETRY' | translate }}</button>
        </div>
      } @else if (!events().length) {
        <hermes-empty-state icon="history" message="PLANNING.HISTORY.EMPTY" />
      } @else {
        <div class="table-wrap">
          <table class="table">
            <thead>
              <tr>
                <th scope="col">{{ 'PLANNING.HISTORY.COL.DATE' | translate }}</th>
                <th scope="col">{{ 'PLANNING.HISTORY.COL.ACTION' | translate }}</th>
                <th scope="col">{{ 'PLANNING.HISTORY.COL.AUTHOR' | translate }}</th>
                <th scope="col">{{ 'PLANNING.HISTORY.COL.ORIGIN' | translate }}</th>
                <th scope="col">{{ 'PLANNING.HISTORY.COL.RESULT' | translate }}</th>
                <th scope="col">{{ 'PLANNING.HISTORY.COL.DESCRIPTION' | translate }}</th>
                <th scope="col">{{ 'PLANNING.HISTORY.COL.RUN' | translate }}</th>
              </tr>
            </thead>
            <tbody>
              @for (e of events(); track e.event_id) {
                <tr>
                  <td class="mono nowrap">{{ e.occurred_at | hDateTime }}</td>
                  <td><span class="chip chip-violet">{{ action(e.action_type) }}</span></td>
                  <td class="truncate author" [title]="e.author">{{ e.author }}</td>
                  <td>
                    <span class="origin">
                      <hermes-icon [name]="e.origin === 'user' ? 'user' : 'settings'" [size]="13" />
                      {{ 'PLANNING.HISTORY.ORIGIN.' + e.origin | translate }}
                    </span>
                  </td>
                  <td><span class="chip {{ resultChip(e.result) }}">{{ result(e.result) }}</span></td>
                  <td class="desc">
                    {{ e.description }}
                    @if (e.control_version) {
                      <span class="chip mono">{{ e.control_version }}</span>
                    }
                  </td>
                  <td>
                    @if (e.run_id) {
                      <a class="mono" [routerLink]="['/executions', e.run_id]" [title]="e.run_id">{{ e.run_id.slice(0, 10) }}…</a>
                    } @else {
                      <span class="muted">—</span>
                    }
                  </td>
                </tr>
              }
            </tbody>
          </table>
        </div>
        <footer class="foot">
          @if (moreError()) {
            <span class="field-error" role="alert">{{ 'COMMON.LOAD_ERROR' | translate }}</span>
          }
          @if (cursor()) {
            <button type="button" class="btn btn-sm" [disabled]="loadingMore()" (click)="loadMore()">
              @if (loadingMore()) {
                <app-spinner [size]="14" />
              }
              {{ 'PLANNING.HISTORY.LOAD_MORE' | translate }}
            </button>
          } @else {
            <span class="muted small">{{ 'PLANNING.HISTORY.END' | translate }}</span>
          }
        </footer>
      }
    </section>
  `,
  styles: `
    .pad {
      padding: var(--space-5) var(--space-5) 0;
    }
    .card-head.pad {
      margin-bottom: var(--space-3);
    }
    .coverage {
      display: flex;
      align-items: flex-start;
      gap: 8px;
      margin: 0 var(--space-5) var(--space-3);
    }
    .retry {
      margin: var(--space-3) 0 var(--space-5);
    }
    .table td {
      padding: 8px 12px;
    }
    .author {
      max-width: 200px;
    }
    .desc {
      min-width: 220px;
    }
    .origin {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      color: var(--body);
      font-size: var(--text-xs);
    }
    .foot {
      display: flex;
      align-items: center;
      justify-content: center;
      gap: var(--space-3);
      padding: var(--space-3);
      border-top: 1px solid var(--border);
    }
  `,
})
export class ControlHistory {
  readonly controlId = input.required<string>();

  private readonly api = inject(Api);
  private readonly translate = inject(TranslateService);
  protected readonly events = signal<HistoryEvent[]>([]);
  protected readonly cursor = signal<string | null>(null);
  protected readonly coverage = signal<{ start: string | null } | null>(null);
  protected readonly loading = signal(true);
  protected readonly loadingMore = signal(false);
  protected readonly error = signal(false);
  protected readonly moreError = signal(false);
  private sub?: Subscription;

  constructor() {
    effect(() => {
      const id = this.controlId();
      untracked(() => this.fetch(id, null));
    });
    inject(DestroyRef).onDestroy(() => this.sub?.unsubscribe());
  }

  protected action(type: string): string {
    return this.tr(`PLANNING.HISTORY.ACTIONS.${type}`, humanize(type));
  }
  protected result(value: string): string {
    return this.tr(`PLANNING.HISTORY.RESULTS.${value}`, humanize(value));
  }
  protected resultChip(value: string): string {
    return RESULT_CHIP[value] ?? '';
  }
  private tr(key: string, fallback: string): string {
    const text = this.translate.instant(key) as string;
    return text && text !== key ? text : fallback;
  }

  protected reload(): void {
    this.fetch(this.controlId(), null);
  }
  protected loadMore(): void {
    this.fetch(this.controlId(), this.cursor());
  }

  private fetch(id: string, cursor: string | null): void {
    this.sub?.unsubscribe();
    const first = cursor === null;
    if (first) {
      this.loading.set(true);
      this.error.set(false);
      this.events.set([]);
    } else this.loadingMore.set(true);
    this.moreError.set(false);
    this.sub = this.api.getHistory(id, cursor).subscribe({
      next: (res: HistoryResponse) => {
        this.events.update((list) => (first ? res.events : [...list, ...res.events]));
        this.cursor.set(res.next_cursor ?? null);
        this.coverage.set(res.coverage_warning ? { start: res.coverage_start ?? null } : null);
        this.loading.set(false);
        this.loadingMore.set(false);
      },
      error: () => {
        this.loading.set(false);
        this.loadingMore.set(false);
        (first ? this.error : this.moreError).set(true);
      },
    });
  }
}
