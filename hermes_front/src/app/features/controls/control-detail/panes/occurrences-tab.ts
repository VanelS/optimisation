import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { Api } from '../../../../core/api';
import { Occurrence } from '../../../../core/models';
import { EmptyStateComponent } from '../../../../shared/empty-state.component';
import { FORMAT_PIPES } from '../../../../shared/format.pipes';
import { SpinnerComponent } from '../../../../shared/spinner.component';
import { ControlDetailStore } from '../control-detail.store';

const STATUS_CLASS: Record<string, string> = {
  planned: '',
  open: 'chip-info',
  in_progress: 'chip-violet',
  to_judge: 'chip-warn',
  done: 'chip-ok',
  validated: 'chip-ok',
  blocked: 'chip-ko',
  late: 'chip-ko',
  waived: '',
};

@Component({
  selector: 'hermes-control-occurrences-tab',
  imports: [RouterLink, TranslatePipe, SpinnerComponent, EmptyStateComponent, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card">
      <h2 class="eyebrow card-title">{{ 'CONTROLS.OCCURRENCES.TITLE' | translate }}</h2>
      @if (error()) {
        <div class="panel-error row" role="alert">
          <span>{{ 'CONTROLS.OCCURRENCES.LOAD_ERROR' | translate }}</span>
          <span class="spacer"></span>
          <button type="button" class="btn btn-sm" (click)="load()">{{ 'COMMON.RETRY' | translate }}</button>
        </div>
      } @else if (occurrences() === null) {
        <app-spinner [overlay]="true" />
      } @else if (occurrences()!.length === 0) {
        <hermes-empty-state icon="calendar" title="CONTROLS.OCCURRENCES.EMPTY_TITLE" message="CONTROLS.OCCURRENCES.EMPTY_MESSAGE" />
      } @else {
        <div class="table-wrap">
          <table class="table">
            <thead>
              <tr>
                <th scope="col">{{ 'CONTROLS.OCCURRENCES.PERIOD' | translate }}</th>
                <th scope="col">{{ 'CONTROLS.OCCURRENCES.STATUS' | translate }}</th>
                <th scope="col">{{ 'CONTROLS.OCCURRENCES.DUE' | translate }}</th>
                <th scope="col">{{ 'CONTROLS.OCCURRENCES.OWNER' | translate }}</th>
                <th scope="col">{{ 'CONTROLS.OCCURRENCES.VERSION' | translate }}</th>
                <th scope="col">{{ 'CONTROLS.OCCURRENCES.RUN' | translate }}</th>
                <th scope="col" class="num">{{ 'CONTROLS.OCCURRENCES.KO' | translate }}</th>
                <th scope="col" class="num">{{ 'CONTROLS.OCCURRENCES.UNJUDGED' | translate }}</th>
              </tr>
            </thead>
            <tbody>
              @for (o of occurrences(); track o.id) {
                <tr>
                  <td class="mono">{{ o.period_key }}</td>
                  <td>
                    <span [class]="'chip ' + statusClass(o.status)">{{ ('CONTROLS.OCCURRENCES.STATUS_' + o.status.toUpperCase()) | translate }}</span>
                  </td>
                  <td class="nowrap">{{ o.due_at | hDate }}</td>
                  <td>{{ o.owner_name ?? '—' }}</td>
                  <td class="mono">{{ o.control_version ?? '—' }}</td>
                  <td>
                    @if (o.current_run_id) {
                      <a class="mono small" [routerLink]="['/executions', o.current_run_id]">{{ o.current_run_id }}</a>
                    } @else {
                      <span class="dim">—</span>
                    }
                  </td>
                  <td class="num">{{ o.ko_total | hNumber }}</td>
                  <td class="num">{{ o.ko_unjudged | hNumber }}</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      }
    </section>
  `,
  styleUrl: './panes.scss',
})
export class OccurrencesTab {
  private readonly store = inject(ControlDetailStore);
  private readonly api = inject(Api);
  protected readonly occurrences = signal<Occurrence[] | null>(null);
  protected readonly error = signal(false);

  constructor() {
    this.load();
  }

  protected load(): void {
    this.error.set(false);
    this.occurrences.set(null);
    this.api.listOccurrences(this.store.controlId()).subscribe({
      next: (list) => this.occurrences.set(list),
      error: () => this.error.set(true),
    });
  }

  protected statusClass(status: string): string {
    return STATUS_CLASS[status] ?? '';
  }
}
