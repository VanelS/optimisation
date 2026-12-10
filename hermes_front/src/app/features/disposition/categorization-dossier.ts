import { ChangeDetectionStrategy, Component, computed, input, output, signal } from '@angular/core';
import { KeyValuePipe } from '@angular/common';
import { TranslatePipe } from '@ngx-translate/core';
import { JudgedRow } from '../../core/models';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { IconComponent } from '../../shared/icon.component';
import { SpinnerComponent } from '../../shared/spinner.component';
import { StatusBadgeComponent } from '../../shared/status-badge.component';
import { AuditEvidence } from './audit-evidence';
import { RowAuditDetail, buildDecisionView } from './decision-view';

type DossierTab = 'summary' | 'proofs' | 'technical';
const STAGE_TYPES = new Set(['regles', 'historique', 'ia', 'ml']);

/** Decision dossier of one row: summary, proofs (stage timeline + final proofs), technical. No HTTP. */
@Component({
  selector: 'app-categorization-dossier',
  imports: [TranslatePipe, KeyValuePipe, ...FORMAT_PIPES, IconComponent, SpinnerComponent, StatusBadgeComponent, AuditEvidence],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="tabs" role="tablist" [attr.aria-label]="'DISPOSITION.DOSSIER' | translate">
      @for (t of tabs; track t) {
        <button
          type="button"
          role="tab"
          class="tab"
          [class.active]="tab() === t"
          [attr.aria-selected]="tab() === t"
          (click)="tab.set(t)"
        >
          {{ 'DISPOSITION.TAB_' + t.toUpperCase() | translate }}
        </button>
      }
    </div>

    <div class="body" role="tabpanel">
      @if (loading()) {
        <app-spinner [overlay]="true" />
      } @else if (error()) {
        <div class="panel-error row" role="alert">
          <hermes-icon name="alert-circle" [size]="16" />
          <span>{{ error()! | translate }}</span>
          <span class="spacer"></span>
          <button type="button" class="btn btn-sm" (click)="reload.emit()">{{ 'COMMON.RETRY' | translate }}</button>
        </div>
      } @else {
        @switch (tab()) {
          @case ('summary') {
            @if (row(); as r) {
              <dl class="kv">
                <dt>{{ 'DISPOSITION.RULE' | translate }}</dt>
                <dd class="mono">{{ r.control_rule || '—' }}</dd>
                <dt>{{ 'DISPOSITION.STATUS' | translate }}</dt>
                <dd><hermes-status-badge [status]="r.control_status || 'pending'" /></dd>
                <dt>{{ 'DISPOSITION.DETAIL' | translate }}</dt>
                <dd>{{ r.control_detail || '—' }}</dd>
                @for (kv of r.identity | keyvalue; track kv.key) {
                  <dt>{{ kv.key | formatLabel }}</dt>
                  <dd class="mono">{{ kv.value | formatCell }}</dd>
                }
                <dt>{{ 'DISPOSITION.SOURCE' | translate }}</dt>
                <dd>
                  {{ r.source.name | formatSource }}
                  @if (r.source.sheet) {
                    · {{ r.source.sheet }}
                  }
                  @if (r.source.row) {
                    · {{ 'DISPOSITION.ROW_N' | translate: { n: r.source.row } }}
                  }
                </dd>
              </dl>
            }
            @if (view().traceAvailable) {
              <div class="finals">
                @for (f of view().finals; track f.dimension) {
                  <div class="final">
                    <span class="eyebrow">{{ 'DISPOSITION.DIM_' + f.dimension.toUpperCase() | translate }}</span>
                    <strong>{{ f.value ?? ('DISPOSITION.NOT_CATEGORIZED' | translate) }}</strong>
                    @if (f.origin) {
                      <span class="chip chip-violet mono">{{ f.origin }}</span>
                    }
                  </div>
                }
              </div>
              @if (view().status) {
                <p class="small muted">{{ 'DISPOSITION.RESULT_STATUS' | translate }} <span class="mono">{{ view().status }}</span></p>
              }
            } @else {
              <p class="small muted">{{ 'DISPOSITION.NO_TRACE' | translate }}</p>
            }
          }
          @case ('proofs') {
            @if (!view().traceAvailable) {
              <p class="small muted">{{ 'DISPOSITION.NO_TRACE' | translate }}</p>
            } @else {
              <h4 class="eyebrow">{{ 'DISPOSITION.STAGES' | translate }}</h4>
              <ol class="stages">
                @for (s of view().stages; track s.id) {
                  <li class="stage" [class.decisive]="s.decisive">
                    <div class="stage-head">
                      <span class="rank">{{ s.rank }}</span>
                      <strong>{{ stageLabel(s.type) | translate }}</strong>
                      <span class="mono small muted">{{ s.strategy }}</span>
                      @if (s.decisive) {
                        <span class="chip chip-solid">{{ 'DISPOSITION.DECISIVE' | translate }}</span>
                      }
                    </div>
                    <ul class="evals">
                      @for (e of s.evaluations; track e.id) {
                        <li>
                          <span class="chip">{{ 'DISPOSITION.DIM_' + e.dimension.toUpperCase() | translate }}</span>
                          <span class="chip" [class.chip-ok]="e.attributed">{{ e.status | formatLabel }}</span>
                          <span class="truncate">{{ e.proposed ?? '—' }}</span>
                          @if (e.attributed) {
                            <hermes-icon name="check" [size]="14" class="text-ok" [attr.aria-label]="'DISPOSITION.ATTRIBUTED' | translate" />
                          }
                        </li>
                      }
                    </ul>
                  </li>
                } @empty {
                  <li class="muted small">{{ 'DISPOSITION.NO_STAGES' | translate }}</li>
                }
              </ol>
              @if (view().page.total > view().page.limit) {
                <div class="row pager">
                  <button type="button" class="btn btn-sm" [disabled]="view().page.offset === 0" (click)="page.emit(prevOffset())">
                    {{ 'COMMON.PREVIOUS' | translate }}
                  </button>
                  <span class="small muted">
                    {{ 'DISPOSITION.EVALS_RANGE' | translate: { from: view().page.offset + 1, to: rangeEnd(), total: view().page.total } }}
                  </span>
                  <button type="button" class="btn btn-sm" [disabled]="rangeEnd() >= view().page.total" (click)="page.emit(rangeEnd())">
                    {{ 'COMMON.NEXT' | translate }}
                  </button>
                </div>
              }
              <h4 class="eyebrow">{{ 'DISPOSITION.FINAL_PROOF' | translate }}</h4>
              @for (p of view().proofs; track p.dimension) {
                <dl class="kv proof">
                  <dt>{{ 'DISPOSITION.DIM_' + p.dimension.toUpperCase() | translate }}</dt>
                  <dd>{{ p.origin ?? '—' }}</dd>
                  <dt>{{ 'DISPOSITION.EVALUATION_ID' | translate }}</dt>
                  <dd class="mono">{{ p.evaluationId ?? '—' }}</dd>
                  <dt>{{ 'DISPOSITION.STAGE' | translate }}</dt>
                  <dd class="mono">{{ p.stageId ?? '—' }}</dd>
                  @if (p.provenanceRef) {
                    <dt>{{ 'DISPOSITION.PROVENANCE' | translate }}</dt>
                    <dd class="mono truncate" [title]="p.provenanceRef">{{ p.provenanceRef }}</dd>
                  }
                </dl>
              } @empty {
                <p class="small muted">{{ 'DISPOSITION.NO_FINAL_PROOF' | translate }}</p>
              }
            }
          }
          @case ('technical') {
            @if (view().line; as l) {
              <dl class="kv">
                <dt>{{ 'DISPOSITION.SOURCE' | translate }}</dt>
                <dd class="mono">{{ l.source }}</dd>
                <dt>{{ 'DISPOSITION.SHEET' | translate }}</dt>
                <dd>{{ l.sheet ?? '—' }}</dd>
                <dt>{{ 'DISPOSITION.PHYSICAL_LINE' | translate }}</dt>
                <dd class="mono">{{ l.physicalLine ?? '—' }}</dd>
                <dt>{{ 'DISPOSITION.ORDINAL' | translate }}</dt>
                <dd class="mono">{{ l.ordinal ?? '—' }}</dd>
                <dt>{{ 'DISPOSITION.ADMISSION' | translate }}</dt>
                <dd>{{ l.admission ?? '—' }}</dd>
                <dt>{{ 'DISPOSITION.BUSINESS_KEY' | translate }}</dt>
                <dd class="mono truncate" [title]="l.businessKeyHash ?? ''">{{ l.businessKeyHash ?? '—' }}</dd>
                <dt>{{ 'DISPOSITION.LINKS' | translate }}</dt>
                <dd>{{ view().links.length }}</dd>
              </dl>
            }
            <app-audit-evidence [evidence]="dossier()" />
          }
        }
      }
    </div>
  `,
  styles: `
    :host {
      display: flex;
      flex-direction: column;
      gap: 12px;
    }
    .body {
      display: flex;
      flex-direction: column;
      gap: 12px;
      min-height: 120px;
    }
    .kv dd {
      text-align: left;
      word-break: break-word;
    }
    .finals {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 10px;
    }
    .final {
      display: flex;
      flex-direction: column;
      align-items: flex-start;
      gap: 4px;
      padding: 10px 12px;
      border-radius: var(--radius);
      background: var(--violet-50);
      color: var(--ink);
    }
    h4.eyebrow {
      margin: 4px 0 0;
    }
    .stages {
      list-style: none;
      margin: 0;
      padding: 0 0 0 14px;
      border-left: 2px solid var(--border);
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .stage {
      position: relative;
      padding: 8px 10px;
      border-radius: var(--radius);
      border: 1px solid var(--border);
      background: var(--surface);
    }
    .stage::before {
      content: '';
      position: absolute;
      left: -21px;
      top: 14px;
      width: 10px;
      height: 10px;
      border-radius: 50%;
      background: var(--border-mid);
    }
    .stage.decisive {
      border-color: var(--violet-300);
    }
    .stage.decisive::before {
      background: var(--violet-700);
    }
    .stage-head {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }
    .rank {
      font: 600 11px/1 var(--font-mono);
      color: var(--muted);
    }
    .evals {
      list-style: none;
      margin: 6px 0 0;
      padding: 0;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }
    .evals li {
      display: flex;
      align-items: center;
      gap: 6px;
      font-size: var(--text-xs);
      min-width: 0;
    }
    .pager {
      justify-content: center;
    }
    .proof {
      padding: 0 0 6px;
    }
  `,
})
export class CategorizationDossier {
  readonly dossier = input<RowAuditDetail | null>(null);
  readonly row = input<JudgedRow | null>(null);
  readonly loading = input(false);
  /** i18n key or server message. */
  readonly error = input<string | null>(null);
  readonly reload = output<void>();
  /** Requested evaluations offset. */
  readonly page = output<number>();

  protected readonly tabs: DossierTab[] = ['summary', 'proofs', 'technical'];
  protected readonly tab = signal<DossierTab>('summary');
  protected readonly view = computed(() => buildDecisionView(this.dossier()));
  protected readonly rangeEnd = computed(() =>
    Math.min(this.view().page.offset + this.view().page.limit, this.view().page.total),
  );
  protected readonly prevOffset = computed(() => Math.max(0, this.view().page.offset - this.view().page.limit));

  protected stageLabel(type: string): string {
    return STAGE_TYPES.has(type) ? `DISPOSITION.STAGE_${type.toUpperCase()}` : type;
  }
}
