import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { NonNullableFormBuilder, ReactiveFormsModule } from '@angular/forms';
import { TranslatePipe } from '@ngx-translate/core';
import { IconComponent } from '../../shared/icon.component';
import { CRITICALITIES, FAMILIES, FREQUENCIES, StepNaming } from '../models/controle.model';
import { ControleCreationService } from '../services/controle-creation.service';
import { DESCRIPTION_MAX, namingErrors, suggestCode, suggestControlId } from '../utils/wizard-rules';

type Field = keyof StepNaming;

/** Step 1: control metadata. Validation comes from namingErrors() (shared with the service). */
@Component({
  selector: 'app-step-naming',
  imports: [ReactiveFormsModule, TranslatePipe, IconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './step-naming.component.html',
  styleUrl: './steps.scss',
})
export class StepNamingComponent {
  /** Set by the wizard after a refused "Next": shows errors on untouched fields too. */
  readonly showErrors = input(false);

  private readonly svc = inject(ControleCreationService);
  protected readonly families = FAMILIES;
  protected readonly criticalities = CRITICALITIES;
  protected readonly frequencies = FREQUENCIES;
  protected readonly descriptionMax = DESCRIPTION_MAX;

  protected readonly form = inject(NonNullableFormBuilder).group({ ...this.svc.definition().naming });
  protected readonly naming = computed(() => this.svc.definition().naming);
  protected readonly errors = computed(() => namingErrors(this.naming()));

  constructor() {
    const c = this.form.controls;
    let previousName = c.name.value;
    // Code and identifier follow the name until the user types something else in them.
    c.name.valueChanges.pipe(takeUntilDestroyed()).subscribe((name) => {
      if (!c.code.value || c.code.value === suggestCode(previousName)) c.code.setValue(suggestCode(name), { emitEvent: false });
      if (!c.controlId.value || c.controlId.value === suggestControlId(previousName)) {
        c.controlId.setValue(suggestControlId(name), { emitEvent: false });
      }
      previousName = name;
    });
    this.form.valueChanges.pipe(takeUntilDestroyed()).subscribe(() => this.svc.updateNaming(this.form.getRawValue()));
  }

  protected show(field: Field): boolean {
    return !!this.errors()[field] && (this.showErrors() || this.form.controls[field].touched);
  }

  protected errorKey(field: Field): string {
    switch (this.errors()[field]) {
      case 'required':
        return 'COMMON.REQUIRED';
      case 'maxlength':
        return 'WIZARD.NAMING.ERR_TOO_LONG';
      default:
        return field === 'code' ? 'WIZARD.NAMING.ERR_CODE' : 'WIZARD.NAMING.ERR_ID';
    }
  }

  /** Uppercase the code as it is typed (the format only allows capitals). */
  protected upperCode(el: HTMLInputElement): void {
    const upper = el.value.toUpperCase();
    if (upper !== el.value) this.form.controls.code.setValue(upper);
  }
}
