import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { ToastService } from '../../core/toast.service';
import { EmptyStateComponent } from '../../shared/empty-state.component';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { IconComponent, IconName } from '../../shared/icon.component';
import { SpinnerComponent } from '../../shared/spinner.component';
import {
  AdminConsoleApi,
  AdminControl,
  AdminModel,
  AdminOverview,
  AvailableModels,
  GatewayHealth,
  ModelsState,
  PromotionRole,
} from './admin-console.service';

type Tab = 'controls' | 'models' | 'platform' | 'activity';

const ADD_ERRORS: Record<number, string> = { 409: 'CONSOLE.MODELS.ERROR_EXISTS', 422: 'CONSOLE.MODELS.ERROR_INVALID' };

/** Admin console: which controls users see, which chat models are offered, and the platform state. */
@Component({
  selector: 'app-admin-console',
  imports: [RouterLink, ReactiveFormsModule, TranslatePipe, IconComponent, SpinnerComponent, EmptyStateComponent, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './admin-console.component.html',
  styleUrl: './admin-console.component.scss',
})
export class AdminConsoleComponent {
  private readonly api = inject(AdminConsoleApi);
  private readonly toast = inject(ToastService);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly tabs: Tab[] = ['controls', 'models', 'platform', 'activity'];
  protected readonly tabIcons: Record<Tab, IconName> = {
    controls: 'shield-check',
    models: 'sparkles',
    platform: 'settings',
    activity: 'history',
  };
  protected readonly tab = signal<Tab>('controls');
  protected readonly data = signal<AdminOverview | null>(null);
  protected readonly loading = signal(true);
  /** A failed load is an error, never an empty console. */
  protected readonly loadError = signal(false);
  /** Key of the row being saved: a control id, or `model:<key>`. */
  protected readonly saving = signal<string | null>(null);
  protected readonly health = signal<GatewayHealth | null>(null);
  protected readonly addError = signal('');
  protected readonly confirmDelete = signal<string | null>(null);
  protected readonly modelForm = new FormGroup({
    label: new FormControl('', { nonNullable: true, validators: [Validators.required, Validators.maxLength(80)] }),
    modelId: new FormControl('', {
      nonNullable: true,
      validators: [Validators.required, Validators.maxLength(200), Validators.pattern(/^\S+$/)],
    }),
  });
  protected readonly checkingHealth = signal(false);
  protected readonly available = signal<AvailableModels | null>(null);
  /** Suggestions for the gateway ID field, without the models already in the catalogue. */
  protected readonly suggestions = computed(() => {
    const taken = new Set(this.data()?.models.map((m) => m.model_id));
    return (this.available()?.models ?? []).filter((m) => !taken.has(m.model_id));
  });
  /** Last name filled from a suggestion: a name the admin typed is never overwritten. */
  private autoLabel = '';

  protected readonly enabledControls = computed(() => this.data()?.controls.filter((c) => c.enabled).length ?? 0);
  protected readonly enabledModels = computed(() => this.data()?.models.filter((m) => m.enabled).length ?? 0);
  protected readonly stalled = computed(() => this.data()?.running.filter((r) => r.is_stalled).length ?? 0);
  protected readonly switches = computed(() => Object.entries(this.data()?.switches ?? {}));

  constructor() {
    this.load();
    this.checkHealth();
    this.api
      .availableModels()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({ next: (list) => this.available.set(list), error: () => this.available.set(null) });
    this.modelForm.controls.modelId.valueChanges
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((id) => this.fillLabel(id));
  }

  private fillLabel(modelId: string): void {
    const picked = this.available()?.models.find((m) => m.model_id === modelId.trim());
    const label = this.modelForm.controls.label;
    if (!picked || (label.value.trim() && label.value !== this.autoLabel)) return;
    this.autoLabel = picked.label;
    label.setValue(picked.label);
  }

  protected load(): void {
    this.loading.set(true);
    this.loadError.set(false);
    this.api
      .overview()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (overview) => {
          this.data.set(overview);
          this.loading.set(false);
        },
        error: () => {
          this.loadError.set(true);
          this.loading.set(false);
        },
      });
  }

  protected checkHealth(): void {
    this.checkingHealth.set(true);
    this.api
      .gatewayHealth()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (health) => {
          this.health.set(health);
          this.checkingHealth.set(false);
        },
        error: () => {
          this.health.set({ mode: 'gateway', ok: false, detail: 'request_failed', latency_ms: 0 });
          this.checkingHealth.set(false);
        },
      });
  }

  protected readonly promotionRoles: readonly PromotionRole[] = ['controller', 'manager', 'admin'];
  /** Last change of the roles that promote, for the line under the boxes. */
  protected readonly lastPromotionChange = computed(() => this.data()?.promotion?.changes.at(-1) ?? null);

  /** Checks or unchecks a role that may make a version the champion; administrators always may. */
  protected togglePromotionRole(role: PromotionRole): void {
    const current = this.data()?.promotion;
    if (!current || role === 'admin') return;
    const roles = this.promotionRoles.filter((r) => (r === role ? !current.roles.includes(r) : current.roles.includes(r)));
    this.saving.set('promotion');
    this.api
      .setPromotionRoles(roles)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (promotion) => {
          this.patch((d) => ({ ...d, promotion }));
          this.toast.show('CONSOLE.PROMOTION.SAVED', true);
        },
        error: () => this.failed(),
      });
  }

  protected toggleControl(control: AdminControl): void {
    this.saving.set(control.control_id);
    this.api
      .setControlEnabled(control.control_id, !control.enabled)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (saved) => {
          this.patch((d) => ({
            ...d,
            controls: d.controls.map((c) => (c.control_id === saved.control_id ? saved : c)),
          }));
          this.toast.show(saved.enabled ? 'CONSOLE.CONTROL_ENABLED' : 'CONSOLE.CONTROL_DISABLED', true, {
            name: saved.label || saved.control_id,
          });
        },
        error: () => this.failed(),
      });
  }

  protected toggleModel(model: AdminModel): void {
    const current = this.data();
    if (!current) return;
    const enabled = current.models.filter((m) => (m.key === model.key ? !m.enabled : m.enabled)).map((m) => m.key);
    // The default must stay among the offered models; with none left, the server keeps the stored key.
    const fallback = enabled.includes(current.default_model) ? current.default_model : (enabled[0] ?? current.default_model);
    this.saveModels(`model:${model.key}`, enabled, fallback);
  }

  protected setDefault(model: AdminModel): void {
    const current = this.data();
    if (!current || !model.enabled || model.key === current.default_model) return;
    this.saveModels(
      `model:${model.key}`,
      current.models.filter((m) => m.enabled).map((m) => m.key),
      model.key,
    );
  }

  protected addModel(): void {
    if (this.modelForm.invalid) {
      this.modelForm.markAllAsTouched();
      return;
    }
    const { label, modelId } = this.modelForm.getRawValue();
    this.saving.set('model:new');
    this.addError.set('');
    this.api
      .addModel(label.trim(), modelId)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (state) => {
          this.patch((d) => ({ ...d, ...state }));
          this.modelForm.reset();
          this.toast.show('CONSOLE.MODELS.ADDED', true, { name: label.trim() });
        },
        error: (err: { status?: number }) => {
          this.saving.set(null);
          this.addError.set(ADD_ERRORS[err?.status ?? 0] ?? 'COMMON.SAVE_ERROR');
        },
      });
  }

  protected deleteModel(model: AdminModel): void {
    this.confirmDelete.set(null);
    this.saving.set(`model:${model.key}`);
    this.api
      .deleteModel(model.key)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (state) => {
          this.patch((d) => ({ ...d, ...state }));
          this.toast.show('CONSOLE.MODELS.DELETED', true, { name: model.label });
        },
        error: () => this.failed(),
      });
  }

  protected onTabKey(e: KeyboardEvent, index: number): void {
    const step = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const next = this.tabs[(index + step + this.tabs.length) % this.tabs.length];
    this.tab.set(next);
    document.getElementById(`console-tab-${next}`)?.focus();
  }

  private saveModels(key: string, enabled: string[], defaultModel: string): void {
    this.saving.set(key);
    this.api
      .setModels(enabled, defaultModel)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (state: ModelsState) => {
          this.patch((d) => ({ ...d, ...state }));
          this.toast.show('CONSOLE.MODELS_SAVED', true);
        },
        error: () => this.failed(),
      });
  }

  private patch(change: (d: AdminOverview) => AdminOverview): void {
    this.saving.set(null);
    this.data.update((d) => (d ? change(d) : d));
  }

  private failed(): void {
    this.saving.set(null);
    this.toast.show('COMMON.SAVE_ERROR');
  }
}
