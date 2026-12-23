import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { CategorizationSteps } from '../../features/executions/execution-detail/categorization-steps.component';
import { FilterReportTable } from '../../features/executions/execution-detail/filter-report.component';
import { chosenSteps, filterReport, runPass2 } from '../../features/executions/execution-detail/fused-gate';
import { FORMAT_PIPES } from '../../shared/format.pipes';

/**
 * What was decided at the gate of a fused run, for the audit: the categorization steps that were chosen, by whom
 * and when, what became of the proposals of pass 2, and what each filter removed from the dropped file to the
 * categorized entries. Draws nothing for a run that has neither.
 */
@Component({
  selector: 'app-audit-step-choice',
  imports: [TranslatePipe, ...FORMAT_PIPES, CategorizationSteps, FilterReportTable],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (chosen(); as c) {
      <section class="card" data-block="steps">
        <header class="card-head">
          <div>
            <h2>{{ 'AUDIT.STEP_CHOICE.TITLE' | translate }}</h2>
            <p class="sub">{{ 'AUDIT.STEP_CHOICE.SUB' | translate }}</p>
          </div>
        </header>
        <hermes-categorization-steps [steps]="c.steps" [byName]="c.byName" [at]="c.at" [pass2]="pass2()" />
      </section>
    }
    @if (filters(); as report) {
      <section class="card" data-block="filters">
        <header class="card-head">
          <div>
            <h2>{{ 'EXECUTIONS.FILTERS.TITLE' | translate }}</h2>
            <p class="sub">{{ 'EXECUTIONS.FILTERS.SUB' | translate: { start: (report.start | hNumber), final: (report.final | hNumber) } }}</p>
          </div>
        </header>
        <hermes-filter-report [report]="report" />
      </section>
    }
  `,
  styles: `
    :host {
      display: contents;
    }
  `,
})
export class AuditStepChoiceComponent {
  /** `transform_metrics` of the audited run. */
  readonly metrics = input<Record<string, unknown> | null | undefined>(null);

  private readonly run = computed(() => ({ transform_metrics: this.metrics() ?? null }));
  protected readonly chosen = computed(() => chosenSteps(this.run()));
  protected readonly pass2 = computed(() => runPass2(this.run()));
  protected readonly filters = computed(() => filterReport(this.run()));
}
