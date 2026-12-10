import { HttpErrorResponse } from '@angular/common/http';
import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  output,
  signal,
  untracked,
} from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { map } from 'rxjs';
import { Api, saveBlob } from '../../../core/api';
import {
  ControlSummary,
  ControlVersionResponse,
  Planning,
  PlanningStep,
  RiskLevel,
} from '../../../core/models';
import { ToastService } from '../../../core/toast.service';
import { IconComponent, IconName } from '../../../shared/icon.component';
import { CalendarViewComponent } from './calendar-view.component';
import { GanttViewComponent } from './gantt-view.component';
import { ListViewComponent } from './list-view.component';
import { PlanningView, RISK_LEVELS, localIsoDay, stepError, toCsv } from './planning-logic';

const snapshot = (risk: RiskLevel | null, steps: readonly PlanningStep[]) => JSON.stringify({ risk, steps });
let nextId = 0;

/** Planning tab of a control: risk level + steps, shown as Gantt (default), List or Calendar. */
@Component({
  selector: 'hermes-control-planning',
  imports: [TranslatePipe, IconComponent, GanttViewComponent, CalendarViewComponent, ListViewComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card planning">
      <div class="toolbar">
        <div class="field risk">
          <label [for]="riskId">{{ 'PLANNING.RISK_LEVEL' | translate }}</label>
          <select class="input" [id]="riskId" (change)="setRisk($event)">
            <option value="" [selected]="!risk()">{{ 'PLANNING.RISK_NONE' | translate }}</option>
            @for (r of risks; track r.value) {
              <option [value]="r.value" [selected]="risk() === r.value">{{ r.key | translate }}</option>
            }
          </select>
        </div>
        <span class="spacer"></span>
        <div class="segmented violet" role="group" [attr.aria-label]="'PLANNING.VIEW.LABEL' | translate">
          @for (v of views; track v.value) {
            <button type="button" [class.active]="view() === v.value" [attr.aria-pressed]="view() === v.value" (click)="view.set(v.value)">
              <hermes-icon [name]="v.icon" [size]="13" />{{ v.key | translate }}
            </button>
          }
        </div>
        <button type="button" class="btn btn-sm btn-ghost" [disabled]="!steps().length" (click)="exportCsv()">
          <hermes-icon name="download" [size]="14" />{{ 'PLANNING.EXPORT_CSV' | translate }}
        </button>
      </div>

      <div class="save-row">
        @if (invalid()) {
          <span class="field-error" role="alert">{{ 'PLANNING.INVALID' | translate }}</span>
        }
        @if (dirty()) {
          <span class="chip chip-warn"><span class="dot"></span>{{ 'PLANNING.DIRTY' | translate }}</span>
        }
        <button type="button" class="btn btn-primary btn-sm" [disabled]="!dirty() || invalid() || saving()" (click)="save()">
          {{ (saving() ? 'PLANNING.SAVING' : 'PLANNING.SAVE') | translate }}
        </button>
      </div>

      @if (saveError()) {
        <p class="panel-error" role="alert">
          {{ 'PLANNING.SAVE_ERROR' | translate }}
          @if (saveDetail(); as d) {
            <span class="mono">{{ d }}</span>
          }
        </p>
      }

      <div class="body">
        @switch (view()) {
          @case ('gantt') {
            <hermes-gantt-view [steps]="steps()" [lang]="lang()" />
          }
          @case ('list') {
            <hermes-list-view [(steps)]="steps" />
          }
          @case ('calendar') {
            <hermes-calendar-view [steps]="steps()" [lang]="lang()" />
          }
        }
      </div>
    </section>
  `,
  styles: `
    .planning {
      display: flex;
      flex-direction: column;
      gap: var(--space-3);
    }
    .toolbar {
      display: flex;
      align-items: flex-end;
      flex-wrap: wrap;
      gap: var(--space-3);
      padding: var(--space-3) var(--space-4);
      border-radius: var(--radius);
      background: rgba(241, 233, 250, 0.7);
      border: 1px solid var(--border);
    }
    .risk {
      width: 180px;
    }
    .risk .input {
      height: 32px;
    }
    .segmented button {
      display: inline-flex;
      align-items: center;
      gap: 5px;
    }
    .save-row {
      display: flex;
      align-items: center;
      justify-content: flex-end;
      gap: var(--space-3);
    }
    .panel-error {
      margin: 0;
    }
    .body {
      min-height: 160px;
    }
  `,
})
export class ControlPlanningComponent {
  readonly control = input.required<ControlSummary>();
  readonly saved = output<ControlVersionResponse>();

  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);
  private readonly translate = inject(TranslateService);

  protected readonly riskId = `planning-risk-${nextId++}`;
  protected readonly risks = RISK_LEVELS;
  protected readonly views: { value: PlanningView; key: string; icon: IconName }[] = [
    { value: 'gantt', key: 'PLANNING.VIEW.GANTT', icon: 'gantt' },
    { value: 'list', key: 'PLANNING.VIEW.LIST', icon: 'list' },
    { value: 'calendar', key: 'PLANNING.VIEW.CALENDAR', icon: 'calendar' },
  ];
  protected readonly lang = toSignal(this.translate.onLangChange.pipe(map((e) => e.lang)), {
    initialValue: this.translate.getCurrentLang() ?? 'en',
  });

  protected readonly risk = linkedSignal<RiskLevel | null>(() => this.control().risk_level ?? null);
  protected readonly steps = linkedSignal<PlanningStep[]>(() => [...(this.control().planning?.steps ?? [])]);
  /** An undated plan has nothing to draw: open on the list, where dates are entered. Re-decided per control only. */
  protected readonly view = linkedSignal<string, PlanningView>({
    source: () => this.control().control_id,
    computation: () => (untracked(this.steps).some((s) => s.start_date && s.end_date) ? 'gantt' : 'list'),
  });
  private readonly baseline = linkedSignal(() =>
    snapshot(this.control().risk_level ?? null, this.control().planning?.steps ?? []),
  );
  protected readonly dirty = computed(() => snapshot(this.risk(), this.steps()) !== this.baseline());
  protected readonly invalid = computed(() => this.steps().some((s) => stepError(s) !== null));
  protected readonly saving = signal(false);
  protected readonly saveError = signal(false);
  protected readonly saveDetail = signal<string | null>(null);

  protected setRisk(e: Event): void {
    this.risk.set(((e.target as HTMLSelectElement).value || null) as RiskLevel | null);
  }

  protected save(): void {
    if (this.invalid() || this.saving()) return;
    const control = this.control();
    const risk = this.risk();
    const steps = this.steps().map((s) => ({ ...s, name: s.name.trim() }));
    const planning: Planning = { ...control.planning, steps };
    this.saving.set(true);
    this.saveError.set(false);
    this.api.updatePlanning(control.control_id, { risk_level: risk, planning, make_champion: true }).subscribe({
      next: (res) => {
        this.saving.set(false);
        this.steps.set(steps);
        this.baseline.set(snapshot(risk, steps));
        this.toast.success('PLANNING.SAVED', { version: res.version });
        this.saved.emit(res);
      },
      error: (err: HttpErrorResponse) => {
        this.saving.set(false);
        this.saveError.set(true);
        const detail: unknown = err.error?.detail;
        this.saveDetail.set(typeof detail === 'string' ? detail : null);
      },
    });
  }

  protected exportCsv(): void {
    const t = (key: string) => this.translate.instant(key) as string;
    const rows = [
      ['NAME', 'RESPONSIBLE', 'START', 'END', 'STATUS', 'TRIGGER'].map((k) => t(`PLANNING.COL.${k}`)),
      ...this.steps().map((s) => [
        s.name,
        s.responsible,
        s.start_date,
        s.end_date,
        t(`PLANNING.STEP_STATUS.${s.status}`),
        s.trigger ? t(`PLANNING.TRIGGER.${s.trigger}`) : '',
      ]),
    ];
    // French Excel splits CSV on ';', English Excel on ','.
    const csv = toCsv(rows, this.lang() === 'fr' ? ';' : ',');
    const blob = new Blob(['﻿' + csv], { type: 'text/csv;charset=utf-8' });
    saveBlob(blob, `planning_${this.control().control_id}_${localIsoDay(new Date())}.csv`);
  }
}
