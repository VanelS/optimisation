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
  signal,
  viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { Subscription, switchMap, takeWhile, timer } from 'rxjs';
import { Api } from '../../core/api';
import { EmptyStateComponent } from '../empty-state.component';
import { FORMAT_PIPES } from '../format.pipes';
import { IconComponent } from '../icon.component';
import { MarkdownPipe } from '../markdown.pipe';
import { SpinnerComponent } from '../spinner.component';
import { AssistantOperationComponent, errorKey } from './assistant-operation';
import {
  AssistantCapabilities,
  AssistantConversation,
  AssistantConversationList,
  AssistantTurn,
  assistantErrorCode,
  readSession,
  turnKey,
  writeSession,
} from './assistant.models';

const TURN_POLL_MS = 1500;
const DEFAULT_MODEL = 'gpt-5.6-sol';

/**
 * Global assistant: compact topbar trigger opening a right-side modal <dialog> with private
 * conversations, a paid-chat notice, chat turns (polled, recovered after reload) and the
 * prepare → confirm → run flow.
 */
@Component({
  selector: 'app-assistant-panel',
  imports: [
    A11yModule,
    TranslatePipe,
    IconComponent,
    SpinnerComponent,
    EmptyStateComponent,
    MarkdownPipe,
    AssistantOperationComponent,
    ...FORMAT_PIPES,
  ],
  templateUrl: './assistant-panel.component.html',
  styleUrl: './assistant-panel.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AssistantPanelComponent {
  private readonly api = inject(Api);
  private readonly translate = inject(TranslateService);
  private readonly injector = inject(Injector);
  private readonly destroyRef = inject(DestroyRef);

  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');
  private readonly trigger = viewChild.required<ElementRef<HTMLButtonElement>>('trigger');
  private readonly scroller = viewChild<ElementRef<HTMLElement>>('scroller');

  protected readonly isOpen = signal(false);
  protected readonly tab = signal<'chat' | 'run'>('chat');

  protected readonly caps = signal<AssistantCapabilities | null>(null);
  protected readonly capsLoading = signal(false);
  protected readonly capsError = signal(false);

  protected readonly conversations = signal<AssistantConversation[]>([]);
  protected readonly listLoading = signal(false);
  protected readonly listError = signal(false);
  protected readonly current = signal<AssistantConversation | null>(null);
  protected readonly currentLoading = signal(false);
  protected readonly currentError = signal(false);
  protected readonly creating = signal(false);

  protected readonly draft = signal('');
  protected readonly model = signal(DEFAULT_MODEL);
  protected readonly sending = signal(false);
  protected readonly activeTurn = signal<string | null>(null);
  protected readonly pendingContent = signal<string | null>(null);
  protected readonly turnError = signal<{ key: string; code: string | null } | null>(null);
  protected readonly turnWarning = signal<string | null>(null);
  protected readonly acknowledging = signal(false);

  protected readonly models = computed(() => {
    const list = this.caps()?.models ?? [];
    return list.length ? list : [DEFAULT_MODEL];
  });
  protected readonly maxChars = computed(() => this.caps()?.limits['max_message_chars'] ?? 4000);
  protected readonly chatState = computed<'off' | 'notice' | 'ready'>(() => {
    const conv = this.current();
    if (!this.caps()?.can_chat || !conv) return 'off';
    return conv.chat_acknowledged ? 'ready' : 'notice';
  });
  protected readonly busy = computed(() => this.sending() || !!this.activeTurn());

  private pollSub?: Subscription;

  constructor() {
    this.destroyRef.onDestroy(() => this.pollSub?.unsubscribe());
  }

  // ---------- Dialog ----------
  protected openDialog(): void {
    const dlg = this.dialog().nativeElement;
    if (!dlg.open) dlg.showModal();
    this.isOpen.set(true);
    if (!this.caps() && !this.capsLoading()) this.loadCapabilities();
    else if (this.current()) this.resumeTurn(this.current()!.id);
  }

  protected closeDialog(): void {
    this.dialog().nativeElement.close();
  }

  /** Native `close` fires for Esc, the close button and form submits alike. */
  protected onClosed(): void {
    this.isOpen.set(false);
    this.pollSub?.unsubscribe();
    this.trigger().nativeElement.focus();
  }

  /** Clicking the ::backdrop targets the dialog element itself. */
  protected onDialogClick(event: MouseEvent): void {
    if (event.target === this.dialog().nativeElement) this.closeDialog();
  }

  // ---------- Capabilities and conversations ----------
  protected loadCapabilities(): void {
    this.capsLoading.set(true);
    this.capsError.set(false);
    this.api
      .getAssistantCapabilities<AssistantCapabilities>()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (c) => {
          this.caps.set(c);
          this.capsLoading.set(false);
          if (!c.models.includes(this.model()) && c.models.length) this.model.set(c.models[0]);
          if (!c.can_prepare && this.tab() === 'run') this.tab.set('chat');
          if (c.enabled) this.loadConversations(true);
        },
        error: () => {
          this.capsLoading.set(false);
          this.capsError.set(true);
        },
      });
  }

  protected loadConversations(selectFirst = false): void {
    this.listLoading.set(true);
    this.listError.set(false);
    this.api
      .listAssistantConversations<AssistantConversationList>(30, 0)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (r) => {
          this.conversations.set(r.items);
          this.listLoading.set(false);
          if (selectFirst && !this.current() && r.items[0]) this.select(r.items[0].id);
        },
        error: () => {
          this.listLoading.set(false);
          this.listError.set(true);
        },
      });
  }

  protected newConversation(): void {
    if (this.creating()) return;
    this.creating.set(true);
    this.api
      .createAssistantConversation<AssistantConversation>()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (c) => {
          this.creating.set(false);
          this.conversations.update((l) => [c, ...l]);
          this.show(c);
        },
        error: (e) => {
          this.creating.set(false);
          this.turnError.set(this.errorOf(e));
        },
      });
  }

  protected select(id: string): void {
    if (this.current()?.id === id && !this.currentError()) return;
    this.pollSub?.unsubscribe();
    this.currentLoading.set(true);
    this.currentError.set(false);
    this.api
      .getAssistantConversation<AssistantConversation>(id)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (c) => {
          this.currentLoading.set(false);
          this.show(c);
        },
        error: () => {
          this.currentLoading.set(false);
          this.currentError.set(true);
        },
      });
  }

  private show(c: AssistantConversation): void {
    this.current.set(c);
    this.turnError.set(null);
    this.turnWarning.set(null);
    this.pendingContent.set(null);
    this.activeTurn.set(null);
    this.resumeTurn(c.id);
    this.scrollToEnd();
  }

  protected acknowledge(): void {
    const c = this.current();
    if (!c || this.acknowledging()) return;
    this.acknowledging.set(true);
    this.api
      .acknowledgeAssistantChat<AssistantConversation>(c.id)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (updated) => {
          this.acknowledging.set(false);
          // The acknowledgement answer carries no messages.
          this.current.set({ ...updated, messages: c.messages });
          afterNextRender(() => this.composer()?.focus(), { injector: this.injector });
        },
        error: (e) => {
          this.acknowledging.set(false);
          this.turnError.set(this.errorOf(e));
        },
      });
  }

  // ---------- Chat turns ----------
  protected onKeydown(event: KeyboardEvent): void {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      this.send();
    }
  }

  protected send(): void {
    const conv = this.current();
    const content = this.draft().trim();
    if (!conv || !content || this.busy() || this.chatState() !== 'ready') return;
    const key = turnKey(conv.id);
    const previous = readSession(key);
    const requestId = crypto.randomUUID();
    // Stored before sending so a reload during the request can still find the turn.
    writeSession(key, requestId);
    this.sending.set(true);
    this.turnError.set(null);
    this.turnWarning.set(null);
    this.pendingContent.set(content);
    this.draft.set('');
    this.scrollToEnd();
    this.api
      .sendAssistantMessage<AssistantTurn>(conv.id, { request_id: requestId, content, model: this.model() })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (turn) => {
          this.sending.set(false);
          this.handleTurn(conv.id, turn);
        },
        error: (e: HttpErrorResponse) => {
          this.sending.set(false);
          this.pendingContent.set(null);
          writeSession(key, previous);
          this.draft.set(content);
          const err = this.errorOf(e);
          if (err.code === 'conversation_busy' && previous) {
            this.turnWarning.set('ASSISTANT.BUSY');
            this.resumeTurn(conv.id);
            return;
          }
          if (err.code === 'chat_acknowledgement_required') {
            this.current.update((c) => (c ? { ...c, chat_acknowledged: false, can_chat: false } : c));
          }
          this.turnError.set(err);
        },
      });
  }

  /** Re-attaches to a turn left pending (reload, closed dialog) for this conversation. */
  private resumeTurn(conversationId: string): void {
    const requestId = readSession(turnKey(conversationId));
    if (requestId && this.isOpen()) this.poll(conversationId, requestId);
  }

  private handleTurn(conversationId: string, turn: AssistantTurn): void {
    if (turn.state === 'pending') this.poll(conversationId, turn.request_id);
    else this.finish(conversationId, turn);
  }

  private poll(conversationId: string, requestId: string): void {
    this.pollSub?.unsubscribe();
    this.activeTurn.set(requestId);
    this.pollSub = timer(TURN_POLL_MS, TURN_POLL_MS)
      .pipe(
        switchMap(() => this.api.getAssistantTurn<AssistantTurn>(conversationId, requestId)),
        takeWhile((t) => t.state === 'pending', true),
      )
      .subscribe({
        next: (t) => {
          if (t.state !== 'pending') this.finish(conversationId, t);
        },
        error: (e: HttpErrorResponse) => {
          this.activeTurn.set(null);
          this.pendingContent.set(null);
          // Unknown turn: nothing left to recover. Other errors keep the key for a later retry.
          if (e.status === 404) writeSession(turnKey(conversationId), null);
          this.turnError.set(this.errorOf(e));
        },
      });
  }

  private finish(conversationId: string, turn: AssistantTurn): void {
    writeSession(turnKey(conversationId), null);
    this.activeTurn.set(null);
    if (turn.error) this.turnError.set({ key: errorKey(this.translate, turn.error.code), code: turn.error.code });
    if (turn.state === 'ambiguous') this.turnWarning.set('ASSISTANT.TURN_AMBIGUOUS');
    this.api
      .getAssistantConversation<AssistantConversation>(conversationId)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (c) => {
          this.pendingContent.set(null);
          this.conversations.update((l) => l.map((x) => (x.id === c.id ? { ...c, messages: [] } : x)));
          if (this.current()?.id === c.id) {
            this.current.set(c);
            this.scrollToEnd();
          }
        },
        error: () => this.pendingContent.set(null),
      });
  }

  protected retryTurn(): void {
    const c = this.current();
    this.turnError.set(null);
    if (c) this.resumeTurn(c.id);
  }

  protected canResume(): boolean {
    const c = this.current();
    return !!c && !!readSession(turnKey(c.id)) && !this.activeTurn();
  }

  // ---------- Helpers ----------
  private errorOf(e: unknown): { key: string; code: string | null } {
    const code = assistantErrorCode(e);
    return { key: errorKey(this.translate, code, (e as HttpErrorResponse)?.status), code };
  }

  private composer(): HTMLTextAreaElement | null {
    return this.dialog().nativeElement.querySelector('textarea');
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
