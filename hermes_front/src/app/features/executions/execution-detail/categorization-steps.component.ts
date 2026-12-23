import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { FORMAT_PIPES } from '../../../shared/format.pipes';
import { CATEGORIZATION_STEPS, CategorizationStep, Pass2Outcome } from './fused-gate';

/**
 * The categorization steps of a run whose steps were chosen: which of the six were played, who chose and when,
 * and what became of the proposals of pass 2 (kept, or replaced by a later step).
 */
@Component({
  selector: 'hermes-categorization-steps',
  imports: [TranslatePipe, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<ul class="steps" [attr.aria-label]="'EXECUTIONS.FUSED.CHOSEN_TITLE' | translate">
      @for (s of states(); track s.step) {
        <li class="chip" [class.chip-violet]="s.played" [class.off]="!s.played" [attr.data-step]="s.step" [attr.data-played]="s.played">
          {{ 'EXECUTIONS.FUSED.STEP_CHOICE.' + s.step.toUpperCase() | translate }}
          <span class="sr-only">{{ (s.played ? 'EXECUTIONS.FUSED.PLAYED' : 'EXECUTIONS.FUSED.NOT_PLAYED') | translate }}</span>
        </li>
      }
    </ul>
    <p class="small muted who">
      @if (byName()) {
        {{ 'EXECUTIONS.FUSED.CHOSEN_BY' | translate: { name: byName(), date: (at() | hDateTime) } }}
      } @else if (at()) {
        {{ 'EXECUTIONS.FUSED.CHOSEN_AT' | translate: { date: (at() | hDateTime) } }}
      }
    </p>
    @if (pass2(); as p) {
      <p class="small pass2" data-pass2>
        {{ 'EXECUTIONS.FUSED.PASS2_OUTCOME' | translate: { proposed: (p.proposed | hNumber), kept: (p.kept | hNumber) } }}
        @for (r of p.replaced; track r.step) {
          <span class="replaced">{{
            'EXECUTIONS.FUSED.PASS2_REPLACED' | translate: { count: (r.rows | hNumber), step: stepName(r.step) | translate }
          }}</span>
        }
      </p>
    }`,
  styles: `
    :host {
      display: block;
    }
    .steps {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .off {
      color: var(--muted);
      text-decoration: line-through;
    }
    .who,
    .pass2 {
      margin: var(--space-2) 0 0;
    }
    .replaced::before {
      content: ' · ';
    }
  `,
})
export class CategorizationSteps {
  /** Steps that were played, in their order (`chosenSteps`). */
  readonly steps = input.required<CategorizationStep[]>();
  readonly byName = input<string | null>(null);
  readonly at = input<string | null>(null);
  readonly pass2 = input<Pass2Outcome | null>(null);

  protected readonly states = computed(() => CATEGORIZATION_STEPS.map((step) => ({ step, played: this.steps().includes(step) })));

  /**
   * Label of the step that replaced a proposal. The back names it by its origin, the step id in upper case (`Q1`,
   * `ML`, `AI`); an origin this screen does not know is shown as the back names it.
   */
  protected stepName(origin: string): string {
    const known = (CATEGORIZATION_STEPS as readonly string[]).includes(origin.toLowerCase());
    return known ? `EXECUTIONS.FUSED.STEP_CHOICE.${origin.toUpperCase()}` : origin;
  }
}
