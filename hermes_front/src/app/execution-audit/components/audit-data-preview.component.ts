import { ChangeDetectionStrategy, Component, computed, inject, input, linkedSignal, signal } from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { IconComponent } from '../../shared/icon.component';
import { SpinnerComponent } from '../../shared/spinner.component';
import { httpErrorDetail } from '../audit-utils';
import { AuditStage, ParquetStages } from '../models/audit.model';
import { AuditApiService } from '../services/audit-api.service';

export const PREVIEW_PAGE_SIZE = 100;
const STAGES: AuditStage[] = ['processed', 'transformed', 'raw'];

@Component({
  selector: 'app-audit-data-preview',
  imports: [TranslatePipe, IconComponent, SpinnerComponent, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card">
      <header class="card-head">
        <div>
          <h2>{{ 'AUDIT.PREVIEW.TITLE' | translate }}</h2>
          <p class="sub">{{ 'AUDIT.PREVIEW.SUB' | translate }}</p>
        </div>
      </header>

      <div class="toolbar">
        <div class="tabs" role="tablist">
          @for (s of stageList; track s) {
            <button
              type="button"
              role="tab"
              class="tab"
              [class.active]="stage() === s"
              [attr.aria-selected]="stage() === s"
              [disabled]="!available(s)"
              [title]="available(s) ? '' : ('AUDIT.PREVIEW.PURGED' | translate)"
              (click)="selectStage(s)"
            >
              {{ 'AUDIT.PREVIEW.STAGE_' + s.toUpperCase() | translate }}
            </button>
          }
        </div>
        @if (stage() === 'raw') {
          <div class="field source">
            <label for="audit-preview-source">{{ 'AUDIT.PREVIEW.SOURCE' | translate }}</label>
            <select id="audit-preview-source" class="input" [value]="source()" (change)="selectSource($any($event.target).value)">
              @for (s of sources(); track s) {
                <option [value]="s">{{ s | formatSource }}</option>
              }
            </select>
          </div>
        }
      </div>

      @if (!stage()) {
        <p class="panel-warn">{{ 'AUDIT.PREVIEW.NONE_AVAILABLE' | translate }}</p>
      } @else if (data.error()) {
        <div class="panel-error row" role="alert">
          <span>{{ errorText() || ('AUDIT.PREVIEW.LOAD_ERROR' | translate) }}</span>
          <span class="spacer"></span>
          <button type="button" class="btn btn-sm" (click)="data.reload()">{{ 'COMMON.RETRY' | translate }}</button>
        </div>
      } @else if (data.isLoading() && !data.hasValue()) {
        <app-spinner [overlay]="true" />
      } @else if (data.hasValue()) {
        @let page = data.value();
        @if (page.rows.length) {
          <div class="table-wrap grid" [class.dim]="data.isLoading()">
            <table class="table">
              <thead>
                <tr>
                  <th scope="col" class="num">#</th>
                  @for (c of page.columns; track c) {
                    <th scope="col" [class.tech]="c.startsWith('_')">{{ c }}</th>
                  }
                </tr>
              </thead>
              <tbody>
                @for (r of page.rows; track $index) {
                  <tr>
                    <td class="num mono muted">{{ page.offset + $index + 1 }}</td>
                    @for (c of page.columns; track c) {
                      <td [class.mono]="c.startsWith('_')" class="cell">{{ r[c] | formatCell }}</td>
                    }
                  </tr>
                }
              </tbody>
            </table>
          </div>
          <footer class="pager">
            <span class="muted small">
              {{ 'AUDIT.PREVIEW.RANGE' | translate: { from: (page.offset + 1 | hNumber), to: (page.offset + page.rows.length | hNumber), total: (page.total_rows | hNumber) } }}
            </span>
            <span class="spacer"></span>
            <button type="button" class="btn btn-sm" [disabled]="offset() === 0 || data.isLoading()" (click)="go(-1)">
              <hermes-icon name="chevron-left" [size]="14" />{{ 'COMMON.PREVIOUS' | translate }}
            </button>
            <span class="small">{{ 'COMMON.PAGE_OF' | translate: { page: pageIndex() + 1, total: pageCount() } }}</span>
            <button
              type="button"
              class="btn btn-sm"
              [disabled]="offset() + pageSize >= page.total_rows || data.isLoading()"
              (click)="go(1)"
            >
              {{ 'COMMON.NEXT' | translate }}<hermes-icon name="chevron-right" [size]="14" />
            </button>
          </footer>
        } @else {
          <p class="empty">{{ 'AUDIT.PREVIEW.EMPTY' | translate }}</p>
        }
      }
    </section>
  `,
  styleUrl: './audit-panel.scss',
  styles: `
    .toolbar {
      display: flex;
      align-items: flex-end;
      justify-content: space-between;
      gap: var(--space-4);
      flex-wrap: wrap;
      margin-bottom: var(--space-4);
    }
    .tabs {
      flex: 1;
    }
    .tab:disabled {
      opacity: 0.45;
      cursor: not-allowed;
    }
    .source {
      width: 260px;
    }
    .grid {
      max-height: 520px;
      overflow: auto;
      border: 1px solid var(--border);
      border-radius: var(--radius);
      transition: opacity var(--d-fast);
    }
    .grid.dim {
      opacity: 0.55;
    }
    .grid thead th {
      position: sticky;
      top: 0;
      z-index: 1;
      text-transform: none;
      letter-spacing: 0;
      font-family: var(--font-mono);
    }
    th.tech {
      color: var(--violet-700);
    }
    .table td,
    .table th {
      padding: 7px 10px;
    }
    .cell {
      max-width: 280px;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      font-size: var(--text-xs);
    }
    .pager {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      margin-top: var(--space-3);
    }
  `,
})
export class AuditDataPreviewComponent {
  private readonly api = inject(AuditApiService);

  readonly runId = input.required<string>();
  readonly parquetStages = input.required<ParquetStages>();
  readonly sources = input<string[]>([]);

  protected readonly stageList = STAGES;
  protected readonly pageSize = PREVIEW_PAGE_SIZE;

  protected available(stage: AuditStage): boolean {
    const p = this.parquetStages();
    return stage === 'raw' ? p.ingested && this.sources().length > 0 : p[stage];
  }

  /** First available stage, processed first; null when everything was purged. */
  protected readonly stage = linkedSignal<AuditStage | null>(() => STAGES.find((s) => this.available(s)) ?? null);
  protected readonly source = linkedSignal(() => this.sources()[0] ?? '');
  protected readonly offset = signal(0);

  protected readonly data = rxResource({
    params: () => {
      const stage = this.stage();
      if (!stage) return undefined;
      return { runId: this.runId(), stage, source: stage === 'raw' ? this.source() : null, offset: this.offset() };
    },
    stream: ({ params }) =>
      this.api.getAuditData$(params.runId, params.stage, {
        source: params.source,
        limit: PREVIEW_PAGE_SIZE,
        offset: params.offset,
      }),
  });

  protected readonly errorText = computed(() => httpErrorDetail(this.data.error()));
  protected readonly pageIndex = computed(() => Math.floor(this.offset() / PREVIEW_PAGE_SIZE));
  protected readonly pageCount = computed(() =>
    Math.max(1, Math.ceil((this.data.hasValue() ? this.data.value().total_rows : 0) / PREVIEW_PAGE_SIZE)),
  );

  protected selectStage(stage: AuditStage): void {
    this.stage.set(stage);
    this.offset.set(0);
  }

  protected selectSource(source: string): void {
    this.source.set(source);
    this.offset.set(0);
  }

  protected go(delta: number): void {
    this.offset.update((o) => Math.max(0, o + delta * PREVIEW_PAGE_SIZE));
  }
}
