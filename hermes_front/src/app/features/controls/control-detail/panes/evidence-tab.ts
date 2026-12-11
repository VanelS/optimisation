import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { Api, saveBlob } from '../../../../core/api';
import { EvidenceFile } from '../../../../core/models';
import { ToastService } from '../../../../core/toast.service';
import { FORMAT_PIPES } from '../../../../shared/format.pipes';
import { IconComponent } from '../../../../shared/icon.component';
import { SpinnerComponent } from '../../../../shared/spinner.component';
import { ConfirmDialogComponent } from '../confirm-dialog';
import { ControlDetailStore } from '../control-detail.store';
import { errorDetail } from './pane-utils';

/** Mirrors hermes_back evidence.py (EVIDENCE_SUFFIXES, MAX_EVIDENCE_MB). */
export const EVIDENCE_EXTENSIONS = ['.xlsx', '.xlsm', '.csv', '.pdf', '.eml', '.txt'];
export const MAX_EVIDENCE_BYTES = 25 * 1024 * 1024;

@Component({
  selector: 'hermes-control-evidence-tab',
  imports: [TranslatePipe, IconComponent, SpinnerComponent, ConfirmDialogComponent, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card">
      <div class="card-head">
        <h2 class="eyebrow">{{ 'CONTROLS.EVIDENCE.TITLE' | translate }}</h2>
        <button type="button" class="btn btn-primary btn-sm" [disabled]="uploading()" (click)="picker.click()">
          <hermes-icon name="plus" [size]="12" />{{ 'CONTROLS.EVIDENCE.ADD' | translate }}
        </button>
      </div>

      <label class="dropzone" [class.over]="dragOver()" (dragover)="onDragOver($event)" (dragleave)="dragOver.set(false)" (drop)="onDrop($event)">
        <input #picker type="file" class="sr-only" [accept]="accept" [disabled]="uploading()" (change)="onPick($event)" />
        @if (uploading()) {
          <app-spinner label="CONTROLS.EVIDENCE.UPLOADING" />
        } @else {
          <hermes-icon name="upload" [size]="18" />
          <span class="block">{{ 'CONTROLS.EVIDENCE.DROP' | translate }}</span>
          <span class="formats">{{ 'CONTROLS.EVIDENCE.FORMATS' | translate }}</span>
        }
      </label>
      @if (uploadError()) {
        <p class="field-error" role="alert">{{ uploadError()! | translate }}</p>
      }

      @if (store.evidenceError()) {
        <div class="panel-error row" role="alert">
          <span>{{ 'CONTROLS.EVIDENCE.LOAD_ERROR' | translate }}</span>
          <span class="spacer"></span>
          <button type="button" class="btn btn-sm" (click)="store.refreshEvidence()">{{ 'COMMON.RETRY' | translate }}</button>
        </div>
      } @else if (store.evidence() === null) {
        <app-spinner [overlay]="true" />
      } @else if (store.evidence()!.files.length === 0) {
        <p class="center-msg">{{ 'CONTROLS.EVIDENCE.EMPTY' | translate }}</p>
      } @else {
        <div class="table-wrap">
          <table class="table">
            <thead>
              <tr>
                <th scope="col">{{ 'CONTROLS.EVIDENCE.NAME' | translate }}</th>
                <th scope="col" class="num">{{ 'CONTROLS.EVIDENCE.SIZE' | translate }}</th>
                <th scope="col">{{ 'CONTROLS.EVIDENCE.DATE' | translate }}</th>
                <th scope="col"><span class="sr-only">{{ 'COMMON.ACTIONS' | translate }}</span></th>
              </tr>
            </thead>
            <tbody>
              @for (f of store.evidence()!.files; track f.name) {
                <tr>
                  <td>
                    <span class="file-name"><hermes-icon [name]="f.content_type === 'pdf' ? 'file' : 'file-sheet'" [size]="14" />{{ f.name }}</span>
                  </td>
                  <td class="num">{{ f.size | hBytes }}</td>
                  <td class="dim nowrap">{{ f.modified_at | hDateTime }}</td>
                  <td class="actions">
                    <button type="button" class="btn btn-sm btn-icon" (click)="download(f)" [attr.aria-label]="'CONTROLS.EVIDENCE.DOWNLOAD' | translate: { name: f.name }" [title]="'COMMON.DOWNLOAD' | translate">
                      <hermes-icon name="download" [size]="14" />
                    </button>
                    <button type="button" class="btn btn-sm btn-icon btn-danger" (click)="deleting.set(f)" [attr.aria-label]="'CONTROLS.EVIDENCE.DELETE' | translate: { name: f.name }" [title]="'COMMON.DELETE' | translate">
                      <hermes-icon name="trash" [size]="14" />
                    </button>
                  </td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      }
    </section>

    @if (deleting(); as f) {
      <hermes-confirm-dialog
        title="CONTROLS.EVIDENCE.DELETE_TITLE"
        message="CONTROLS.EVIDENCE.DELETE_MESSAGE"
        confirmLabel="COMMON.DELETE"
        [params]="{ name: f.name }"
        [danger]="true"
        [busy]="busy()"
        (confirmed)="remove(f)"
        (cancelled)="deleting.set(null)"
      />
    }
  `,
  styleUrl: './panes.scss',
})
export class EvidenceTab {
  protected readonly store = inject(ControlDetailStore);
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);

  protected readonly accept = EVIDENCE_EXTENSIONS.join(',');
  protected readonly dragOver = signal(false);
  protected readonly uploading = signal(false);
  protected readonly uploadError = signal<string | null>(null);
  protected readonly deleting = signal<EvidenceFile | null>(null);
  protected readonly busy = signal(false);

  protected onDragOver(event: DragEvent): void {
    event.preventDefault();
    this.dragOver.set(true);
  }

  protected onDrop(event: DragEvent): void {
    event.preventDefault();
    this.dragOver.set(false);
    const file = event.dataTransfer?.files?.[0];
    if (file) this.upload(file);
  }

  protected onPick(event: Event): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    input.value = '';
    if (file) this.upload(file);
  }

  private upload(file: File): void {
    const ext = file.name.slice(file.name.lastIndexOf('.')).toLowerCase();
    if (!EVIDENCE_EXTENSIONS.includes(ext)) return this.uploadError.set('CONTROLS.EVIDENCE.BAD_TYPE');
    if (file.size > MAX_EVIDENCE_BYTES) return this.uploadError.set('CONTROLS.EVIDENCE.TOO_BIG');
    this.uploadError.set(null);
    this.uploading.set(true);
    this.api.uploadEvidence(this.store.controlId(), file).subscribe({
      next: (saved) => {
        this.uploading.set(false);
        this.toast.success('CONTROLS.EVIDENCE.UPLOADED', { name: saved.name });
        this.store.refreshEvidence();
      },
      error: (e: HttpErrorResponse) => {
        this.uploading.set(false);
        this.uploadError.set(errorDetail(e) ?? 'CONTROLS.EVIDENCE.UPLOAD_ERROR');
      },
    });
  }

  protected download(f: EvidenceFile): void {
    this.api.downloadEvidence(this.store.controlId(), f.name).subscribe({
      next: (blob) => saveBlob(blob, f.name),
      error: () => this.toast.error('CONTROLS.EVIDENCE.DOWNLOAD_ERROR'),
    });
  }

  protected remove(f: EvidenceFile): void {
    this.busy.set(true);
    this.api.deleteEvidence(this.store.controlId(), f.name).subscribe({
      next: () => {
        this.busy.set(false);
        this.deleting.set(null);
        this.toast.success('CONTROLS.EVIDENCE.DELETED', { name: f.name });
        this.store.refreshEvidence();
      },
      error: (e: HttpErrorResponse) => {
        this.busy.set(false);
        this.deleting.set(null);
        this.toast.error(errorDetail(e) ?? 'CONTROLS.EVIDENCE.DELETE_ERROR');
      },
    });
  }
}
