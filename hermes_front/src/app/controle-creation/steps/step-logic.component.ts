import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, input, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { TranslatePipe } from '@ngx-translate/core';
import { finalize } from 'rxjs';
import { Api } from '../../core/api';
import { httpErrorMessage } from '../../loader/services/source-selection.service';
import { EmptyStateComponent } from '../../shared/empty-state.component';
import { IconComponent } from '../../shared/icon.component';
import { SpinnerComponent } from '../../shared/spinner.component';
import { ControleCreationService } from '../services/controle-creation.service';
import { SPEC_MIN, logicErrors } from '../utils/wizard-rules';

/** Step 3: business spec → generated SQL (editable) + identity columns. */
@Component({
  selector: 'app-step-logic',
  imports: [TranslatePipe, IconComponent, SpinnerComponent, EmptyStateComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './step-logic.component.html',
  styleUrl: './steps.scss',
})
export class StepLogicComponent {
  readonly showErrors = input(false);

  protected readonly svc = inject(ControleCreationService);
  private readonly api = inject(Api);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly specMin = SPEC_MIN;
  protected readonly def = this.svc.definition;
  protected readonly logic = computed(() => this.def().logic);
  protected readonly errors = computed(() => logicErrors(this.def()));
  protected readonly generating = signal(false);
  protected readonly genError = signal<string | null>(null);
  protected readonly canGenerate = computed(
    () => !this.generating() && this.logic().businessSpec.trim().length >= SPEC_MIN && this.def().sources.length > 0,
  );

  protected generate(): void {
    if (!this.canGenerate()) return;
    const d = this.def();
    this.generating.set(true);
    this.genError.set(null);
    this.api
      .generateSql({
        business_spec: d.logic.businessSpec.trim(),
        sources: d.sources.map((s) => ({
          alias: s.alias,
          columns: s.columns.map((c) => ({ name: c.name, type: c.type === 'nombre' ? 'float' : 'str' })),
          sample: s.sample,
          row_count: s.rowCount,
        })),
        identity_columns: d.logic.identityColumns,
        control_id: d.naming.controlId || 'control',
      })
      .pipe(
        finalize(() => this.generating.set(false)),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe({
        next: (r) => this.svc.patchLogic({ sql: r.sql_query, sqlRef: r.sql_ref }),
        error: (e: unknown) => this.genError.set(httpErrorMessage(e, 'WIZARD.LOGIC.GEN_ERROR')),
      });
  }

  /** Back to "no transformation": only valid with a single source. */
  protected clearSql(): void {
    this.svc.patchLogic({ sql: '', sqlRef: null });
  }
}
