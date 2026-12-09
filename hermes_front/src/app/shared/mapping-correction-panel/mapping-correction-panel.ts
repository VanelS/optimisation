import { CdkTrapFocus } from '@angular/cdk/a11y';
import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { Subscription } from 'rxjs';
import { Api } from '../../core/api';
import { Json } from '../../core/models';
import {
  MAX_ASSISTANCE_BATCH,
  MappingAssistanceResponse,
  MappingAssistanceResult,
  MappingContext,
  MappingDiagnostic,
  MappingDiagnosticsResponse,
  PublishedMapping,
  summarizeMappingErrors,
} from '../../core/mapping-correction';
import { IconComponent } from '../icon.component';
import { SpinnerComponent } from '../spinner.component';
import { MappingDraftStore } from './mapping-draft-store';

const detailOf = (e: HttpErrorResponse): string | null => {
  const d = (e.error as { detail?: unknown } | null)?.detail;
  if (typeof d === 'string') return d;
  const msg = (d as { message?: unknown } | null)?.message;
  return typeof msg === 'string' ? msg : null;
};

let nextId = 0;

/**
 * Lists invalid categorization-mapping formulas, asks the AI to explain them (five at a time),
 * lets the user edit each formula, then publishes a corrected copy (the original file is untouched).
 * Context: an uploaded `filename` (+ `version`) or a failed `runId`.
 */
@Component({
  selector: 'app-mapping-correction-panel',
  imports: [TranslatePipe, IconComponent, SpinnerComponent, CdkTrapFocus],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './mapping-correction-panel.html',
  styleUrl: './mapping-correction-panel.scss',
})
export class MappingCorrectionPanel {
  readonly controlId = input.required<string>();
  readonly filename = input<string | null>(null);
  readonly version = input<string | null>(null);
  readonly runId = input<string | null>(null);
  readonly published = output<PublishedMapping>();

  private readonly api = inject(Api);
  private readonly draftStore = inject(MappingDraftStore);
  protected readonly id = `mapping-${nextId++}`;

  protected readonly loading = signal(false);
  protected readonly loadError = signal<string | null>(null);
  protected readonly result = signal<MappingDiagnosticsResponse | null>(null);
  protected readonly assistance = signal(new Map<string, MappingAssistanceResult>());
  protected readonly asking = signal(false);
  protected readonly askError = signal<string | null>(null);
  protected readonly drafts = signal(new Map<string, string>());
  protected readonly editing = signal<MappingDiagnostic | null>(null);
  protected readonly editText = signal('');
  protected readonly confirmed = signal(false);
  protected readonly publishing = signal(false);
  protected readonly publishError = signal<string | null>(null);
  private sub?: Subscription;

  private readonly context = computed<MappingContext | null>(() => {
    const runId = this.runId();
    if (runId) return { run_id: runId };
    const filename = this.filename();
    if (!filename) return null;
    const version = this.version();
    return version ? { filename, version } : { filename };
  });
  protected readonly diagnostics = computed(() => this.result()?.diagnostics ?? []);
  protected readonly summary = computed(() => summarizeMappingErrors(this.diagnostics()));
  protected readonly unexplained = computed(() => this.diagnostics().filter((d) => !this.assistance().has(d.diagnostic_id)));
  protected readonly nextBatch = computed(() => Math.min(MAX_ASSISTANCE_BATCH, this.unexplained().length));
  private readonly draftKey = computed(() => `${this.controlId()}:${this.result()?.source_sha256 ?? ''}`);

  constructor() {
    effect(() => {
      const ctx = this.context();
      untracked(() => this.load(ctx));
    });
  }

  protected reload(): void {
    this.load(this.context());
  }

  private load(ctx: MappingContext | null): void {
    this.sub?.unsubscribe();
    this.result.set(null);
    this.assistance.set(new Map());
    this.confirmed.set(false);
    this.publishError.set(null);
    this.loadError.set(null);
    if (!ctx) return;
    this.loading.set(true);
    this.sub = this.api.mappingDiagnostics<MappingDiagnosticsResponse>(this.controlId(), ctx as Json).subscribe({
      next: (res) => {
        this.loading.set(false);
        this.result.set(res);
        const known = new Set(res.diagnostics.map((d) => d.diagnostic_id));
        this.drafts.set(new Map([...this.draftStore.read(this.draftKey())].filter(([k]) => known.has(k))));
      },
      error: (e: HttpErrorResponse) => {
        this.loading.set(false);
        this.loadError.set(detailOf(e) ?? 'CONTROLS.MAPPING.LOAD_ERROR');
      },
    });
  }

  protected askNext(): void {
    const res = this.result();
    const ids = this.unexplained()
      .slice(0, MAX_ASSISTANCE_BATCH)
      .map((d) => d.diagnostic_id);
    if (!res || !ids.length) return;
    this.asking.set(true);
    this.askError.set(null);
    const body = { ...this.context(), expected_sha256: res.source_sha256, diagnostic_ids: ids };
    this.api.mappingAssistance<MappingAssistanceResponse>(this.controlId(), body).subscribe({
      next: (out) => {
        this.asking.set(false);
        const next = new Map(this.assistance());
        out.results.forEach((r) => next.set(r.diagnostic_id, r));
        this.assistance.set(next);
      },
      error: (e: HttpErrorResponse) => {
        this.asking.set(false);
        if (e.status === 409) return this.sourceChanged();
        this.askError.set(detailOf(e) ?? 'CONTROLS.MAPPING.ASSIST_ERROR');
      },
    });
  }

  protected suggestion(d: MappingDiagnostic): string | null {
    const a = this.assistance().get(d.diagnostic_id);
    return a?.status === 'suggestion_valid' ? a.suggested_formula : null;
  }

  protected openEdit(d: MappingDiagnostic): void {
    this.editText.set(this.drafts().get(d.diagnostic_id) ?? this.suggestion(d) ?? d.original_formula);
    this.editing.set(d);
  }

  protected saveEdit(): void {
    const d = this.editing();
    if (!d) return;
    this.setDraft(d, this.editText().trim());
    this.editing.set(null);
  }

  protected setDraft(d: MappingDiagnostic, formula: string | null): void {
    const next = new Map(this.drafts());
    if (formula && formula !== d.original_formula) next.set(d.diagnostic_id, formula);
    else next.delete(d.diagnostic_id);
    this.drafts.set(next);
    this.confirmed.set(false);
    this.draftStore.write(this.draftKey(), next);
  }

  protected publish(): void {
    const res = this.result();
    if (!res || !this.drafts().size || !this.confirmed()) return;
    this.publishing.set(true);
    this.publishError.set(null);
    const body = {
      ...this.context(),
      expected_sha256: res.source_sha256,
      compiler_version: res.compiler_version,
      confirmed: true,
      corrections: [...this.drafts()].map(([diagnostic_id, formula]) => ({ diagnostic_id, formula })),
    };
    this.api.correctMapping(this.controlId(), body).subscribe({
      next: (copy) => {
        this.publishing.set(false);
        this.draftStore.write(this.draftKey(), new Map());
        this.published.emit(copy as unknown as PublishedMapping);
      },
      error: (e: HttpErrorResponse) => {
        this.publishing.set(false);
        if (e.status === 409) return this.sourceChanged();
        this.publishError.set(detailOf(e) ?? 'CONTROLS.MAPPING.PUBLISH_ERROR');
      },
    });
  }

  /** 409: the file or compiler changed under us; diagnostics must be renewed. */
  private sourceChanged(): void {
    this.reload();
    this.loadError.set(null);
    this.askError.set('CONTROLS.MAPPING.SOURCE_CHANGED');
  }
}
