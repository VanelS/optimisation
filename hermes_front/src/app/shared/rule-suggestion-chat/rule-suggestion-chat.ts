import { A11yModule } from '@angular/cdk/a11y';
import { HttpErrorResponse } from '@angular/common/http';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  inject,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { TranslatePipe } from '@ngx-translate/core';
import { map, of, switchMap } from 'rxjs';
import { Api } from '../../core/api';
import { ControlVersionResponse, Json } from '../../core/models';
import { ToastService } from '../../core/toast.service';
import { FORMAT_PIPES } from '../format.pipes';
import { IconComponent } from '../icon.component';
import { MarkdownPipe } from '../markdown.pipe';
import { SpinnerComponent } from '../spinner.component';
import {
  RuleSuggestionResponse,
  SuggestedRule,
  formatCondition,
  mergeRules,
  ruleMode,
  toControlRule,
} from './rule-suggestion';

interface Turn {
  /** Shown in the user bubble; null for the initial analysis of the document. */
  question: string | null;
  /** Sent back as history on the next turn. */
  prompt: string;
  response: RuleSuggestionResponse | null;
}
type Decision = 'accepted' | 'rejected';

/** Same wording as the back end uses when the first turn has no question (rule_suggestion_service.py). */
const DEFAULT_PROMPT = 'Analyse ce document et propose des règles HERMES.';
const DOC_EXTENSIONS = ['.pdf', '.xlsx', '.xlsm'];

let nextId = 0;

/** Floating "Suggest rules via AI" pill: document upload, AI rule suggestions, new version. */
@Component({
  selector: 'hermes-rule-suggestion-chat',
  imports: [A11yModule, TranslatePipe, IconComponent, SpinnerComponent, MarkdownPipe, ...FORMAT_PIPES],
  templateUrl: './rule-suggestion-chat.html',
  styleUrl: './rule-suggestion-chat.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class RuleSuggestionChat {
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);
  private readonly injector = inject(Injector);
  private readonly destroyRef = inject(DestroyRef);

  readonly controlId = input.required<string>();
  readonly version = input<string | null>(null);
  readonly versionCreated = output<ControlVersionResponse>();
  readonly closed = output<void>();

  protected readonly titleId = `hermes-rules-ai-${++nextId}`;
  protected readonly accept = DOC_EXTENSIONS.join(',');
  private readonly scroller = viewChild<ElementRef<HTMLElement>>('scroller');

  protected readonly open = signal(false);
  /** The accepted rules apply to the next runs only once their version is the champion. */
  protected readonly makeChampion = signal(true);
  protected readonly file = signal<File | null>(null);
  protected readonly dataFiles = signal<File[]>([]);
  protected readonly dragOver = signal(false);
  protected readonly draft = signal('');
  protected readonly turns = signal<Turn[]>([]);
  protected readonly loading = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly decisions = signal<Record<string, Decision>>({});
  protected readonly creating = signal(false);

  protected readonly latest = computed(() => {
    const done = this.turns().filter((t) => t.response);
    return done[done.length - 1]?.response ?? null;
  });
  protected readonly suggestions = computed(() =>
    (this.latest()?.suggestions ?? []).map((s) => ({
      rule: s,
      mode: ruleMode(s),
      conditions: (s.all_of?.length ? s.all_of : s.any_of?.length ? s.any_of : (s.none_of ?? [])).map(formatCondition),
    })),
  );
  protected readonly acceptedRules = computed(() =>
    this.suggestions()
      .filter((s) => s.mode && this.decisions()[s.rule.name] === 'accepted')
      .map((s) => toControlRule(s.rule))
      .filter((r): r is Json => r !== null),
  );
  /** The document goes with every turn until one analysis has succeeded (back-end contract). */
  private readonly analysed = computed(() => this.turns().some((t) => t.response && !t.response.needs_data_files));
  protected readonly canAsk = computed(
    () => !this.loading() && (this.analysed() ? !!this.draft().trim() : !!this.file() || !!this.draft().trim()),
  );

  // ---------- Panel ----------
  protected openPanel(): void {
    this.open.set(true);
  }

  protected close(): void {
    this.open.set(false);
    this.closed.emit();
  }

  // ---------- Files ----------
  protected onDrop(event: DragEvent): void {
    event.preventDefault();
    this.dragOver.set(false);
    this.setFile(event.dataTransfer?.files?.[0] ?? null);
  }

  protected onPick(event: Event): void {
    const el = event.target as HTMLInputElement;
    this.setFile(el.files?.[0] ?? null);
    el.value = '';
  }

  private setFile(file: File | null): void {
    if (!file) return;
    const ok = DOC_EXTENSIONS.some((ext) => file.name.toLowerCase().endsWith(ext));
    this.error.set(ok ? null : 'CHAT.RULES.BAD_FORMAT');
    if (ok) this.file.set(file);
  }

  protected clearFile(): void {
    this.file.set(null);
  }

  protected onDataFiles(event: Event): void {
    const el = event.target as HTMLInputElement;
    this.dataFiles.set(Array.from(el.files ?? []));
    el.value = '';
  }

  // ---------- Conversation ----------
  protected onKeydown(event: KeyboardEvent): void {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      this.ask();
    }
  }

  protected ask(): void {
    if (!this.canAsk()) return;
    const question = this.draft().trim() || null;
    const history = this.turns()
      .filter((t) => t.response)
      .flatMap((t) => [
        { role: 'user', content: t.prompt },
        { role: 'assistant', content: JSON.stringify({ analysis: t.response!.analysis, suggestions: t.response!.suggestions }) },
      ]);
    const form = new FormData();
    const file = this.file();
    if (file && !this.analysed()) form.append('file', file, file.name);
    if (question) form.append('question', question);
    form.append('history', JSON.stringify(history));
    for (const f of this.dataFiles()) form.append('data_files', f, f.name);

    const turn: Turn = { question, prompt: question ?? DEFAULT_PROMPT, response: null };
    this.turns.update((l) => [...l, turn]);
    this.draft.set('');
    this.error.set(null);
    this.loading.set(true);
    this.scrollToEnd();
    this.api
      .suggestRules<RuleSuggestionResponse>(this.controlId(), form)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (r) => {
          this.loading.set(false);
          const response = { ...r, suggestions: r.suggestions ?? [] };
          this.turns.update((l) => l.map((t) => (t === turn ? { ...t, response } : t)));
          // Keep decisions for rules the AI kept; new rules start undecided.
          const names = new Set(response.suggestions.map((s) => s.name));
          this.decisions.update((d) => Object.fromEntries(Object.entries(d).filter(([k]) => names.has(k))));
          this.scrollToEnd();
        },
        error: (e: HttpErrorResponse) => {
          this.loading.set(false);
          this.turns.update((l) => l.filter((t) => t !== turn));
          this.draft.set(question ?? '');
          this.error.set(typeof e.error?.detail === 'string' && e.status === 422 ? e.error.detail : 'CHAT.RULES.ERROR');
        },
      });
  }

  protected decide(name: string, decision: Decision): void {
    this.decisions.update((d) => {
      const next = { ...d };
      if (next[name] === decision) delete next[name];
      else next[name] = decision;
      return next;
    });
  }

  protected restart(): void {
    this.turns.set([]);
    this.decisions.set({});
    this.file.set(null);
    this.dataFiles.set([]);
    this.error.set(null);
  }

  // ---------- New version ----------
  protected createVersion(): void {
    const rules = this.acceptedRules();
    const id = this.controlId();
    if (!rules.length || this.creating()) return;
    this.creating.set(true);
    this.error.set(null);
    const base$ = this.version() ? of(this.version()!) : this.api.getControl(id).pipe(map((c) => c.champion ?? c.versions[c.versions.length - 1]));
    base$
      .pipe(
        switchMap((base) => this.api.getVersion(id, base)),
        switchMap((definition) => this.api.createVersion(id, mergeRules(definition, rules), this.makeChampion())),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe({
        next: (res) => {
          this.creating.set(false);
          this.toast.success('CHAT.RULES.CREATED', { version: res.version });
          this.versionCreated.emit(res);
          this.restart();
          this.close();
        },
        error: (e: HttpErrorResponse) => {
          this.creating.set(false);
          const detail = e.error?.detail;
          this.error.set(typeof detail === 'string' && (e.status === 409 || e.status === 422) ? detail : 'CHAT.RULES.CREATE_ERROR');
        },
      });
  }

  private scrollToEnd(): void {
    afterNextRender(
      () => {
        const el = this.scroller()?.nativeElement;
        if (el) el.scrollTop = el.scrollHeight;
      },
      { injector: this.injector },
    );
  }
}
