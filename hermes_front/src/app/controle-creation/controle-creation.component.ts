import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, DestroyRef, computed, effect, inject, signal, untracked } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Router } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { finalize } from 'rxjs';
import { Api } from '../core/api';
import { ToastService } from '../core/toast.service';
import { LoaderPageComponent } from '../loader/loader-page/loader-page.component';
import { DatasetStoreService } from '../loader/services/dataset-store.service';
import { httpErrorMessage } from '../loader/services/source-selection.service';
import { SessionCoordinator } from '../services/session-coordinator';
import { IconComponent } from '../shared/icon.component';
import { SpinnerComponent } from '../shared/spinner.component';
import { ControleCreationService } from './services/controle-creation.service';
import { StepActionsComponent } from './steps/step-actions.component';
import { StepLogicComponent } from './steps/step-logic.component';
import { StepNamingComponent } from './steps/step-naming.component';
import { toControlJson } from './utils/control-serializer';
import { shouldSyncSources, toWizardSources } from './utils/wizard-rules';

const STEPS = [
  { label: 'WIZARD.STEPS.NAME', title: 'WIZARD.NAMING.TITLE', sub: 'WIZARD.NAMING.SUB' },
  { label: 'WIZARD.STEPS.INGESTION', title: 'WIZARD.INGESTION.TITLE', sub: 'WIZARD.INGESTION.SUB' },
  { label: 'WIZARD.STEPS.LOGIC', title: 'WIZARD.LOGIC.TITLE', sub: 'WIZARD.LOGIC.SUB' },
  { label: 'WIZARD.STEPS.ACTIONS', title: 'WIZARD.ACTIONS.STEP_TITLE', sub: 'WIZARD.ACTIONS.STEP_SUB' },
] as const;

/** /parametres — 4-step control creation wizard. */
@Component({
  selector: 'app-controle-creation',
  imports: [
    TranslatePipe,
    IconComponent,
    SpinnerComponent,
    LoaderPageComponent,
    StepNamingComponent,
    StepLogicComponent,
    StepActionsComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './controle-creation.component.html',
  styleUrl: './controle-creation.component.scss',
})
export class ControleCreationComponent {
  protected readonly svc = inject(ControleCreationService);
  private readonly datasets = inject(DatasetStoreService);
  private readonly api = inject(Api);
  private readonly router = inject(Router);
  private readonly toast = inject(ToastService);
  private readonly session = inject(SessionCoordinator);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly steps = STEPS;
  protected readonly step = this.svc.currentStep;
  protected readonly current = computed(() => STEPS[this.step()]);
  protected readonly last = STEPS.length - 1;
  /** Errors of the current step are shown on every field after a refused "Next". */
  protected readonly showErrors = signal(false);
  protected readonly creating = signal(false);
  protected readonly createError = signal<{ key: string; params?: Record<string, string> } | null>(null);

  constructor() {
    // Validated loader datasets are the control's sources (the loader is embedded in step 2).
    let hadDatasets = false;
    effect(() => {
      const datasets = this.datasets.datasets();
      if (!shouldSyncSources(datasets.length, hadDatasets)) return;
      hadDatasets = datasets.length > 0;
      const sources = toWizardSources(datasets);
      untracked(() => this.svc.setSources(sources));
    });
  }

  protected goTo(index: number): void {
    if (index >= this.step()) return;
    this.showErrors.set(false);
    this.svc.goTo(index);
  }

  protected previous(): void {
    this.goTo(this.step() - 1);
  }

  protected next(): void {
    if (!this.svc.canAdvance()) {
      this.showErrors.set(true);
      return;
    }
    this.showErrors.set(false);
    this.svc.goTo(this.step() + 1);
  }

  protected create(): void {
    if (this.creating()) return;
    const firstInvalid = this.svc.stepValid().findIndex((ok) => !ok);
    if (firstInvalid !== -1) {
      this.svc.goTo(firstInvalid);
      this.showErrors.set(true);
      return;
    }
    const def = this.svc.definition();
    const id = def.naming.controlId;
    this.creating.set(true);
    this.createError.set(null);
    this.api
      .createControl(id, toControlJson(def))
      .pipe(
        finalize(() => this.creating.set(false)),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe({
        next: (res) => {
          this.svc.reset();
          this.datasets.reset();
          this.session.clearDraft('control-creation');
          this.session.clearDraft('dataset-store');
          this.toast.success('WIZARD.CREATED', { id: res.control_id, version: res.version });
          void this.router.navigate(['/controls', res.control_id, 'synthese']);
        },
        error: (e: unknown) => {
          if (e instanceof HttpErrorResponse && e.status === 409) {
            this.createError.set({ key: 'WIZARD.ERR_EXISTS', params: { id } });
          } else {
            this.createError.set({ key: httpErrorMessage(e, 'WIZARD.ERR_CREATE') });
          }
        },
      });
  }
}
