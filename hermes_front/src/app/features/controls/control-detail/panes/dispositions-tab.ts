import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { Api } from '../../../../core/api';
import { Disposition } from '../../../../core/models';
import { ToastService } from '../../../../core/toast.service';
import { EmptyStateComponent } from '../../../../shared/empty-state.component';
import { FORMAT_PIPES } from '../../../../shared/format.pipes';
import { IconComponent } from '../../../../shared/icon.component';
import { SpinnerComponent } from '../../../../shared/spinner.component';
import { ConfirmDialogComponent } from '../confirm-dialog';
import { ControlDetailStore } from '../control-detail.store';
import { errorDetail } from './pane-utils';

const JUDGMENT: Record<string, { key: string; cls: string }> = {
  to_follow: { key: 'CONTROLS.DISPOSITIONS.TO_FOLLOW', cls: 'chip-info' },
  rejected: { key: 'CONTROLS.DISPOSITIONS.REJECTED', cls: 'chip-ko' },
  accepted: { key: 'CONTROLS.DISPOSITIONS.ACCEPTED', cls: 'chip-ok' },
};

@Component({
  selector: 'hermes-control-dispositions-tab',
  imports: [RouterLink, TranslatePipe, IconComponent, SpinnerComponent, EmptyStateComponent, ConfirmDialogComponent, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card">
      <div class="card-head">
        <h2 class="eyebrow">{{ 'CONTROLS.DISPOSITIONS.TITLE' | translate }}</h2>
        @if (store.lastRunId(); as runId) {
          <a class="btn btn-sm" [routerLink]="['/executions', runId]" fragment="dispositions">
            {{ 'CONTROLS.DISPOSITIONS.ANALYZE_LAST' | translate }}<hermes-icon name="arrow-right" [size]="12" />
          </a>
        }
      </div>

      @if (store.dispositionsError()) {
        <div class="panel-error row" role="alert">
          <span>{{ 'CONTROLS.DISPOSITIONS.LOAD_ERROR' | translate }}</span>
          <span class="spacer"></span>
          <button type="button" class="btn btn-sm" (click)="store.refreshDispositions()">{{ 'COMMON.RETRY' | translate }}</button>
        </div>
      } @else if (store.dispositions() === null) {
        <app-spinner [overlay]="true" />
      } @else if (active().length === 0) {
        <hermes-empty-state icon="flag" title="CONTROLS.DISPOSITIONS.EMPTY_TITLE" message="CONTROLS.DISPOSITIONS.EMPTY_MESSAGE" />
      } @else {
        <div class="table-wrap">
          <table class="table">
            <thead>
              <tr>
                <th scope="col">{{ 'CONTROLS.DISPOSITIONS.LINE' | translate }}</th>
                <th scope="col">{{ 'CONTROLS.DISPOSITIONS.RULE' | translate }}</th>
                <th scope="col">{{ 'CONTROLS.DISPOSITIONS.ANALYSIS' | translate }}</th>
                <th scope="col">{{ 'CONTROLS.DISPOSITIONS.REASON' | translate }}</th>
                <th scope="col">{{ 'CONTROLS.DISPOSITIONS.AUTHOR' | translate }}</th>
                <th scope="col">{{ 'CONTROLS.DISPOSITIONS.DATE' | translate }}</th>
                <th scope="col"><span class="sr-only">{{ 'COMMON.ACTIONS' | translate }}</span></th>
              </tr>
            </thead>
            <tbody>
              @for (d of active(); track d.disposition_id) {
                @let j = judgment(d.judgment);
                <tr>
                  <td class="ident truncate" [title]="d.identity_key">{{ d.identity_key }}</td>
                  <td class="rule">{{ d.rule_name }}</td>
                  <td>
                    <span [class]="'chip ' + j.cls">{{ j.key | translate }}</span>
                  </td>
                  <td>
                    @if (d.reason_category) {
                      <span class="chip">{{ 'DISPOSITION.CAT.' + d.reason_category | translate }}</span>
                    }
                    {{ d.reason }}
                  </td>
                  <td>{{ d.author }}</td>
                  <td class="nowrap dim">{{ d.created_at | hDateTime }}</td>
                  <td class="actions">
                    <button type="button" class="btn btn-sm" (click)="revoking.set(d)">
                      {{ 'CONTROLS.DISPOSITIONS.REVOKE' | translate }}
                    </button>
                  </td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      }
    </section>

    @if (revoking(); as d) {
      <hermes-confirm-dialog
        title="CONTROLS.DISPOSITIONS.REVOKE_TITLE"
        message="CONTROLS.DISPOSITIONS.REVOKE_MESSAGE"
        confirmLabel="CONTROLS.DISPOSITIONS.REVOKE"
        [params]="{ rule: d.rule_name }"
        [danger]="true"
        [busy]="busy()"
        (confirmed)="revoke(d)"
        (cancelled)="revoking.set(null)"
      />
    }
  `,
  styleUrl: './panes.scss',
})
export class DispositionsTab {
  protected readonly store = inject(ControlDetailStore);
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);

  protected readonly active = computed(() => (this.store.dispositions() ?? []).filter((d) => !d.revoked_at));
  protected readonly revoking = signal<Disposition | null>(null);
  protected readonly busy = signal(false);

  protected judgment(value: string): { key: string; cls: string } {
    return JUDGMENT[value] ?? { key: value, cls: '' };
  }

  protected revoke(d: Disposition): void {
    this.busy.set(true);
    this.api.revoke(d.disposition_id).subscribe({
      next: () => {
        this.busy.set(false);
        this.revoking.set(null);
        this.toast.success('CONTROLS.DISPOSITIONS.REVOKED');
        this.store.refreshDispositions();
      },
      error: (e: HttpErrorResponse) => {
        this.busy.set(false);
        this.revoking.set(null);
        this.toast.error(errorDetail(e) ?? 'CONTROLS.DISPOSITIONS.REVOKE_ERROR');
      },
    });
  }
}
