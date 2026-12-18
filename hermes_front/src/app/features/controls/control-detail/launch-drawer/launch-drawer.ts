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
import { DryRunResult, InputFileUploaded, RulesSource, SourceReadOptions, ValidateSourceResult } from '../../../../core/models';
import { ToastService } from '../../../../core/toast.service';
import { FORMAT_PIPES } from '../../../../shared/format.pipes';
import { IconComponent } from '../../../../shared/icon.component';
import { MappingCorrectionPanel } from '../../../../shared/mapping-correction-panel/mapping-correction-panel';
import { SpinnerComponent } from '../../../../shared/spinner.component';
import { ControlDetailStore } from '../control-detail.store';
import { errorDetail } from '../panes/pane-utils';
import { ChainPanel, ChainState } from './chain-panel';
import { offersChain } from './od-chain';
import { FileMatch, filesFromDrop, matchFiles } from './source-matching';
import { ENCODINGS, Encoding, SEPARATORS, Separator, SourcePreview, SourcePreviewApi, readOptionsFor } from './source-preview-api';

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
  /** First lines as the run will read them (CSV: also the detected separator). */
  preview?: SourcePreview | null;
  previewOpen?: boolean;
  previewLoading?: boolean;
  previewError?: string | null;
  /** Separator / encoding the user picked in the preview; null = detected or declared. */
  separator?: Separator | null;
  encoding?: Encoding | null;
  /** What the launch sends for this source when it differs from the control (`source_options`). */
  options?: SourceReadOptions | null;
}

/** One file of a multi-file drop and the source it will feed (editable before the upload). */
interface BulkRow {
  file: File;
  match: FileMatch;
  source: string | null;
  manual: boolean;
}

/** Separator → i18n key of its name. */
export const SEPARATOR_KEYS: Record<string, string> = { ',': 'COMMA', ';': 'SEMICOLON', '\t': 'TAB', '|': 'PIPE' };

const storedName = (res: InputFileUploaded): string => res.name;

@Component({
  selector: 'hermes-launch-drawer',
  imports: [CdkTrapFocus, TranslatePipe, IconComponent, SpinnerComponent, MappingCorrectionPanel, ChainPanel, ...FORMAT_PIPES],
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
  private readonly previewApi = inject(SourcePreviewApi);
  private readonly subs = new Map<string, Subscription>();
  private readonly previews = new Map<string, Subscription>();

  protected readonly separators = SEPARATORS;
  protected readonly encodings = ENCODINGS;
  protected readonly separatorKeys = SEPARATOR_KEYS;

  protected readonly accept = Object.keys(INPUT_LIMITS_MB).join(',');
  protected readonly mappingSource = MAPPING_SOURCE;
  protected readonly control = computed(() => this.store.control()!);
  protected readonly controlId = computed(() => this.control().control_id);
  protected readonly hasRulesSource = computed(() => supportsRulesSource(this.controlId()));
  /** OD launch: the categorization asked for at the end of the OD (`null`: not asked). */
  protected readonly offersChain = computed(() => offersChain(this.controlId()));
  protected readonly chain = signal<ChainState | null>(null);
  /** Runs use the rules stored in the application; the mapping file is imported on the Rules tab, not here. */
  protected readonly rulesSource: RulesSource = 'inline';
  /** Categorization rules of the version to run, when it is the loaded one (the champion): 'missing' blocks the run. */
  protected readonly appRules = computed<number | 'missing' | null>(() => {
    if (!this.hasRulesSource() || this.version() !== this.store.definitionVersion()) return null;
    const rules = this.store.definition()?.data_transformation?.params?.['categorization_rules'];
    return Array.isArray(rules) ? rules.length : 'missing';
  });
  /** The selected version when it still exists, else the champion. */
  protected readonly version = computed(() => {
    const selected = this.store.selectedVersion();
    return selected && this.store.versions().includes(selected) ? selected : (this.store.champion() ?? undefined);
  });

  protected readonly sources = computed(() => {
    const c = this.control();
    const optional = new Set(c.optional_source_names ?? []);
    const all = [...new Set([...c.source_names, ...optional])];
    return executionSourceNames(c.control_id, all, this.rulesSource).map((name) => ({ name, required: !optional.has(name) }));
  });
  protected readonly slots = signal<Record<string, SourceSlot>>({});
  protected readonly dragOver = signal<string | null>(null);

  /** Multi-file drop: files waiting for the user to confirm which source each one feeds. */
  protected readonly bulk = signal<BulkRow[] | null>(null);
  protected readonly bulkOver = signal(false);
  protected readonly bulkReady = computed(() => (this.bulk() ?? []).filter((r) => r.source && !r.match.unsupported));
  /** Required sources the dropped files leave without a file (and without an earlier upload). */
  protected readonly bulkMissing = computed(() => {
    const chosen = new Set(this.bulkReady().map((r) => r.source));
    const slots = this.slots();
    return this.sources().filter((s) => s.required && !chosen.has(s.name) && slots[s.name]?.state !== 'ok').map((s) => s.name);
  });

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
      this.appRules() !== 'missing' &&
      visible.every((s) => !s.required || slots[s.name]?.state === 'ok') &&
      visible.every((s) => !slots[s.name] || slots[s.name].state === 'ok') &&
      Object.keys(this.readySources()).length > 0 &&
      (this.chain()?.ready ?? true)
    );
  });

  protected readonly dryRunning = signal(false);
  protected readonly dryRun = signal<DryRunResult | null>(null);
  protected readonly dryRunError = signal<string | null>(null);
  protected readonly launching = signal(false);
  protected readonly launchError = signal<string | null>(null);

  constructor() {
    inject(DestroyRef).onDestroy(() => {
      this.subs.forEach((s) => s.unsubscribe());
      this.previews.forEach((s) => s.unsubscribe());
    });
  }

  protected setVersion(v: string): void {
    this.store.selectedVersion.set(v === this.store.champion() ? null : v);
    this.revalidateAll();
  }

  protected openRulesTab(): void {
    this.closed.emit();
    void this.router.navigate(['/controls', this.controlId(), 'regles']);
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

  // ---------- Several files or a whole folder at once ----------
  protected onBulkPick(event: Event): void {
    const input = event.target as HTMLInputElement;
    const files = [...(input.files ?? [])];
    input.value = '';
    this.startBulk(files);
  }

  protected async onBulkDrop(event: DragEvent): Promise<void> {
    event.preventDefault();
    this.bulkOver.set(false);
    this.startBulk(await filesFromDrop(event.dataTransfer?.items, event.dataTransfer?.files));
  }

  protected onBulkDragOver(event: DragEvent): void {
    event.preventDefault();
    this.bulkOver.set(true);
  }

  private startBulk(all: File[]): void {
    // Hidden system files of a folder (.DS_Store, ~$lock files) are never sources.
    const files = all.filter((f) => !f.name.startsWith('.') && !f.name.startsWith('~$'));
    if (!files.length) return;
    const matches = matchFiles(
      files.map((f) => f.name),
      this.sources().map((s) => s.name),
      Object.keys(INPUT_LIMITS_MB),
    );
    const rows = files.map((file, i) => ({ file, match: matches[i], source: matches[i].source, manual: false }));
    // Recognised files first, then the ones to place by hand, unsupported last.
    const rank = (r: BulkRow) => (r.match.unsupported ? 2 : r.source ? 0 : 1);
    this.bulk.set(rows.sort((a, b) => rank(a) - rank(b) || a.file.name.localeCompare(b.file.name)));
  }

  /** One file per source: giving a source to a file takes it from the file that had it. */
  protected setBulkSource(file: File, source: string): void {
    const value = source || null;
    this.bulk.update((rows) =>
      (rows ?? []).map((r) =>
        r.file === file ? { ...r, source: value, manual: true } : value && r.source === value ? { ...r, source: null, manual: true } : r,
      ),
    );
  }

  protected confirmBulk(): void {
    const rows = this.bulkReady();
    this.bulk.set(null);
    for (const r of rows) this.upload(r.source!, r.file);
  }

  // ---------- Preview of an uploaded file ----------
  protected togglePreview(name: string): void {
    const slot = this.slots()[name];
    if (!slot) return;
    if (slot.previewOpen) return this.patch(name, { previewOpen: false });
    this.patch(name, { previewOpen: true });
    if (!slot.preview) this.loadPreview(name);
  }

  protected setSeparator(name: string, value: string): void {
    this.patch(name, { separator: (value || null) as Separator | null });
    this.loadPreview(name);
  }

  protected setEncoding(name: string, value: string): void {
    this.patch(name, { encoding: (value || null) as Encoding | null });
    this.loadPreview(name);
  }

  /** Also run silently after a CSV is validated: a separator other than the declared one is caught before the launch. */
  private loadPreview(name: string): void {
    const slot = this.slots()[name];
    if (!slot?.filename) return;
    this.previews.get(name)?.unsubscribe();
    this.patch(name, { previewLoading: true, previewError: null });
    this.resetChecks();
    this.previews.set(
      name,
      this.previewApi
        .preview(this.controlId(), {
          source_name: name,
          filename: slot.filename,
          version: this.version(),
          separator: slot.separator ?? null,
          encoding: slot.encoding ?? null,
        })
        .subscribe({
          next: (p) =>
            this.patch(name, { preview: p, previewLoading: false, options: readOptionsFor(p, this.slots()[name]?.encoding ?? null) }),
          error: (e: HttpErrorResponse) =>
            this.patch(name, { previewLoading: false, previewError: errorDetail(e) ?? 'CONTROLS.LAUNCH.PREVIEW_ERROR' }),
        }),
    );
  }

  protected separatorName(sep: string | null | undefined): string {
    return sep != null && SEPARATOR_KEYS[sep] ? `CONTROLS.LAUNCH.SEP.${SEPARATOR_KEYS[sep]}` : 'CONTROLS.LAUNCH.SEP.NONE';
  }

  protected clear(name: string): void {
    this.subs.get(name)?.unsubscribe();
    this.previews.get(name)?.unsubscribe();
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
    const base: SourceSlot = {
      label: file.name,
      filename: null,
      state: 'error',
      validation: null,
      error: null,
      preview: null,
      previewOpen: false,
      previewError: null,
      separator: null,
      encoding: null,
      options: null,
    };
    this.previews.get(name)?.unsubscribe();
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
      rules_source: rulesSourceParam(this.controlId(), this.rulesSource),
    };
  }

  private applyValidation(name: string, v: ValidateSourceResult): void {
    this.patch(name, { state: v.ok ? 'ok' : 'invalid', validation: v, error: null });
    const filename = this.slots()[name]?.filename ?? '';
    if (v.ok && filename.toLowerCase().endsWith('.csv') && !this.slots()[name]?.preview) this.loadPreview(name);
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
    const rulesSource = rulesSourceParam(id, this.rulesSource);
    const ready = this.readySources();
    const slots = this.slots();
    const options = Object.fromEntries(
      Object.keys(ready)
        .filter((name) => slots[name]?.options)
        .map((name) => [name, slots[name].options!]),
    );
    return {
      sources: executionSources(id, ready, rulesSource),
      version: this.version(),
      rules_source: rulesSource,
      ...(Object.keys(options).length ? { source_options: options } : {}),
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
        // Launch only: the dry run checks the OD itself.
        ...(this.offersChain() && this.chain() ? { chain: this.chain()!.request } : {}),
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
