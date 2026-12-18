import { CdkTrapFocus } from '@angular/cdk/a11y';
import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, input, output, signal } from '@angular/core';
import { Router } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { Subscription, switchMap } from 'rxjs';
import { Api } from '../../../../core/api';
import {
  MAPPING_SOURCE,
  executionSourceNames,
  executionSources,
  rulesSourceParam,
  supportsRulesSource,
} from '../../../../core/execution-rules-source';
import { PublishedMapping } from '../../../../core/mapping-correction';
import { DryRunResult, InputFileUploaded, RulesSource, ValidateSourceResult } from '../../../../core/models';
import { ToastService } from '../../../../core/toast.service';
import { FORMAT_PIPES } from '../../../../shared/format.pipes';
import { IconComponent } from '../../../../shared/icon.component';
import { MappingCorrectionPanel } from '../../../../shared/mapping-correction-panel/mapping-correction-panel';
import { SpinnerComponent } from '../../../../shared/spinner.component';
import { ControlDetailStore } from '../control-detail.store';
import { errorDetail } from '../panes/pane-utils';

/** Formats accepted by POST /inputs, with its size limits (hermes_back inputs.py: 500 MB for every format). */
export const INPUT_LIMITS_MB: Record<string, number> = {
  '.xlsx': 500,
  '.xlsm': 500,
  '.xlsb': 500,
  '.csv': 500,
  '.dset': 500,
};

type SlotState = 'uploading' | 'validating' | 'ok' | 'invalid' | 'error';

interface SourceSlot {
  /** Original file name chosen by the user. */
  label: string;
  /** Name stored server-side (may differ: duplicates are renamed, .xlsb becomes .csv). */
  filename: string | null;
  state: SlotState;
  validation: ValidateSourceResult | null;
  error: string | null;
}

const storedName = (res: InputFileUploaded): string => res.name;

@Component({
  selector: 'hermes-launch-drawer',
  imports: [CdkTrapFocus, TranslatePipe, IconComponent, SpinnerComponent, MappingCorrectionPanel, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './launch-drawer.html',
  styleUrl: './launch-drawer.scss',
})
export class LaunchDrawerComponent {
  /** `:period` route segment, sent as `period_key`. */
  readonly periodKey = input<string | null>(null);
  readonly closed = output<void>();

  protected readonly store = inject(ControlDetailStore);
  private readonly api = inject(Api);
  private readonly router = inject(Router);
  private readonly toast = inject(ToastService);
  private readonly subs = new Map<string, Subscription>();

  protected readonly accept = Object.keys(INPUT_LIMITS_MB).join(',');
  protected readonly mappingSource = MAPPING_SOURCE;
  protected readonly control = computed(() => this.store.control()!);
  protected readonly controlId = computed(() => this.control().control_id);
  protected readonly hasRulesSource = computed(() => supportsRulesSource(this.controlId()));
  protected readonly rulesSource = signal<RulesSource>('mapping');
  /** The selected version when it still exists, else the champion. */
  protected readonly version = computed(() => {
    const selected = this.store.selectedVersion();
    return selected && this.store.versions().includes(selected) ? selected : (this.store.champion() ?? undefined);
  });

  protected readonly sources = computed(() => {
    const c = this.control();
    const optional = new Set(c.optional_source_names ?? []);
    const all = [...new Set([...c.source_names, ...optional])];
    return executionSourceNames(c.control_id, all, this.rulesSource()).map((name) => ({ name, required: !optional.has(name) }));
  });
  protected readonly slots = signal<Record<string, SourceSlot>>({});
  protected readonly dragOver = signal<string | null>(null);

  protected readonly busy = computed(() =>
    Object.values(this.slots()).some((s) => s.state === 'uploading' || s.state === 'validating'),
  );
  /** Files of the visible sources that passed validation. */
  private readonly readySources = computed(() => {
    const slots = this.slots();
    const files: Record<string, string> = {};
    for (const { name } of this.sources()) {
      const s = slots[name];
      if (s?.state === 'ok' && s.filename) files[name] = s.filename;
    }
    return files;
  });
  /** Required sources still without a valid file: the reason shown beside the disabled Launch. */
  protected readonly missingRequired = computed(() => {
    const slots = this.slots();
    return this.sources().filter((s) => s.required && slots[s.name]?.state !== 'ok').length;
  });
  protected readonly canRun = computed(() => {
    const slots = this.slots();
    const visible = this.sources();
    return (
      !this.busy() &&
      visible.every((s) => !s.required || slots[s.name]?.state === 'ok') &&
      visible.every((s) => !slots[s.name] || slots[s.name].state === 'ok') &&
      Object.keys(this.readySources()).length > 0
    );
  });

  protected readonly dryRunning = signal(false);
  protected readonly dryRun = signal<DryRunResult | null>(null);
  protected readonly dryRunError = signal<string | null>(null);
  protected readonly launching = signal(false);
  protected readonly launchError = signal<string | null>(null);

  constructor() {
    inject(DestroyRef).onDestroy(() => this.subs.forEach((s) => s.unsubscribe()));
  }

  protected setVersion(v: string): void {
    this.store.selectedVersion.set(v === this.store.champion() ? null : v);
    this.revalidateAll();
  }

  protected setRulesSource(v: RulesSource): void {
    this.rulesSource.set(v);
    this.revalidateAll();
  }

  protected onPick(name: string, event: Event): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    input.value = '';
    if (file) this.upload(name, file);
  }

  protected onDrop(name: string, event: DragEvent): void {
    event.preventDefault();
    this.dragOver.set(null);
    const file = event.dataTransfer?.files?.[0];
    if (file) this.upload(name, file);
  }

  protected onDragOver(name: string, event: DragEvent): void {
    event.preventDefault();
    this.dragOver.set(name);
  }

  protected clear(name: string): void {
    this.subs.get(name)?.unsubscribe();
    const { [name]: _removed, ...rest } = this.slots();
    this.slots.set(rest);
    this.resetChecks();
  }

  /** The corrected mapping copy replaces the uploaded file, then is validated again. */
  protected onMappingCorrected(copy: PublishedMapping): void {
    this.toast.success('CONTROLS.LAUNCH.MAPPING_CORRECTED', { name: copy.name });
    this.patch(MAPPING_SOURCE, { label: copy.name, filename: copy.name, state: 'validating', validation: null, error: null });
    this.validate(MAPPING_SOURCE, copy.name);
  }

  private upload(name: string, file: File): void {
    const ext = file.name.slice(file.name.lastIndexOf('.')).toLowerCase();
    const limit = INPUT_LIMITS_MB[ext];
    const base: SourceSlot = { label: file.name, filename: null, state: 'error', validation: null, error: null };
    this.resetChecks();
    if (!limit) return this.patch(name, { ...base, error: 'CONTROLS.LAUNCH.BAD_TYPE' });
    if (file.size > limit * 1024 * 1024) {
      return this.patch(name, { ...base, error: 'CONTROLS.LAUNCH.TOO_BIG' });
    }
    this.patch(name, { ...base, state: 'uploading' });
    this.subs.get(name)?.unsubscribe();
    this.subs.set(
      name,
      this.api
        .uploadInputChunked(file, null, this.controlId())
        .pipe(
          switchMap((res) => {
            const filename = storedName(res);
            this.patch(name, { label: file.name, filename, state: 'validating', validation: null, error: null });
            return this.api.validateSource(this.controlId(), this.validateBody(name, filename));
          }),
        )
        .subscribe({
          next: (v) => this.applyValidation(name, v),
          error: (e: HttpErrorResponse) =>
            this.patch(name, { state: 'error', error: errorDetail(e) ?? 'CONTROLS.LAUNCH.UPLOAD_ERROR' }),
        }),
    );
  }

  private validate(name: string, filename: string): void {
    this.subs.get(name)?.unsubscribe();
    this.subs.set(
      name,
      this.api.validateSource(this.controlId(), this.validateBody(name, filename)).subscribe({
        next: (v) => this.applyValidation(name, v),
        error: (e: HttpErrorResponse) =>
          this.patch(name, { state: 'error', error: errorDetail(e) ?? 'CONTROLS.LAUNCH.VALIDATE_ERROR' }),
      }),
    );
  }

  private validateBody(name: string, filename: string) {
    return {
      source_name: name,
      filename,
      version: this.version(),
      rules_source: rulesSourceParam(this.controlId(), this.rulesSource()),
    };
  }

  private applyValidation(name: string, v: ValidateSourceResult): void {
    this.patch(name, { state: v.ok ? 'ok' : 'invalid', validation: v, error: null });
  }

  /** Version and rules source change what a file must contain. */
  private revalidateAll(): void {
    this.resetChecks();
    const visible = new Set(this.sources().map((s) => s.name));
    for (const [name, slot] of Object.entries(this.slots())) {
      if (!visible.has(name) || !slot.filename || slot.state === 'uploading') continue;
      this.patch(name, { state: 'validating', validation: null, error: null });
      this.validate(name, slot.filename);
    }
  }

  private patch(name: string, change: Partial<SourceSlot>): void {
    const current = this.slots()[name] ?? { label: '', filename: null, state: 'error', validation: null, error: null };
    this.slots.set({ ...this.slots(), [name]: { ...current, ...change } });
  }

  private resetChecks(): void {
    this.dryRun.set(null);
    this.dryRunError.set(null);
    this.launchError.set(null);
  }

  private requestBody() {
    const id = this.controlId();
    const rulesSource = rulesSourceParam(id, this.rulesSource());
    return {
      sources: executionSources(id, this.readySources(), rulesSource),
      version: this.version(),
      rules_source: rulesSource,
    };
  }

  protected runDry(): void {
    this.dryRunning.set(true);
    this.resetChecks();
    this.api.dryRun(this.controlId(), this.requestBody()).subscribe({
      next: (res) => {
        this.dryRunning.set(false);
        this.dryRun.set(res);
      },
      error: (e: HttpErrorResponse) => {
        this.dryRunning.set(false);
        this.dryRunError.set(errorDetail(e) ?? 'CONTROLS.LAUNCH.DRY_RUN_ERROR');
      },
    });
  }

  protected launch(): void {
    this.launching.set(true);
    this.launchError.set(null);
    const date = this.store.controlDate();
    const period = this.periodKey();
    this.api
      .execute(this.controlId(), {
        ...this.requestBody(),
        ...(date ? { control_date: date } : {}),
        ...(period ? { period_key: period } : {}),
      })
      .subscribe({
        next: (res) => {
          this.launching.set(false);
          this.toast.success('CONTROLS.LAUNCH.LAUNCHED', { run: res.run_id });
          // The draft is consumed: nothing left to restore after a lock.
          this.store.controlDate.set('');
          this.store.selectedVersion.set(null);
          void this.router.navigate(['/executions', res.run_id]);
        },
        error: (e: HttpErrorResponse) => {
          this.launching.set(false);
          this.launchError.set(errorDetail(e) ?? 'CONTROLS.LAUNCH.LAUNCH_ERROR');
        },
      });
  }
}
