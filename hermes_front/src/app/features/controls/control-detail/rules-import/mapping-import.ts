import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, input, output, signal } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { Subscription, switchMap, tap } from 'rxjs';
import { Api } from '../../../../core/api';
import { PublishedMapping } from '../../../../core/mapping-correction';
import { ControlVersionResponse } from '../../../../core/models';
import { AuthService } from '../../../../services/auth.service';
import { FORMAT_PIPES } from '../../../../shared/format.pipes';
import { IconComponent } from '../../../../shared/icon.component';
import { MappingCorrectionPanel } from '../../../../shared/mapping-correction-panel/mapping-correction-panel';
import { ConfirmDialogComponent } from '../confirm-dialog';
import { errorDetail } from '../panes/pane-utils';
import { CategorizationImportPreview, ImportMode, MappingDiagnostic, RulesImportApi, importError } from './rules-import-api';

/** Formats of a mapping file (an .xlsb is converted by the upload; formulas are text in cells). */
const ACCEPT = '.xlsx,.xlsm,.xlsb,.csv';
/** Rows of the difference and of the rule list shown before "show all". */
const FIRST_ROWS = 20;

type Phase = 'idle' | 'uploading' | 'compiling' | 'preview' | 'saving' | 'done';

/**
 * Rules page of the categorization control: the mapping file becomes the rules of a new version.
 * Upload, compile (preview with the difference against the champion), save, optionally promote, roll back.
 * The file either replaces the champion's rules or is merged into them; each choice has its own preview.
 * Formulas that do not compile open the AI correction panel; its corrected copy is previewed in turn.
 */
@Component({
  selector: 'hermes-mapping-import',
  imports: [TranslatePipe, IconComponent, ConfirmDialogComponent, MappingCorrectionPanel, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './mapping-import.html',
  styleUrl: './mapping-import.scss',
})
export class MappingImport {
  private readonly api = inject(Api);
  private readonly importApi = inject(RulesImportApi);
  private readonly auth = inject(AuthService);

  readonly controlId = input.required<string>();
  readonly champion = input<string | null>(null);
  /** A new version was saved (promoted or not): the parent refreshes the control. */
  readonly imported = output<ControlVersionResponse>();
  /** The previous champion was restored. */
  readonly restored = output<ControlVersionResponse>();

  protected readonly accept = ACCEPT;
  protected readonly firstRows = FIRST_ROWS;
  protected readonly phase = signal<Phase>('idle');
  protected readonly over = signal(false);
  protected readonly fileName = signal<string | null>(null);
  /** Name of the uploaded file on the server (data/inputs), what the correction panel works on. */
  protected readonly storedName = signal<string | null>(null);
  protected readonly preview = signal<CategorizationImportPreview | null>(null);
  protected readonly mode = signal<ImportMode>('replace');
  /** True while the preview of the other mode is computed: the current one stays on screen. */
  protected readonly switching = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly diagnostics = signal<MappingDiagnostic[]>([]);
  protected readonly showAllDiff = signal(false);
  protected readonly showRules = signal(false);
  protected readonly confirming = signal<'save' | 'restore' | null>(null);
  protected readonly result = signal<{ version: string; champion: boolean; previous: string | null } | null>(null);

  /** Promoting imported rules, and restoring the previous champion, is for managers and administrators. */
  protected readonly canPromote = computed(() => this.auth.hasRole(['manager', 'admin']));
  protected readonly busy = computed(() => this.switching() || ['uploading', 'compiling', 'saving'].includes(this.phase()));
  protected readonly diffRows = computed(() => {
    const details = this.preview()?.diff.details ?? [];
    return this.showAllDiff() ? details : details.slice(0, FIRST_ROWS);
  });
  protected readonly ruleRows = computed(() => this.preview()?.rules ?? []);
  protected readonly unchangedAll = computed(() => {
    const d = this.preview()?.diff;
    return !!d && !d.added.length && !d.changed.length && !d.removed.length;
  });
  /** Wrong number or status cells are fixed in the file: the AI correction panel only knows formulas. */
  protected readonly formulaErrors = computed(() => this.diagnostics().some((d) => d.kind !== 'value'));

  private sub: Subscription | null = null;

  constructor() {
    inject(DestroyRef).onDestroy(() => this.sub?.unsubscribe());
  }

  protected onPick(event: Event): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    input.value = '';
    if (file) this.start(file);
  }

  protected onDrop(event: DragEvent): void {
    event.preventDefault();
    this.over.set(false);
    const file = event.dataTransfer?.files?.[0];
    if (file) this.start(file);
  }

  protected onDragOver(event: DragEvent): void {
    event.preventDefault();
    this.over.set(true);
  }

  protected reset(): void {
    this.sub?.unsubscribe();
    this.phase.set('idle');
    this.fileName.set(null);
    this.storedName.set(null);
    this.preview.set(null);
    this.mode.set('replace');
    this.switching.set(false);
    this.error.set(null);
    this.diagnostics.set([]);
    this.showAllDiff.set(false);
    this.showRules.set(false);
    this.result.set(null);
  }

  private start(file: File): void {
    this.reset();
    this.fileName.set(file.name);
    this.phase.set('uploading');
    const id = this.controlId();
    this.sub = this.api
      .uploadInputChunked(file, null, id)
      .pipe(
        tap(() => this.phase.set('compiling')),
        switchMap((stored) => {
          this.storedName.set(stored.name);
          return this.importApi.preview(id, stored.name, this.mode());
        }),
      )
      .subscribe({
        next: (p) => {
          this.preview.set(p);
          this.phase.set('preview');
        },
        error: (e: HttpErrorResponse) => this.fail(e),
      });
  }

  /** The corrected copy of the mapping is on the server: preview it like an uploaded file. */
  protected onCorrected(copy: PublishedMapping): void {
    this.sub?.unsubscribe();
    this.fileName.set(copy.name);
    this.storedName.set(copy.name);
    this.error.set(null);
    this.diagnostics.set([]);
    this.phase.set('compiling');
    this.sub = this.importApi.preview(this.controlId(), copy.name, this.mode()).subscribe({
      next: (p) => {
        this.preview.set(p);
        this.phase.set('preview');
      },
      error: (e: HttpErrorResponse) => this.fail(e),
    });
  }

  /** The other way to import the same file: its preview replaces the one on screen. */
  protected setMode(mode: ImportMode): void {
    const p = this.preview();
    if (!p || mode === this.mode() || this.busy()) return;
    this.sub?.unsubscribe();
    this.mode.set(mode);
    this.error.set(null);
    this.showAllDiff.set(false);
    this.switching.set(true);
    this.sub = this.importApi.preview(this.controlId(), p.filename, mode).subscribe({
      next: (next) => {
        this.preview.set(next);
        this.switching.set(false);
      },
      error: (e: HttpErrorResponse) => {
        // The file was readable a moment ago: keep the preview on screen and say what went wrong.
        this.mode.set(p.mode);
        this.switching.set(false);
        this.error.set(importError(e).message ?? errorDetail(e) ?? 'CONTROLS.RULES_IMPORT.ERROR');
      },
    });
  }

  protected confirmSave(makeChampion: boolean): void {
    const p = this.preview();
    if (!p) return;
    const promote = makeChampion && this.canPromote();
    this.confirming.set(null);
    this.phase.set('saving');
    this.error.set(null);
    this.sub = this.importApi.save(this.controlId(), p.filename, p.rules_digest, promote, p.mode).subscribe({
      next: (res) => {
        this.result.set({ version: res.version, champion: res.is_champion, previous: res.is_champion ? p.champion : null });
        this.phase.set('done');
        this.imported.emit(res);
      },
      error: (e: HttpErrorResponse) => {
        this.phase.set('preview');
        this.error.set(importError(e).message ?? errorDetail(e) ?? 'COMMON.SAVE_ERROR');
      },
    });
  }

  protected confirmRestore(): void {
    const previous = this.result()?.previous;
    this.confirming.set(null);
    if (!previous) return;
    this.phase.set('saving');
    this.sub = this.api.setChampion(this.controlId(), previous).subscribe({
      next: (res) => {
        this.result.update((r) => (r ? { ...r, champion: false, previous: null } : r));
        this.phase.set('done');
        this.restored.emit(res);
      },
      error: (e: HttpErrorResponse) => {
        this.phase.set('done');
        this.error.set(errorDetail(e) ?? 'COMMON.SAVE_ERROR');
      },
    });
  }

  private fail(e: HttpErrorResponse): void {
    const parsed = importError(e);
    this.phase.set('idle');
    this.error.set(parsed.message ?? errorDetail(e) ?? 'CONTROLS.RULES_IMPORT.ERROR');
    this.diagnostics.set(parsed.diagnostics);
  }
}
