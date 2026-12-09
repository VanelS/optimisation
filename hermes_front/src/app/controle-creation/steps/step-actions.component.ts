import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { IconComponent, IconName } from '../../shared/icon.component';
import { ACTION_FIELDS, ACTION_TYPES, ActionTrigger, ActionType, WizardAction } from '../models/controle.model';
import { ControleCreationService } from '../services/controle-creation.service';
import { actionErrors, schedulingValid } from '../utils/wizard-rules';

const ICONS: Record<ActionType, IconName> = {
  email: 'send',
  ticket: 'flag',
  pdf_report: 'file',
  webhook: 'globe',
  block: 'lock',
};

/** Step 4: follow-up actions and scheduling. */
@Component({
  selector: 'app-step-actions',
  imports: [TranslatePipe, IconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './step-actions.component.html',
  styleUrl: './steps.scss',
})
export class StepActionsComponent {
  readonly showErrors = input(false);

  protected readonly svc = inject(ControleCreationService);
  protected readonly types = ACTION_TYPES;
  protected readonly fields = ACTION_FIELDS;
  protected readonly icons = ICONS;
  protected readonly triggers: readonly ActionTrigger[] = ['on_ko', 'always'];
  protected readonly actions = computed(() => this.svc.definition().actions);
  protected readonly scheduling = computed(() => this.svc.definition().scheduling);
  protected readonly frequency = computed(() => this.svc.definition().naming.frequency);
  protected readonly errors = computed(() => new Map(this.actions().map((a) => [a.id, actionErrors(a)])));
  protected readonly schedulingOk = computed(() => schedulingValid(this.scheduling()));

  protected error(a: WizardAction, key: string): string | null {
    const e = this.errors().get(a.id)?.[key];
    if (!e || !this.showErrors()) return null;
    return e === 'required' ? 'COMMON.REQUIRED' : `WIZARD.ACTIONS.ERR_${key.toUpperCase()}`;
  }

  protected setTrigger(id: string, value: string): void {
    if (value === 'on_ko' || value === 'always') this.svc.patchAction(id, { trigger: value });
  }

  protected setOffset(value: string): void {
    this.svc.setScheduling({ dueOffsetDays: value === '' ? -1 : Number(value) });
  }
}
