import { ChangeDetectionStrategy, Component, DestroyRef, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { TranslatePipe } from '@ngx-translate/core';
import { Api } from '../../core/api';
import { FORMAT_PIPES } from '../format.pipes';
import { IconComponent } from '../icon.component';
import { SpinnerComponent } from '../spinner.component';
import { ChatAuditEvidence } from './chat.models';

/** Paginated evidence behind one audit answer (proofs, evaluations, links). */
@Component({
  selector: 'hermes-chat-audit-evidence',
  imports: [TranslatePipe, IconComponent, SpinnerComponent, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="row head">
      <button type="button" class="btn btn-ghost btn-sm" (click)="closed.emit()">
        <hermes-icon name="arrow-left" [size]="14" />{{ 'CHAT.BACK_TO_CHAT' | translate }}
      </button>
      <span class="spacer"></span>
      @if (data(); as d) {
        @if (d.proof_count > 1) {
          <div class="segmented" role="group" [attr.aria-label]="'CHAT.EVIDENCE.PROOFS' | translate">
            @for (i of proofIndexes(); track i) {
              <button type="button" class="mono" [class.active]="i === d.proof_index" [attr.aria-pressed]="i === d.proof_index" (click)="load(i, 0, 0)">
                p{{ i + 1 }}
              </button>
            }
          </div>
        }
      }
    </div>

    @if (loading() && !data()) {
      <app-spinner [overlay]="true" />
    } @else if (error()) {
      <div class="panel-error row" role="alert">
        <span>{{ error()! | translate }}</span><span class="spacer"></span>
        <button type="button" class="btn btn-sm" (click)="reload()">{{ 'COMMON.RETRY' | translate }}</button>
      </div>
    } @else if (data(); as d) {
      <p class="eyebrow">{{ 'CHAT.EVIDENCE.TITLE' | translate }}</p>
      <dl class="kv">
        <dt>{{ 'CHAT.EVIDENCE.EXECUTION' | translate }}</dt><dd class="mono">{{ d.proof.execution_id }}</dd>
        <dt>{{ 'CHAT.EVIDENCE.PUBLICATION' | translate }}</dt><dd class="mono">{{ d.proof.publication }}</dd>
        <dt>{{ 'CHAT.EVIDENCE.SCOPE' | translate }}</dt><dd>{{ d.proof.scope }}</dd>
        <dt>{{ 'CHAT.EVIDENCE.TOOL' | translate }}</dt><dd class="mono">{{ d.proof.tool }}</dd>
        @for (f of facts(); track f[0]) {
          <dt>{{ f[0] | formatLabel }}</dt><dd>{{ f[1] | formatCell }}</dd>
        }
      </dl>

      <section>
        <p class="eyebrow">{{ 'CHAT.EVIDENCE.EVALUATIONS' | translate }} · {{ d.evaluations_total | hNumber }}</p>
        @if (d.evaluations.length) {
          <div class="table-wrap">
            <table class="table">
              <thead><tr>@for (c of evalColumns(); track c) {<th scope="col">{{ c | formatLabel }}</th>}</tr></thead>
              <tbody>
                @for (r of d.evaluations; track $index) {
                  <tr>@for (c of evalColumns(); track c) {<td>{{ r[c] | formatCell }}</td>}</tr>
                }
              </tbody>
            </table>
          </div>
          <div class="row pager">
            <button type="button" class="btn btn-sm" [disabled]="d.offset === 0 || loading()" (click)="load(d.proof_index, d.offset - d.limit, d.links_offset)">
              {{ 'COMMON.PREVIOUS' | translate }}
            </button>
            <span class="muted small">{{ d.offset + 1 }}–{{ d.offset + d.evaluations.length }} / {{ d.evaluations_total }}</span>
            <button type="button" class="btn btn-sm" [disabled]="d.offset + d.limit >= d.evaluations_total || loading()" (click)="load(d.proof_index, d.offset + d.limit, d.links_offset)">
              {{ 'COMMON.NEXT' | translate }}
            </button>
          </div>
        } @else {
          <p class="muted small">{{ 'CHAT.EVIDENCE.NONE' | translate }}</p>
        }
      </section>

      <section>
        <p class="eyebrow">{{ 'CHAT.EVIDENCE.LINKS' | translate }} · {{ d.links_total | hNumber }}</p>
        @if (d.links.length) {
          <div class="table-wrap">
            <table class="table">
              <thead><tr>@for (c of linkColumns(); track c) {<th scope="col">{{ c | formatLabel }}</th>}</tr></thead>
              <tbody>
                @for (r of d.links; track $index) {
                  <tr>@for (c of linkColumns(); track c) {<td>{{ r[c] | formatCell }}</td>}</tr>
                }
              </tbody>
            </table>
          </div>
          <div class="row pager">
            <button type="button" class="btn btn-sm" [disabled]="d.links_offset === 0 || loading()" (click)="load(d.proof_index, d.offset, d.links_offset - d.limit)">
              {{ 'COMMON.PREVIOUS' | translate }}
            </button>
            <span class="muted small">{{ d.links_offset + 1 }}–{{ d.links_offset + d.links.length }} / {{ d.links_total }}</span>
            <button type="button" class="btn btn-sm" [disabled]="d.links_offset + d.limit >= d.links_total || loading()" (click)="load(d.proof_index, d.offset, d.links_offset + d.limit)">
              {{ 'COMMON.NEXT' | translate }}
            </button>
          </div>
        } @else {
          <p class="muted small">{{ 'CHAT.EVIDENCE.NONE' | translate }}</p>
        }
      </section>
    }
  `,
  styles: `
    :host {
      display: flex;
      flex-direction: column;
      gap: var(--space-4);
    }
    .head {
      gap: var(--space-2);
    }
    .eyebrow {
      margin: 0 0 6px;
    }
    .kv dd {
      word-break: break-all;
    }
    .pager {
      justify-content: flex-end;
      margin-top: var(--space-2);
    }
    .table td {
      font-size: var(--text-xs);
    }
  `,
})
export class ChatAuditEvidenceComponent {
  private readonly api = inject(Api);
  private readonly destroyRef = inject(DestroyRef);

  readonly conversationId = input.required<string>();
  readonly messageId = input.required<string>();
  readonly closed = output<void>();

  protected readonly data = signal<ChatAuditEvidence | null>(null);
  protected readonly loading = signal(false);
  protected readonly error = signal<string | null>(null);

  protected readonly proofIndexes = computed(() => Array.from({ length: this.data()?.proof_count ?? 0 }, (_, i) => i));
  protected readonly facts = computed(() => Object.entries(this.data()?.facts ?? {}));
  protected readonly evalColumns = computed(() => columns(this.data()?.evaluations ?? []));
  protected readonly linkColumns = computed(() => columns(this.data()?.links ?? []));

  constructor() {
    effect(() => {
      this.conversationId();
      this.messageId();
      untracked(() => this.load(0, 0, 0));
    });
  }

  protected reload(): void {
    const d = this.data();
    this.load(d?.proof_index ?? 0, d?.offset ?? 0, d?.links_offset ?? 0);
  }

  protected load(proofIndex: number, offset: number, linksOffset: number): void {
    this.loading.set(true);
    this.error.set(null);
    this.api
      .getChatAuditEvidence<ChatAuditEvidence>(this.conversationId(), this.messageId(), {
        proof_index: proofIndex,
        offset: Math.max(0, offset),
        links_offset: Math.max(0, linksOffset),
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (d) => {
          this.data.set(d);
          this.loading.set(false);
        },
        error: (e: { status?: number }) => {
          this.loading.set(false);
          this.error.set(e.status === 404 || e.status === 410 ? 'CHAT.EVIDENCE.UNAVAILABLE' : 'COMMON.LOAD_ERROR');
        },
      });
  }
}

function columns(rows: Record<string, unknown>[]): string[] {
  return [...new Set(rows.flatMap((r) => Object.keys(r)))];
}
