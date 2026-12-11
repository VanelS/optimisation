import { A11yModule } from '@angular/cdk/a11y';
import { NgTemplateOutlet } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { Observable, catchError, forkJoin, of, switchMap, tap } from 'rxjs';
import { Api } from '../../core/api';
import { FilterAction, ParsedAssistantMessage, SettingsAction, parseAssistantMessage } from '../../core/assistant-blocks';
import { ChatContextSummary, ChatDocument, serializeChatContext } from '../../core/chat-context';
import { ControlVersionResponse, EvidenceFile, ExecutionDetail, RuleSummary } from '../../core/models';
import { PageContextService } from '../../core/page-context.service';
import { ToastService } from '../../core/toast.service';
import { FORMAT_PIPES } from '../format.pipes';
import { IconComponent } from '../icon.component';
import { EmptyStateComponent } from '../empty-state.component';
import { MarkdownPipe } from '../markdown.pipe';
import { ReferenceTablesChange } from '../reference-tables/reference-tables-change';
import { ReferenceTablesPreview } from '../reference-tables/reference-tables.models';
import { UrlStateService } from '../../services/url-state.service';
import { SpinnerComponent } from '../spinner.component';
import { ChatAuditEvidenceComponent } from './chat-audit-evidence';
import {
  ChatConversationDetail,
  ChatConversationList,
  ChatConversationSummary,
  ChatMessageRead,
  ChatMode,
  ChatModel,
  ChatModelsResponse,
  ChatResponseV2,
  groupByPeriod,
} from './chat.models';

interface FailedTurn {
  question: string;
  requestId: string;
  error: string;
}

/** A settings proposal on its way to a save: previewed by the back end, then confirmed by the user. */
interface ProposalState {
  loading?: boolean;
  preview?: ReferenceTablesPreview;
  error?: string;
  /** The version created once the user confirmed. */
  saved?: string;
  label?: string;
}

/** What the results table publishes (features/controls/section-setting-results). */
interface ResultsOnScreen {
  expanded_sections?: { section_code: string }[];
  selected_count?: number;
}

const DOCK_KEY = 'hermes.assistant.docked';
const RIGHT_CLASS = 'assistant-docked-right';
const SETTINGS_CONTROL = 'section_setting';
/** Each document adds up to 12,000 characters to every question. */
const MAX_DOCUMENTS = 5;

let nextId = 0;

/**
 * Chat about one execution: floating "AI Assistant" pill opening a side panel, or inline when
 * `embedded`. Conversations are persisted server-side and scoped to the run.
 */
@Component({
  selector: 'hermes-execution-chat',
  imports: [
    A11yModule,
    NgTemplateOutlet,
    TranslatePipe,
    IconComponent,
    SpinnerComponent,
    EmptyStateComponent,
    MarkdownPipe,
    ChatAuditEvidenceComponent,
    ReferenceTablesChange,
    ...FORMAT_PIPES,
  ],
  templateUrl: './execution-chat.html',
  styleUrl: './execution-chat.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
  // Lets the page make room for the docked panel: `.page:has(hermes-execution-chat.is-docked)`.
  host: { '[class.is-docked]': 'docked() && open()' },
})
export class ExecutionChat {
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);
  private readonly injector = inject(Injector);
  private readonly destroyRef = inject(DestroyRef);
  private readonly translate = inject(TranslateService);
  private readonly pageContext = inject(PageContextService);
  private readonly urlState = inject(UrlStateService);
  private readonly route = inject(ActivatedRoute);

  readonly runId = input<string | null>(null);
  readonly controlId = input<string | null>(null);
  readonly embedded = input<boolean>(false);
  /** Side panel on the left of the page, beside the content, where a drawer would cover it. */
  readonly docked = input<boolean>(false);
  /** Which edge a docked panel sits on. */
  readonly dockSide = input<'left' | 'right'>('left');
  /** A settings change was confirmed and saved from the panel: the page should reload its control. */
  readonly settingsSaved = output<ControlVersionResponse>();

  protected readonly titleId = `hermes-chat-title-${++nextId}`;
  private readonly scroller = viewChild<ElementRef<HTMLElement>>('scroller');
  private readonly composer = viewChild<ElementRef<HTMLTextAreaElement>>('composer');

  protected readonly open = signal(false);
  /** Assistant answers split into their text and the actions they propose. */
  protected readonly parsed = computed(
    () =>
      new Map<string, ParsedAssistantMessage>(
        this.messages().map((m) => [m.id, m.role === 'assistant' ? parseAssistantMessage(m.content) : { text: m.content, actions: [] }]),
      ),
  );
  /** Settings proposals by `messageId:index`, plus `attachment` for an imported workbook. */
  protected readonly proposals = signal<Record<string, ProposalState>>({});
  protected readonly hasResults = computed(() => 'results' in this.pageContext.snapshot());
  protected readonly canProposeSettings = computed(() => this.controlId() === SETTINGS_CONTROL);
  /** Questions that fit what is on screen. */
  protected readonly suggestions = computed(() => {
    const page = this.pageContext.snapshot();
    const results = page['results'] as ResultsOnScreen | undefined;
    const out: { key: string; params?: Record<string, unknown>; fill?: boolean }[] = [];
    const section = results?.expanded_sections?.[0]?.section_code;
    if (section) out.push({ key: 'CHAT.SUGGEST.WHY_SECTION', params: { code: section } });
    if (results?.selected_count) out.push({ key: 'CHAT.SUGGEST.DRAFT_REQUEST', params: { n: results.selected_count } });
    if ('settings' in page) out.push({ key: 'CHAT.SUGGEST.RULE_ORDER' }, { key: 'CHAT.SUGGEST.PROPOSE_RULE', fill: true });
    out.push({ key: 'CHAT.SUGGEST.SUMMARY_KO' }, { key: 'CHAT.SUGGEST.TOP_RULE' });
    return out.slice(0, 4);
  });
  protected readonly view = signal<'chat' | 'history' | 'evidence'>('chat');
  private readonly active = computed(() => this.embedded() || this.open());

  // Models
  protected readonly models = signal<ChatModel[]>([]);
  protected readonly model = signal('');
  private modelsRequested = false;

  // Page context sent with every question
  protected readonly execution = signal<ExecutionDetail | null>(null);
  private readonly rules = signal<RuleSummary[]>([]);
  protected readonly summary = signal<ChatContextSummary | null>(null);
  protected readonly contextLoading = signal(false);
  private loadedRun: string | null = null;
  protected readonly auditAvailable = computed(() => {
    const e = this.execution();
    return e?.control_id === 'manual_entries_categorization' && e.control_version === 'v001';
  });
  protected readonly mode = signal<ChatMode>('contextuel');

  // Evidence documents: the user ticks the ones the assistant may read, and sees which ones are in use.
  protected readonly maxDocuments = MAX_DOCUMENTS;
  protected readonly evidenceFiles = signal<EvidenceFile[]>([]);
  protected readonly documents = signal<ChatDocument[]>([]);
  protected readonly documentLoading = signal<string | null>(null);
  private readonly evidenceControl = computed(() => this.controlId() ?? this.execution()?.control_id ?? null);
  private evidenceLoadedFor: string | null = null;

  // Conversations
  protected readonly conversations = signal<ChatConversationSummary[]>([]);
  protected readonly historyLoading = signal(false);
  protected readonly historyError = signal(false);
  protected readonly groups = computed(() => groupByPeriod(this.conversations()));
  protected readonly conversation = signal<ChatConversationDetail | null>(null);
  protected readonly messages = signal<ChatMessageRead[]>([]);
  protected readonly conversationLoading = signal(false);
  protected readonly conversationError = signal(false);
  protected readonly confirming = signal<string | null>(null);

  // Composer
  protected readonly draft = signal('');
  protected readonly sending = signal(false);
  protected readonly pendingQuestion = signal<string | null>(null);
  protected readonly failed = signal<FailedTurn | null>(null);
  protected readonly evidenceFor = signal<{ conversationId: string; messageId: string } | null>(null);

  protected readonly canSend = computed(
    () => !!this.runId() && !this.sending() && this.conversation()?.can_send !== false && !!this.model(),
  );
  protected readonly lastAssistantId = computed(() => {
    const list = this.messages();
    const last = list[list.length - 1];
    return last?.role === 'assistant' ? last.id : null;
  });

  constructor() {
    // A docked panel stays open from one page to the next within the session.
    if (sessionStorage.getItem(DOCK_KEY) === '1') afterNextRender(() => this.docked() && this.open.set(true), { injector: this.injector });
    // On the right the panel would cover the page scrollbar: the shell narrows its scrolling
    // area instead (`:host-context(.assistant-docked-right)` in home.component.scss).
    effect(() =>
      document.body.classList.toggle(RIGHT_CLASS, this.docked() && this.open() && this.dockSide() === 'right'),
    );
    this.destroyRef.onDestroy(() => document.body.classList.remove(RIGHT_CLASS));
    effect(() => {
      const run = this.runId();
      if (!this.active()) return;
      untracked(() => {
        this.loadModels();
        if (run !== this.loadedRun) this.reset(run);
      });
    });
    effect(() => {
      const control = this.evidenceControl();
      // Reopening the panel on the same control keeps the documents already ticked.
      if (!this.active() || control === this.evidenceLoadedFor) return;
      this.evidenceLoadedFor = control;
      untracked(() => {
        this.documents.set([]);
        this.evidenceFiles.set([]);
        if (!control) return;
        this.api
          .listEvidence(control)
          .pipe(
            catchError(() => of(null)),
            takeUntilDestroyed(this.destroyRef),
          )
          .subscribe((res) => control === this.evidenceControl() && this.evidenceFiles.set(res?.files ?? []));
      });
    });
  }

  // ---------- Evidence documents ----------
  protected isChosen(name: string): boolean {
    return this.documents().some((d) => d.name === name);
  }
  /** Ticking a document reads its text once; unticking takes it out of the next questions. */
  protected toggleDocument(name: string): void {
    const control = this.evidenceControl();
    if (this.isChosen(name)) return this.documents.update((list) => list.filter((d) => d.name !== name));
    if (!control || this.documents().length >= MAX_DOCUMENTS) return;
    this.documentLoading.set(name);
    this.api
      .getEvidenceText(control, name)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (doc) => {
          this.documentLoading.set(null);
          this.documents.update((list) => [...list, doc]);
        },
        error: (e: HttpErrorResponse) => {
          this.documentLoading.set(null);
          const detail: unknown = e.error?.detail;
          this.toast.error(typeof detail === 'string' ? detail : 'CHAT.DOCS.ERROR');
        },
      });
  }

  // ---------- Panel ----------
  protected openPanel(): void {
    this.open.set(true);
    if (this.docked()) sessionStorage.setItem(DOCK_KEY, '1');
    afterNextRender(() => this.composer()?.nativeElement.focus(), { injector: this.injector });
  }

  protected close(): void {
    this.open.set(false);
    this.confirming.set(null);
    if (this.docked()) sessionStorage.removeItem(DOCK_KEY);
  }

  // ---------- Suggestions and proposed actions ----------
  protected useSuggestion(s: { key: string; params?: Record<string, unknown>; fill?: boolean }): void {
    const text = this.translate.instant(s.key, s.params) as string;
    if (!s.fill) return this.send(text);
    this.draft.set(text);
    this.composer()?.nativeElement.focus();
  }

  /** The results table reads its view and filters from the URL: applying a filter is a navigation. */
  protected applyFilter(a: FilterAction): void {
    this.urlState.setParams(this.route, {
      ...(a.control ? { ssView: `family_${a.control}` } : {}),
      ssStatus: a.status ?? null,
      ssRules: a.ko_rules?.join(',') ?? null,
      ssQ: a.search ?? null,
    });
    this.toast.success('CHAT.ACTION.FILTER_APPLIED');
  }

  /** Asks the back end what the proposal would change. Nothing is saved here. */
  protected reviewProposal(key: string, a: SettingsAction): void {
    this.previewSettings(key, { operations: a.operations });
  }

  protected onAttach(event: Event): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    input.value = '';
    if (file) this.previewSettings('attachment', { file }, file.name);
  }

  private previewSettings(key: string, source: { file?: File; operations?: unknown[] }, label?: string): void {
    const control = this.controlId();
    if (!control) return;
    this.setProposal(key, { loading: true, label });
    this.api
      .previewReferenceTables<ReferenceTablesPreview>(control, source)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (preview) => this.setProposal(key, { preview, label }),
        error: (e: HttpErrorResponse) =>
          this.setProposal(key, { label, error: typeof e.error?.detail === 'string' ? e.error.detail : 'CHAT.ACTION.PREVIEW_ERROR' }),
      });
  }

  protected onProposalSaved(key: string, res: ControlVersionResponse): void {
    this.setProposal(key, { saved: res.version, label: this.proposals()[key]?.label });
    this.settingsSaved.emit(res);
    this.toast.success(res.is_champion ? 'CONTROLS.RULES.VERSION_CHAMPION' : 'CONTROLS.RULES.VERSION_CREATED', { version: res.version });
  }

  protected setProposal(key: string, state: ProposalState | null): void {
    this.proposals.update((all) => {
      const { [key]: _old, ...rest } = all;
      return state ? { ...rest, [key]: state } : rest;
    });
  }

  protected showHistory(): void {
    this.confirming.set(null);
    this.view.set(this.view() === 'history' ? 'chat' : 'history');
  }

  // ---------- Loading ----------
  private loadModels(): void {
    if (this.modelsRequested) return;
    this.modelsRequested = true;
    this.api
      .getChatModels<ChatModelsResponse>()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (r) => {
          this.models.set(r.models);
          if (!this.model()) this.model.set(r.default_model || r.models[0]?.key || '');
        },
        error: () => {
          this.modelsRequested = false;
        },
      });
  }

  private reset(run: string | null): void {
    this.loadedRun = run;
    this.execution.set(null);
    this.rules.set([]);
    this.summary.set(null);
    this.conversations.set([]);
    this.conversation.set(null);
    this.messages.set([]);
    this.failed.set(null);
    this.view.set('chat');
    this.mode.set('contextuel');
    if (!run) return;
    this.loadContext(run);
    this.loadHistory(true);
  }

  private loadContext(run: string): void {
    this.contextLoading.set(true);
    this.api
      .getExecution(run)
      .pipe(
        catchError(() => of(null)),
        switchMap((execution) => {
          const isSectionSetting = (execution?.control_id ?? this.controlId()) === 'section_setting';
          return forkJoin({
            execution: of(execution),
            rules: this.api.getRulesSummary(run).pipe(catchError(() => of([] as RuleSummary[]))),
            summary: isSectionSetting
              ? this.api.getChatContextSummary<ChatContextSummary>(run).pipe(catchError(() => of(null)))
              : of(null),
          });
        }),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe((ctx) => {
        if (this.loadedRun !== run) return;
        this.execution.set(ctx.execution);
        this.rules.set(ctx.rules);
        this.summary.set(ctx.summary);
        this.contextLoading.set(false);
      });
  }

  protected loadHistory(selectLatest = false): void {
    const run = this.runId();
    if (!run) return;
    this.historyLoading.set(true);
    this.historyError.set(false);
    this.api
      .listConversations<ChatConversationList>({ run_id: run, limit: 100 })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (r) => {
          if (this.loadedRun !== run) return;
          this.conversations.set(r.items);
          this.historyLoading.set(false);
          const latest = groupByPeriod(r.items)[0]?.items[0];
          if (selectLatest && latest && !this.conversation()) this.select(latest.id);
        },
        error: () => {
          this.historyLoading.set(false);
          this.historyError.set(true);
        },
      });
  }

  protected select(id: string): void {
    this.view.set('chat');
    this.failed.set(null);
    this.conversationLoading.set(true);
    this.conversationError.set(false);
    this.api
      .getConversation<ChatConversationDetail>(id)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (c) => {
          this.conversation.set(c);
          this.messages.set(c.messages);
          if (this.models().some((m) => m.key === c.model)) this.model.set(c.model);
          this.conversationLoading.set(false);
          this.scrollToEnd();
        },
        error: () => {
          this.conversationLoading.set(false);
          this.conversationError.set(true);
        },
      });
  }

  protected newConversation(): void {
    this.conversation.set(null);
    this.messages.set([]);
    this.failed.set(null);
    this.view.set('chat');
    afterNextRender(() => this.composer()?.nativeElement.focus(), { injector: this.injector });
  }

  // ---------- Sending ----------
  protected onKeydown(event: KeyboardEvent): void {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      this.send();
    }
  }

  protected retry(): void {
    const f = this.failed();
    if (f) this.send(f.question, f.requestId);
  }

  protected regenerate(): void {
    const lastUser = [...this.messages()].reverse().find((m) => m.role === 'user');
    if (lastUser) this.send(lastUser.content);
  }

  protected send(question = this.draft().trim(), requestId: string = crypto.randomUUID()): void {
    const run = this.runId();
    if (!question || !run || !this.canSend()) return;
    this.sending.set(true);
    this.failed.set(null);
    this.pendingQuestion.set(question);
    if (question === this.draft().trim()) this.draft.set('');
    this.scrollToEnd();

    const existing = this.conversation();
    const conversation$: Observable<ChatConversationDetail> = existing
      ? of(existing)
      : this.api
          .createConversation<ChatConversationDetail>({ run_id: run, control_id: this.controlId(), model: this.model() })
          .pipe(tap((c) => this.conversation.set(c)));

    conversation$
      .pipe(
        switchMap((c) =>
          c.can_send === false
            ? of(null)
            : this.api.chatWithPersistence<ChatResponseV2>({
                conversation_id: c.id,
                model: this.model(),
                context: this.contextText(run),
                question,
                request_id: requestId,
                mode: this.auditAvailable() ? this.mode() : 'contextuel',
              }),
        ),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe({
        next: (r) => {
          this.sending.set(false);
          this.pendingQuestion.set(null);
          if (!r) return;
          this.messages.update((list) => [...list, r.user_message, r.assistant_message]);
          this.conversation.update((c) => (c ? { ...c, can_send: r.can_send, can_send_reason: r.can_send_reason } : c));
          this.upsertSummary(r);
          this.scrollToEnd();
        },
        error: (e: HttpErrorResponse) => {
          this.sending.set(false);
          this.pendingQuestion.set(null);
          this.failed.set({ question, requestId, error: errorText(e) });
        },
      });
  }

  private contextText(run: string): string {
    return serializeChatContext({
      runId: run,
      controlId: this.controlId(),
      execution: this.execution(),
      rules: this.rules(),
      summary: this.summary(),
      page: this.pageContext.snapshot(),
      documents: this.documents(),
    });
  }

  private upsertSummary(r: ChatResponseV2): void {
    const c = this.conversation();
    if (!c) return;
    const now = r.assistant_message.created_at;
    const others = this.conversations().filter((x) => x.id !== c.id);
    const previous = this.conversations().find((x) => x.id === c.id);
    this.conversations.set([
      {
        id: c.id,
        run_id: c.run_id,
        control_id: c.control_id,
        title: previous?.title || c.title || r.user_message.content.slice(0, 80),
        model: r.model,
        created_at: c.created_at,
        updated_at: now,
        message_count: this.messages().length,
        preview: r.answer.slice(0, 120),
        can_send: r.can_send,
        can_send_reason: r.can_send_reason,
      },
      ...others,
    ]);
  }

  // ---------- Message actions ----------
  protected copy(text: string): void {
    navigator.clipboard
      .writeText(text)
      .then(() => this.toast.success('COMMON.COPIED'))
      .catch(() => this.toast.error('CHAT.COPY_FAILED'));
  }

  protected showEvidence(message: ChatMessageRead): void {
    this.evidenceFor.set({ conversationId: message.conversation_id, messageId: message.id });
    this.view.set('evidence');
  }

  protected artifactUrl(name: string): string | null {
    const run = this.runId();
    return run ? this.api.artifactUrl(run, name) : null;
  }

  // ---------- Deletion ----------
  protected remove(id: string): void {
    this.api
      .deleteConversation(id)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          this.confirming.set(null);
          this.conversations.update((l) => l.filter((c) => c.id !== id));
          if (this.conversation()?.id === id) this.newConversation();
          this.toast.success('COMMON.DELETED');
        },
        error: () => this.toast.error('CHAT.DELETE_FAILED'),
      });
  }

  protected removeAll(): void {
    this.api
      .deleteAllConversations()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          this.confirming.set(null);
          this.conversations.set([]);
          this.newConversation();
          this.toast.success('COMMON.DELETED');
        },
        error: () => this.toast.error('CHAT.DELETE_FAILED'),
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

function errorText(e: HttpErrorResponse): string {
  const detail = typeof e.error?.detail === 'string' ? (e.error.detail as string) : null;
  switch (e.status) {
    case 0:
      return 'CHAT.ERRORS.NETWORK';
    case 403:
      return detail ?? 'CHAT.ERRORS.FORBIDDEN';
    case 404:
      return 'CHAT.ERRORS.NOT_FOUND';
    case 409:
      return 'CHAT.ERRORS.CONFLICT';
    case 422:
      return 'CHAT.ERRORS.INVALID';
    case 503:
      return 'CHAT.ERRORS.UNAVAILABLE';
    default:
      return 'CHAT.ERRORS.GENERIC';
  }
}
