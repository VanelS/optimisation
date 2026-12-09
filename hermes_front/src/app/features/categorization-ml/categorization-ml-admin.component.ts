import { A11yModule } from '@angular/cdk/a11y';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  WritableSignal,
  computed,
  inject,
  signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { TranslatePipe } from '@ngx-translate/core';
import { Observable, catchError, finalize, forkJoin, interval, map, of } from 'rxjs';
import { saveBlob } from '../../core/api';
import { fmtPct } from '../../core/format';
import { SourcesApiService } from '../../core/api/sources-api.service';
import { ToastService } from '../../core/toast.service';
import { EmptyStateComponent } from '../../shared/empty-state.component';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { IconComponent, IconName } from '../../shared/icon.component';
import { SpinnerComponent } from '../../shared/spinner.component';
import { StatusBadgeComponent } from '../../shared/status-badge.component';
import {
  ML_FEATURES,
  ML_IMPORT_KINDS,
  ML_MAX_BYTES,
  ML_MODES,
  ML_POLL_MS,
  ML_SEED_MAX,
  MlCampaign,
  MlDataset,
  MlDeployment,
  MlDeploymentEvent,
  MlDrift,
  MlImportKind,
  MlJob,
  MlModel,
  MlPreview,
  isActiveJob,
  parseCampaign,
  parseDataset,
  parseDeployment,
  parseDeploymentEvent,
  parseDrift,
  parseJob,
  parseList,
  parseMlJson,
  parseModel,
  parsePreview,
  validateMlFile,
} from './categorization-ml.model';

type Tab = 'data' | 'training' | 'models' | 'deployment' | 'drift';
type Blocked = 'forbidden' | 'disabled' | null;

export interface MlError {
  key: string;
  /** Server detail, shown for validation/conflict errors only. */
  detail: string | null;
}
interface Remote<T> {
  data: T;
  loading: boolean;
  error: MlError | null;
}
const remote = <T>(data: T): Remote<T> => ({ data, loading: false, error: null });

const ERROR_KEYS: Record<number, string> = {
  0: 'ML.ERRORS.NETWORK',
  400: 'ML.ERRORS.INVALID',
  403: 'ML.ERRORS.FORBIDDEN',
  404: 'ML.ERRORS.NOT_FOUND',
  409: 'ML.ERRORS.CONFLICT',
  413: 'ML.IMPORT.ERROR_SIZE',
  422: 'ML.ERRORS.INVALID',
  503: 'ML.ERRORS.DISABLED',
};

export function mlError(err: unknown): MlError {
  const e = err as { status?: number; error?: { detail?: unknown } } | null;
  const status = e?.status ?? 0;
  const raw = e?.error?.detail;
  const d = raw && typeof raw === 'object' ? (raw as Record<string, unknown>) : null;
  const detail = typeof raw === 'string' ? raw : String(d?.['message'] ?? d?.['code'] ?? '');
  return {
    key: ERROR_KEYS[status] ?? 'ML.ERRORS.GENERIC',
    detail: [400, 409, 422].includes(status) && detail ? detail : null,
  };
}

const int = Validators.pattern(/^\d+$/);

/** ML categorization admin console (FRONTEND.md §5.10). Admin role only; the server may disable it (503). */
@Component({
  selector: 'app-categorization-ml-admin',
  imports: [
    A11yModule,
    ReactiveFormsModule,
    TranslatePipe,
    IconComponent,
    SpinnerComponent,
    EmptyStateComponent,
    StatusBadgeComponent,
    ...FORMAT_PIPES,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './categorization-ml-admin.component.html',
  styleUrl: './categorization-ml-admin.component.scss',
})
export class CategorizationMlAdminComponent {
  private readonly api = inject(SourcesApiService);
  private readonly toast = inject(ToastService);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly tabs: Tab[] = ['data', 'training', 'models', 'deployment', 'drift'];
  protected readonly tabIcons: Record<Tab, IconName> = {
    data: 'database',
    training: 'zap',
    models: 'layers',
    deployment: 'shield-check',
    drift: 'trend',
  };
  protected readonly kinds = ML_IMPORT_KINDS;
  protected readonly featureCount = ML_FEATURES.length;
  protected readonly maxBytes = ML_MAX_BYTES;
  protected readonly tab = signal<Tab>('data');
  protected readonly blocked = signal<Blocked>(null);

  protected readonly datasets = signal(remote<MlDataset[]>([]));
  protected readonly campaigns = signal(remote<MlCampaign[]>([]));
  protected readonly jobs = signal(remote<MlJob[]>([]));
  protected readonly models = signal(remote<MlModel[]>([]));
  protected readonly deployment = signal(remote<MlDeployment | null>(null));
  protected readonly history = signal(remote<MlDeploymentEvent[]>([]));
  protected readonly activeJobs = computed(() => this.jobs().data.filter(isActiveJob).length);

  // ---- Import ----
  protected readonly importKind = signal<MlImportKind>('full');
  protected readonly file = signal<{ name: string; size: number } | null>(null);
  protected readonly fileError = signal('');
  protected readonly dragOver = signal(false);
  protected readonly preview = signal(remote<MlPreview | null>(null));
  protected readonly importing = signal(false);
  protected readonly importError = signal<MlError | null>(null);
  private payload: unknown = null;

  // ---- Training ----
  protected readonly launchForm = new FormGroup({
    dataset_id: new FormControl('', { nonNullable: true, validators: [Validators.required] }),
    seed: new FormControl(17, {
      nonNullable: true,
      validators: [Validators.required, Validators.min(0), Validators.max(ML_SEED_MAX), int],
    }),
  });
  protected readonly launching = signal(false);
  protected readonly launchError = signal<MlError | null>(null);
  private polling = false;

  // ---- Models ----
  protected readonly modelDetail = signal(remote<MlModel | null>(null));
  protected readonly detailOpen = signal(false);
  protected readonly compareForm = new FormGroup({
    baseline: new FormControl('', { nonNullable: true, validators: [Validators.required] }),
    candidate: new FormControl('', { nonNullable: true, validators: [Validators.required] }),
  });
  protected readonly comparison = signal(remote<unknown>(null));
  protected readonly comparisonJson = computed(() =>
    this.comparison().data === null ? '' : JSON.stringify(this.comparison().data, null, 2),
  );
  protected readonly compareSame = signal(false);

  // ---- Deployment ----
  protected readonly promoteForm = new FormGroup({
    model_id: new FormControl('', { nonNullable: true, validators: [Validators.required] }),
    mode: new FormControl<'shadow' | 'assist'>('shadow', { nonNullable: true }),
  });
  protected readonly confirm = signal<'promote' | 'rollback' | null>(null);
  protected readonly deploying = signal(false);
  protected readonly deployError = signal<MlError | null>(null);

  // ---- Drift ----
  protected readonly driftForm = new FormGroup({
    campaign_id: new FormControl('', { nonNullable: true, validators: [Validators.required] }),
    baseline_campaign_id: new FormControl('', { nonNullable: true }),
    min_support: new FormControl(30, {
      nonNullable: true,
      validators: [Validators.required, Validators.min(1), int],
    }),
  });
  protected readonly drift = signal(remote<MlDrift | null>(null));

  constructor() {
    this.reloadAll();
    interval(ML_POLL_MS)
      .pipe(takeUntilDestroyed())
      .subscribe(() => this.pollJobs());
  }

  protected reloadAll(): void {
    this.blocked.set(null);
    this.loadDatasets();
    this.loadCampaigns();
    this.loadJobs();
    this.loadModels();
    this.loadDeployment();
  }
  protected loadDatasets(): void {
    this.fetch(this.datasets, this.api.mlDatasets$<unknown>(), (r) => parseList(r, parseDataset));
  }
  protected loadCampaigns(): void {
    this.fetch(this.campaigns, this.api.mlCampaigns$<unknown>(), (r) => parseList(r, parseCampaign));
  }
  protected loadJobs(): void {
    this.fetch(this.jobs, this.api.mlJobs$<unknown>(), (r) => parseList(r, parseJob));
  }
  protected loadModels(): void {
    this.fetch(this.models, this.api.mlModels$<unknown>(), (r) => parseList(r, parseModel));
  }
  protected loadDeployment(): void {
    this.fetch(this.deployment, this.api.mlDeployment$<unknown>(), parseDeployment);
    this.fetch(this.history, this.api.mlHistory$<unknown>(), (r) =>
      parseList(r, parseDeploymentEvent),
    );
  }

  // ---- Import ----

  protected setKind(kind: MlImportKind): void {
    this.importKind.set(kind);
    this.importError.set(null);
    if (this.payload !== null) this.runPreview();
  }

  protected onDrop(e: DragEvent): void {
    e.preventDefault();
    this.dragOver.set(false);
    void this.onFile(e.dataTransfer?.files ?? null);
  }

  protected async onFile(files: FileList | null, input?: HTMLInputElement): Promise<void> {
    const f = files?.[0];
    if (input) input.value = ''; // the same file can be picked again after a fix
    if (!f) return;
    this.resetImport();
    this.file.set({ name: f.name, size: f.size });
    const invalid = validateMlFile(f);
    if (invalid) return this.fileError.set(invalid);
    const parsed = parseMlJson(await f.text());
    if (!parsed) return this.fileError.set('ML.IMPORT.ERROR_JSON');
    this.payload = parsed;
    this.runPreview();
  }

  protected confirmImport(): void {
    if (this.payload === null || this.importing()) return;
    const body = { payload: this.payload };
    const kind = this.importKind();
    const call =
      kind === 'full'
        ? this.api.mlImport$<unknown>(body)
        : kind === 'campaigns'
          ? this.api.mlCampaignImport$<unknown>(body)
          : this.api.mlLabelsImport$<unknown>(body);
    this.importing.set(true);
    this.importError.set(null);
    call
      .pipe(
        finalize(() => this.importing.set(false)),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe({
        next: (raw) => {
          const dataset = parseDataset(raw);
          this.toast.show('ML.IMPORT.DONE', true, { id: dataset?.dataset_id ?? '' });
          this.resetImport();
          this.loadDatasets();
          if (kind === 'campaigns') this.loadCampaigns();
        },
        error: (err: unknown) => {
          this.checkBlocked(err);
          this.importError.set(mlError(err));
        },
      });
  }

  protected resetImport(): void {
    this.payload = null;
    this.file.set(null);
    this.fileError.set('');
    this.importError.set(null);
    this.preview.set(remote(null));
  }

  private runPreview(): void {
    this.fetch(
      this.preview,
      this.api.mlPreview$<unknown>({ kind: this.importKind(), payload: this.payload }),
      parsePreview,
    );
  }

  // ---- Training ----

  protected launch(): void {
    if (this.launchForm.invalid) return this.launchForm.markAllAsTouched();
    const { dataset_id, seed } = this.launchForm.getRawValue();
    this.launching.set(true);
    this.launchError.set(null);
    this.api
      .mlLaunch$<unknown>(dataset_id, Number(seed))
      .pipe(
        finalize(() => this.launching.set(false)),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe({
        next: (raw) => {
          const job = parseJob(raw);
          if (job) this.upsertJobs([job], true);
          else this.loadJobs();
          this.toast.show('ML.TRAINING.LAUNCHED', true);
        },
        error: (err: unknown) => {
          this.checkBlocked(err);
          this.launchError.set(mlError(err));
        },
      });
  }

  /** Polls each queued/running job; a finished job refreshes the models list. */
  private pollJobs(): void {
    const active = this.jobs().data.filter(isActiveJob);
    if (!active.length || this.polling || this.blocked()) return;
    this.polling = true;
    forkJoin(
      active.map((j) =>
        this.api.mlJob$<unknown>(j.job_id).pipe(
          map(parseJob),
          catchError(() => of(null)),
        ),
      ),
    )
      .pipe(
        finalize(() => (this.polling = false)),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe((updates) => {
        const fresh = updates.filter((j): j is MlJob => j !== null);
        this.upsertJobs(fresh, false);
        const finished = fresh.filter((j) => !isActiveJob(j));
        if (finished.some((j) => j.status === 'succeeded')) {
          this.loadModels();
          this.toast.show('ML.TRAINING.SUCCEEDED', true);
        } else if (finished.some((j) => j.status === 'failed')) {
          this.toast.show('ML.TRAINING.FAILED');
        }
      });
  }

  private upsertJobs(fresh: MlJob[], prepend: boolean): void {
    this.jobs.update((r) => {
      const rest = r.data.filter((j) => !fresh.some((f) => f.job_id === j.job_id));
      const merged = prepend
        ? [...fresh, ...rest]
        : r.data.map((j) => fresh.find((f) => f.job_id === j.job_id) ?? j);
      return { ...r, data: merged };
    });
  }

  // ---- Models ----

  protected openModel(id: string): void {
    this.detailOpen.set(true);
    this.modelDetail.set(remote(null));
    this.fetch(this.modelDetail, this.api.mlModel$<unknown>(id), parseModel);
  }
  protected closeModel(): void {
    this.detailOpen.set(false);
  }

  protected compare(): void {
    if (this.compareForm.invalid) return this.compareForm.markAllAsTouched();
    const { baseline, candidate } = this.compareForm.getRawValue();
    this.compareSame.set(baseline === candidate);
    if (baseline === candidate) return;
    this.fetch(
      this.comparison,
      this.api.mlComparison$<unknown>({ baseline_model_id: baseline, candidate_model_id: candidate }),
      (r) => r,
    );
  }

  protected downloadComparison(): void {
    const { baseline, candidate } = this.compareForm.getRawValue();
    saveBlob(
      new Blob([this.comparisonJson()], { type: 'application/json' }),
      `ml-comparison-${baseline}-vs-${candidate}.json`,
    );
  }

  // ---- Deployment ----

  protected askPromote(): void {
    if (this.promoteForm.invalid) return this.promoteForm.markAllAsTouched();
    this.deployError.set(null);
    this.confirm.set('promote');
  }
  protected askRollback(): void {
    this.deployError.set(null);
    this.confirm.set('rollback');
  }
  protected closeConfirm(): void {
    if (!this.deploying()) this.confirm.set(null);
  }

  protected runDeploy(): void {
    const action = this.confirm();
    if (!action || this.deploying()) return;
    // The version guards against acting on a deployment someone else changed meanwhile (409).
    const expected_version = this.deployment().data?.version ?? null;
    const call =
      action === 'promote'
        ? this.api.mlPromote$<unknown>({ ...this.promoteForm.getRawValue(), expected_version })
        : this.api.mlRollback$<unknown>({ expected_version });
    this.deploying.set(true);
    this.deployError.set(null);
    call
      .pipe(
        finalize(() => this.deploying.set(false)),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe({
        next: (raw) => {
          this.deployment.set(remote(parseDeployment(raw)));
          this.confirm.set(null);
          this.toast.show(action === 'promote' ? 'ML.DEPLOY.PROMOTED' : 'ML.DEPLOY.ROLLED_BACK', true);
          this.fetch(this.history, this.api.mlHistory$<unknown>(), (r) =>
            parseList(r, parseDeploymentEvent),
          );
        },
        error: (err: unknown) => {
          this.checkBlocked(err);
          this.deployError.set(mlError(err));
        },
      });
  }

  // ---- Drift ----

  protected runDrift(): void {
    if (this.driftForm.invalid) return this.driftForm.markAllAsTouched();
    const { campaign_id, baseline_campaign_id, min_support } = this.driftForm.getRawValue();
    this.fetch(
      this.drift,
      this.api.mlDrift$<unknown>({
        campaign_id,
        baseline_campaign_id: baseline_campaign_id || undefined,
        min_support: Number(min_support),
      }),
      parseDrift,
    );
  }

  // ---- Helpers ----

  protected onTabKey(e: KeyboardEvent, index: number): void {
    const step = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const next = (index + step + this.tabs.length) % this.tabs.length;
    this.tab.set(this.tabs[next]);
    document.getElementById(`ml-tab-${this.tabs[next]}`)?.focus();
  }

  protected modeKey(mode: string): string {
    return (ML_MODES as readonly string[]).includes(mode) ? `ML.MODES.${mode}` : mode;
  }
  protected pct(v: number | null): string {
    return v === null ? '—' : fmtPct(v * 100);
  }

  private fetch<T>(
    target: WritableSignal<Remote<T>>,
    source: Observable<unknown>,
    parse: (raw: unknown) => T,
  ): void {
    target.update((r) => ({ ...r, loading: true, error: null }));
    source.pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: (raw) => target.set(remote(parse(raw))),
      error: (err: unknown) => {
        this.checkBlocked(err);
        target.update((r) => ({ ...r, loading: false, error: mlError(err) }));
      },
    });
  }

  /** 403 (not an admin) and 503 (ML administration disabled) make the whole console unusable. */
  private checkBlocked(err: unknown): void {
    const status = (err as { status?: number } | null)?.status;
    if (status === 403) this.blocked.set('forbidden');
    else if (status === 503) this.blocked.set('disabled');
  }
}
