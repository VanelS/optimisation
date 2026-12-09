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
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { TranslatePipe } from '@ngx-translate/core';
import { Observable, catchError, forkJoin, of, switchMap, tap } from 'rxjs';
import { Api } from '../../core/api';
import { ChatContextSummary, serializeChatContext } from '../../core/chat-context';
import { ExecutionDetail, RuleSummary } from '../../core/models';
import { ToastService } from '../../core/toast.service';
import { FORMAT_PIPES } from '../format.pipes';
import { IconComponent } from '../icon.component';
import { EmptyStateComponent } from '../empty-state.component';
import { MarkdownPipe } from '../markdown.pipe';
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
    ...FORMAT_PIPES,
  ],
  templateUrl: './execution-chat.html',
  styleUrl: './execution-chat.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ExecutionChat {
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);
  private readonly injector = inject(Injector);
  private readonly destroyRef = inject(DestroyRef);

  readonly runId = input<string | null>(null);
  readonly controlId = input<string | null>(null);
  readonly embedded = input<boolean>(false);

  protected readonly titleId = `hermes-chat-title-${++nextId}`;
  private readonly scroller = viewChild<ElementRef<HTMLElement>>('scroller');
  private readonly composer = viewChild<ElementRef<HTMLTextAreaElement>>('composer');

  protected readonly open = signal(false);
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
    effect(() => {
      const run = this.runId();
      if (!this.active()) return;
      untracked(() => {
        this.loadModels();
        if (run !== this.loadedRun) this.reset(run);
      });
    });
  }

  // ---------- Panel ----------
  protected openPanel(): void {
    this.open.set(true);
    afterNextRender(() => this.composer()?.nativeElement.focus(), { injector: this.injector });
  }

  protected close(): void {
    this.open.set(false);
    this.confirming.set(null);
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
