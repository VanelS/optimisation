import { CdkTrapFocus } from '@angular/cdk/a11y';
import { ChangeDetectionStrategy, Component, inject, input, output, signal } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { Api } from '../../../core/api';
import { ToastService } from '../../../core/toast.service';
import { httpErrorDetail, httpStatus } from '../../../execution-audit/audit-utils';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { IconComponent } from '../../../shared/icon.component';
import { importPreviewView, validateImportFile } from './categorization-evaluation-logic';
import { EvaluationImportCommit, EvaluationImportPreview, EvaluationImportPreviewWire } from './evaluation.model';

/** Excel round trip: upload one workbook, review the server preview, then commit it. */
@Component({
  selector: 'hermes-evaluation-import',
  imports: [TranslatePipe, IconComponent, CdkTrapFocus, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="overlay" aria-hidden="true" (click)="close()"></div>
    <section
      class="modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="imp-title"
      cdkTrapFocus
      [cdkTrapFocusAutoCapture]="true"
      (keydown.escape)="close()"
    >
      <header class="modal-head">
        <div>
          <p class="eyebrow">{{ 'EVALUATIONS.IMPORT.EYEBROW' | translate }}</p>
          <h2 id="imp-title">{{ 'EVALUATIONS.IMPORT.TITLE' | translate }}</h2>
        </div>
        <button type="button" class="btn btn-ghost btn-icon" [attr.aria-label]="'COMMON.CLOSE' | translate" (click)="close()">
          <hermes-icon name="x" [size]="16" />
        </button>
      </header>

      <div class="modal-body">
        @if (preview(); as p) {
          <div class="summary">
            <span class="mono small">{{ p.filename }}</span>
            <dl>
              <div><dt>{{ 'EVALUATIONS.IMPORT.TOTAL_ROWS' | translate }}</dt><dd>{{ p.total_rows | hNumber }}</dd></div>
              <div><dt>{{ 'EVALUATIONS.IMPORT.CHANGED_ROWS' | translate }}</dt><dd class="violet">{{ p.changed_rows | hNumber }}</dd></div>
              <div><dt>{{ 'EVALUATIONS.IMPORT.UNCHANGED_ROWS' | translate }}</dt><dd>{{ p.unchanged_rows | hNumber }}</dd></div>
              <div><dt>{{ 'EVALUATIONS.IMPORT.ERRORS' | translate }}</dt><dd [class.text-ko]="p.errors.length">{{ p.errors.length | hNumber }}</dd></div>
            </dl>
            @if (p.expires_at; as expires) {
              <p class="muted small">{{ 'EVALUATIONS.IMPORT.EXPIRES' | translate: { date: (expires | hDateTime) } }}</p>
            }
          </div>

          @if (p.errors.length) {
            <p class="panel-error" role="alert">{{ 'EVALUATIONS.IMPORT.HAS_ERRORS' | translate: { count: p.errors.length } }}</p>
            <div class="table-wrap">
              <table class="table">
                <caption class="sr-only">{{ 'EVALUATIONS.IMPORT.ERRORS' | translate }}</caption>
                <thead>
                  <tr>
                    <th scope="col" class="num">{{ 'EVALUATIONS.IMPORT.ROW' | translate }}</th>
                    <th scope="col">{{ 'EVALUATIONS.IMPORT.ROW_UID' | translate }}</th>
                    <th scope="col">{{ 'EVALUATIONS.IMPORT.FIELD' | translate }}</th>
                    <th scope="col">{{ 'EVALUATIONS.IMPORT.MESSAGE' | translate }}</th>
                  </tr>
                </thead>
                <tbody>
                  @for (e of p.errors; track $index) {
                    <tr>
                      <td class="num mono">{{ e.row }}</td>
                      <td class="mono small">{{ e.row_uid ?? '—' }}</td>
                      <td class="mono small">{{ e.field ?? '—' }}</td>
                      <td>{{ e.message }}</td>
                    </tr>
                  }
                </tbody>
              </table>
            </div>
          }

          @if (p.changes.length) {
            <h3 class="subhead">
              {{ 'EVALUATIONS.IMPORT.CHANGES' | translate }}
              @if (p.changes.length < p.changed_rows) {
                <span class="muted small">{{ 'EVALUATIONS.IMPORT.CHANGES_SAMPLE' | translate: { count: p.changes.length } }}</span>
              }
            </h3>
            <div class="table-wrap">
              <table class="table">
                <caption class="sr-only">{{ 'EVALUATIONS.IMPORT.CHANGES' | translate }}</caption>
                <thead>
                  <tr>
                    <th scope="col">{{ 'EVALUATIONS.IMPORT.ROW_UID' | translate }}</th>
                    <th scope="col">{{ 'EVALUATIONS.IMPORT.FIELD' | translate }}</th>
                    <th scope="col">{{ 'EVALUATIONS.IMPORT.BEFORE' | translate }}</th>
                    <th scope="col">{{ 'EVALUATIONS.IMPORT.AFTER' | translate }}</th>
                  </tr>
                </thead>
                <tbody>
                  @for (c of p.changes; track $index) {
                    <tr>
                      <td class="mono small">{{ c.row_uid }}</td>
                      <td class="mono small">{{ c.field }}</td>
                      <td class="muted">{{ c.before ?? '—' }}</td>
                      <td class="after">{{ c.after ?? '—' }}</td>
                    </tr>
                  }
                </tbody>
              </table>
            </div>
          } @else if (!p.errors.length) {
            <p class="panel-warn">{{ 'EVALUATIONS.IMPORT.NO_CHANGES' | translate }}</p>
          }
        } @else {
          <p class="muted small">{{ 'EVALUATIONS.IMPORT.LEAD' | translate }}</p>
          <label
            class="dropzone"
            for="imp-file"
            [class.over]="dragOver()"
            (dragover)="$event.preventDefault(); dragOver.set(true)"
            (dragleave)="dragOver.set(false)"
            (drop)="onDrop($event)"
          >
            <hermes-icon name="file-sheet" [size]="22" />
            @if (file(); as f) {
              <span class="mono">{{ f.name }}</span>
              <span class="muted small">{{ f.size | hBytes }}</span>
            } @else {
              <span>{{ 'EVALUATIONS.IMPORT.DROP' | translate }}</span>
            }
            <input id="imp-file" class="sr-only" type="file" accept=".xlsx" (change)="pick($any($event.target).files)" />
          </label>
          <p class="muted small">{{ 'EVALUATIONS.IMPORT.LIMITS' | translate }}</p>
        }

        @if (error(); as e) {
          <p class="panel-error" role="alert">{{ e | translate }}</p>
        }
      </div>

      <footer class="modal-foot">
        @if (preview()) {
          <button type="button" class="btn" [disabled]="busy()" (click)="reset()">{{ 'EVALUATIONS.IMPORT.OTHER_FILE' | translate }}</button>
          <button type="button" class="btn btn-primary" [disabled]="busy() || !canCommit()" (click)="commit()">
            <hermes-icon name="check" [size]="14" />
            {{ 'EVALUATIONS.IMPORT.COMMIT' | translate: { count: preview()!.changed_rows } }}
          </button>
        } @else {
          <button type="button" class="btn" (click)="close()">{{ 'COMMON.CANCEL' | translate }}</button>
          <button type="button" class="btn btn-primary" [disabled]="busy() || !file()" (click)="upload()">
            <hermes-icon name="upload" [size]="14" />
            {{ 'EVALUATIONS.IMPORT.PREVIEW' | translate }}
          </button>
        }
      </footer>
    </section>
  `,
  styles: `
    .modal {
      width: min(820px, calc(100vw - 32px));
    }
    .dropzone {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 6px;
      color: var(--violet-800);
    }
    .dropzone:focus-within {
      outline: 2px solid var(--violet-600);
      outline-offset: 2px;
    }
    .summary dl {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: var(--space-3);
      margin: 8px 0;
    }
    .summary dt {
      font-size: var(--text-xs);
      color: var(--muted);
    }
    .summary dd {
      margin: 0;
      font: 700 18px / 1.2 var(--font-brand);
      font-variant-numeric: tabular-nums;
    }
    .summary dd.violet {
      color: var(--violet-700);
    }
    .summary p,
    .panel-error,
    .panel-warn {
      margin: 0;
    }
    .subhead {
      margin: 0;
      font-size: var(--text-sm);
      display: flex;
      gap: 8px;
      align-items: baseline;
    }
    .table-wrap {
      max-height: 260px;
      overflow: auto;
    }
    .after {
      color: var(--violet-800);
      font-weight: 600;
    }
  `,
})
export class EvaluationImport {
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);

  readonly runId = input.required<string>();
  readonly closed = output<void>();
  readonly imported = output<void>();

  protected readonly file = signal<File | null>(null);
  protected readonly preview = signal<EvaluationImportPreview | null>(null);
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly dragOver = signal(false);

  protected canCommit(): boolean {
    const p = this.preview();
    return !!p && !p.errors.length && p.changed_rows > 0;
  }

  protected pick(files: FileList | null): void {
    const err = validateImportFile(files);
    this.error.set(err ? `EVALUATIONS.ERRORS.${err}` : null);
    this.file.set(err ? null : files![0]);
  }

  protected onDrop(event: DragEvent): void {
    event.preventDefault();
    this.dragOver.set(false);
    this.pick(event.dataTransfer?.files ?? null);
  }

  protected upload(): void {
    const file = this.file();
    if (!file) return;
    this.busy.set(true);
    this.error.set(null);
    this.api.previewCategorizationEvaluationImport<EvaluationImportPreviewWire>(this.runId(), file).subscribe({
      next: (wire) => {
        this.busy.set(false);
        this.preview.set(importPreviewView(wire, file.name));
      },
      error: (e) => {
        this.busy.set(false);
        this.error.set(this.messageFor(e));
      },
    });
  }

  protected commit(): void {
    const p = this.preview();
    if (!p || !this.canCommit()) return;
    this.busy.set(true);
    this.error.set(null);
    this.api.commitCategorizationEvaluationImport<EvaluationImportCommit>(this.runId(), p.preview_id).subscribe({
      next: (r) => {
        this.busy.set(false);
        this.toast.success('EVALUATIONS.IMPORT.DONE', { count: r.applied });
        this.imported.emit();
      },
      error: (e) => {
        this.busy.set(false);
        // An expired or already used preview cannot be committed: start over with the file.
        if (httpStatus(e) === 404 || httpStatus(e) === 410) this.preview.set(null);
        this.error.set(this.messageFor(e));
      },
    });
  }

  protected reset(): void {
    this.preview.set(null);
    this.file.set(null);
    this.error.set(null);
  }

  protected close(): void {
    if (!this.busy()) this.closed.emit();
  }

  private messageFor(err: unknown): string {
    const status = httpStatus(err);
    if (status === 404 || status === 410) return 'EVALUATIONS.IMPORT.EXPIRED';
    if (status === 409) return 'EVALUATIONS.ERRORS.ANALYSIS_CLOSED';
    if (status === 413) return 'EVALUATIONS.ERRORS.IMPORT_TOO_LARGE';
    return httpErrorDetail(err) ?? 'EVALUATIONS.IMPORT.ERROR';
  }
}
