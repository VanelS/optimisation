import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  signal,
  untracked,
} from '@angular/core';
import { RouterLink } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { Subscription } from 'rxjs';
import { Api } from '../../../core/api';
import { humanize } from '../../../core/format';
import { HistoryEvent, HistoryResponse } from '../../../core/models';
import { EmptyStateComponent } from '../../../shared/empty-state.component';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { ReferenceChange, changeSides } from '../../../shared/reference-tables/reference-tables.models';
import { SpinnerComponent } from '../../../shared/spinner.component';

const RESULT_CHIP: Record<string, string> = {
  succeeded: 'chip-ok',
  completed: 'chip-ok',
  failed: 'chip-ko',
  interrupted: 'chip-warn',
  submitted: 'chip-info',
};

/** What the journal can be narrowed to: changes made by hand and decisions, apart from the rule versions. */
const KINDS: Record<string, string> = {
  settings: 'reference_tables_updated',
  decisions: 'disposition_created,disposition_revoked',
  versions:
    'version_created,version_deleted,champion_changed,rules_updated,control_created,planning_updated,' +
    'categorization_rules_imported,categorization_rule_saved,categorization_rules_toggled,categorization_rule_deleted',
};
const CHANGES_SHOWN = 30;

interface EventDetail {
  reason: string;
  changes: (Omit<ReferenceChange, 'before' | 'after'> & { before: string; after: string })[];
  moreChanges: number;
  decision: { section: string; rule: string; judgment: string; category: string } | null;
}

/** The before/after rows of a settings change, or the decision taken on a row, with its reason. */
export function eventDetail(e: HistoryEvent): EventDetail | null {
  const m = (e.metadata ?? {}) as Record<string, unknown>;
  const text = (key: string) => (typeof m[key] === 'string' ? (m[key] as string) : '');
  const all = Array.isArray(m['changes']) ? (m['changes'] as ReferenceChange[]) : [];
  const decision = text('judgment')
    ? { section: text('identity_key'), rule: text('rule_name'), judgment: text('judgment'), category: text('reason_category') }
    : null;
  if (!all.length && !decision && !text('reason')) return null;
  return {
    reason: text('reason'),
    changes: all.slice(0, CHANGES_SHOWN).map((c) => ({ ...c, ...changeSides(c) })),
    moreChanges: Math.max(0, all.length - CHANGES_SHOWN),
    decision,
  };
}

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
        <div class="filters">
          <label class="field">
            <span>{{ 'PLANNING.HISTORY.FILTER_SECTION' | translate }}</span>
            <input
              class="input"
              type="search"
              maxlength="100"
              [value]="section()"
              [placeholder]="'PLANNING.HISTORY.FILTER_SECTION_HINT' | translate"
              (change)="section.set($any($event.target).value.trim())"
              (search)="section.set($any($event.target).value.trim())"
            />
          </label>
          <label class="field">
            <span>{{ 'PLANNING.HISTORY.FILTER_KIND' | translate }}</span>
            <select class="input" [value]="kind()" (change)="kind.set($any($event.target).value)">
              <option value="">{{ 'PLANNING.HISTORY.KIND.all' | translate }}</option>
              @for (k of kinds; track k) {
                <option [value]="k" [selected]="k === kind()">{{ 'PLANNING.HISTORY.KIND.' + k | translate }}</option>
              }
            </select>
          </label>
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
        <hermes-empty-state
          icon="history"
          [message]="section() || kind() ? 'PLANNING.HISTORY.EMPTY_FILTERED' : 'PLANNING.HISTORY.EMPTY'"
        />
      } @else {
        <div class="table-wrap">
          <table class="table">
            <thead>
              <tr>
                <th scope="col"><span class="sr-only">{{ 'PLANNING.HISTORY.DETAIL' | translate }}</span></th>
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
              @for (row of rows(); track row.e.event_id) {
                @let e = row.e;
                @let d = row.detail;
                @let open = expanded().has(e.event_id);
                <tr>
                  <td>
                    @if (d) {
                      <button
                        type="button"
                        class="btn btn-sm btn-icon btn-ghost"
                        [attr.aria-expanded]="open"
                        [attr.aria-label]="'PLANNING.HISTORY.DETAIL' | translate"
                        (click)="toggle(e.event_id)"
                      >
                        <hermes-icon [name]="open ? 'chevron-down' : 'chevron-right'" [size]="14" />
                      </button>
                    }
                  </td>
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
                @if (d && open) {
                  <tr class="detail-row">
                    <td colspan="8">
                      <div class="detail">
                        @if (d.decision; as dec) {
                          <p>
                            <span class="k">{{ 'PLANNING.HISTORY.DECISION' | translate }}</span>
                            <span class="mono">{{ dec.section }}</span>
                            <span class="muted">{{ dec.rule }}</span>
                            <span class="chip chip-violet">{{ 'DISPOSITION.J_' + dec.judgment.toUpperCase() | translate }}</span>
                            @if (dec.category) {
                              <span class="chip">{{ 'DISPOSITION.CAT.' + dec.category | translate }}</span>
                            }
                          </p>
                        }
                        <p>
                          <span class="k">{{ 'PLANNING.HISTORY.REASON' | translate }}</span>
                          @if (d.reason) {
                            {{ d.reason }}
                          } @else {
                            <span class="muted">{{ 'PLANNING.HISTORY.NO_REASON' | translate }}</span>
                          }
                        </p>
                        @if (d.changes.length) {
                          <table class="table changes">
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
                              @for (c of d.changes; track $index) {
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
                          @if (d.moreChanges) {
                            <p class="muted small">{{ 'CONTROLS.SETTINGS.MORE' | translate: { n: d.moreChanges } }}</p>
                          }
                        }
                      </div>
                    </td>
                  </tr>
                }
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
    .filters .input {
      height: 32px;
      width: 200px;
    }
    .detail-row > td {
      background: var(--surface-2, rgba(0, 0, 0, 0.02));
      white-space: normal;
    }
    .detail {
      display: flex;
      flex-direction: column;
      gap: var(--space-2);
      padding: var(--space-2) var(--space-4);
    }
    .detail p {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
      margin: 0;
    }
    .detail .k {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .changes {
      font-size: var(--text-xs);
    }
    .changes td {
      vertical-align: top;
      white-space: normal;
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
  protected readonly rows = computed(() => this.events().map((e) => ({ e, detail: eventDetail(e) })));
  protected readonly expanded = signal<ReadonlySet<string>>(new Set());
  protected readonly kinds = Object.keys(KINDS);
  /** Section code and kind of event the journal is narrowed to ('' = no filter). */
  protected readonly section = signal('');
  protected readonly kind = signal('');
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
      this.section();
      this.kind();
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

  protected toggle(id: string): void {
    this.expanded.update((set) => {
      const next = new Set(set);
      if (!next.delete(id)) next.add(id);
      return next;
    });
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
    const filters = { section: this.section() || undefined, actions: KINDS[this.kind()] };
    this.sub = this.api.getHistory(id, cursor, filters).subscribe({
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
