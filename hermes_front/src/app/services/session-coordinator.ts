import { DestroyRef, Injectable, computed, inject, signal } from '@angular/core';
import { Observable, Subject, catchError, finalize, firstValueFrom, map, of, take, tap, timeout } from 'rxjs';
import { environment } from '../environments/environment';
import { Authenticate } from './authenticate';
import { DraftRegistry } from './draft-registry';
import { EncryptedDraftStore } from './encrypted-draft-store';
import { saveReturnUrl } from './navigation-url';
import { DraftEncryptRequest, SessionApi } from './session-api.service';

export type SessionState =
  | 'checking'
  | 'authenticated'
  | 'warning'
  | 'locking'
  | 'locked'
  | 'reauthenticating'
  | 'anonymous';

export const IDLE_MS = 30 * 60 * 1000;
export const WARNING_LEAD_MS = 2 * 60 * 1000;
export const HEARTBEAT_MS = 5000;
export const LEADER_TIMEOUT_MS = 15_000;
export const DRAFT_SAVE_MS = 60_000;
export const LEADER_KEY = 'hermes-session-leader';
const ACTIVITY_THROTTLE_MS = 5000;
const FOLLOWER_REFRESH_WAIT_MS = 5000;
const ENCRYPT_TIMEOUT_MS = 10_000;
const CHANNEL = 'hermes-session';
const EVENT_PREFIX = 'hermes-session-';
const ACTIVITY_EVENTS = ['pointerdown', 'keydown', 'touchstart', 'scroll'] as const;
const HIDDEN: ReadonlySet<SessionState> = new Set(['locking', 'locked', 'reauthenticating']);

type TabEvent = 'activity' | 'lock' | 'refresh-request' | 'refreshed';
interface TabMessage {
  type: TabEvent;
  id: string;
  from: string;
}
interface Leader {
  id: string;
  at: number;
}

function readLeader(): Leader | null {
  try {
    const raw = localStorage.getItem(LEADER_KEY);
    const v = raw ? (JSON.parse(raw) as Partial<Leader>) : null;
    return v && typeof v.id === 'string' && typeof v.at === 'number' ? { id: v.id, at: v.at } : null;
  } catch {
    return null;
  }
}

/**
 * Session lifecycle (FRONTEND.md §7.3): idle warning and lock, refresh, reconnect,
 * multi-tab coordination (one leader talks to /session/refresh and /session/lock)
 * and server-encrypted draft capture (periodic and on lock).
 */
@Injectable({ providedIn: 'root' })
export class SessionCoordinator {
  private readonly api = inject(SessionApi);
  private readonly auth = inject(Authenticate);
  private readonly drafts = inject(DraftRegistry);
  private readonly store = inject(EncryptedDraftStore);
  private readonly destroyRef = inject(DestroyRef);

  readonly state = signal<SessionState>('checking');
  readonly remainingMs = signal(IDLE_MS);
  readonly draftSaveFailed = signal(false);
  readonly hidesContent = computed(() => HIDDEN.has(this.state()));

  // Not crypto.randomUUID(): it is missing outside secure contexts (plain-http intranet hosts).
  private readonly tabId = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
  private seq = 0;
  private lastActivity = Date.now();
  private lastActivitySent = 0;
  private lastHeartbeat = 0;
  private lastDraftSave = Date.now();
  private started = false;
  private saving = false;
  private refreshing = false;
  private channel: BroadcastChannel | null = null;
  private readonly seen = new Set<string>();
  /** Last payload successfully encrypted per draft type, to skip unchanged saves. */
  private readonly saved = new Map<string, string>();
  private readonly refreshed$ = new Subject<void>();

  start(): void {
    if (this.started) return;
    this.started = true;
    const listeners = new AbortController();
    const { signal } = listeners;
    for (const ev of ACTIVITY_EVENTS) {
      window.addEventListener(ev, (e) => this.onActivity(e), { passive: true, capture: true, signal });
    }
    if (typeof BroadcastChannel !== 'undefined') {
      this.channel = new BroadcastChannel(CHANNEL);
      this.channel.onmessage = (e: MessageEvent<TabMessage>) => this.onMessage(e.data);
    }
    window.addEventListener('storage', (e) => this.onStorage(e), { signal });
    window.addEventListener('pagehide', () => this.releaseLeadership(), { signal });
    this.heartbeat();
    const ticker = setInterval(() => this.tick(), 1000);
    this.destroyRef.onDestroy(() => {
      listeners.abort();
      clearInterval(ticker);
      this.channel?.close();
    });
    this.checkSession();
  }

  /** GET /session; the server idle deadline is trusted only between 5 s and 30 min away. */
  checkSession(): void {
    this.api.status().subscribe({
      next: (s) => {
        const left = s.idle_expires_at ? Date.parse(s.idle_expires_at) - Date.now() : NaN;
        const trusted = left > 5000 && left <= IDLE_MS ? left : IDLE_MS;
        this.lastActivity = Date.now() - (IDLE_MS - trusted);
        this.remainingMs.set(trusted);
        this.state.set('authenticated');
      },
      error: (err: { status?: number }) => {
        // 401 = no usable session. A network or server failure keeps the cached sign-in.
        this.state.set(err?.status !== 401 && this.auth.isLoggedIn() ? 'authenticated' : 'anonymous');
      },
    });
  }

  /**
   * Leader: POST /session/refresh (401/403 locks, other failures keep the warning).
   * Follower: asks the leader, updates optimistically, and resolves when the leader confirms.
   */
  refresh$(): Observable<boolean> {
    if (!this.isLeader()) {
      this.broadcast('refresh-request');
      this.markRefreshed();
      return this.refreshed$.pipe(
        take(1),
        map(() => true),
        timeout({ first: FOLLOWER_REFRESH_WAIT_MS, with: () => of(false) }),
      );
    }
    return this.api.refresh().pipe(
      tap({
        subscribe: () => (this.refreshing = true),
        next: () => {
          this.markRefreshed();
          this.broadcast('refreshed');
        },
      }),
      map(() => true),
      catchError((err: { status?: number }) => {
        if (err?.status === 401 || err?.status === 403) this.lock();
        return of(false);
      }),
      finalize(() => (this.refreshing = false)),
    );
  }

  stayConnected(): void {
    this.refresh$().subscribe();
  }

  lock(): void {
    void this.lockAndCapture(true);
  }

  reconnect(): void {
    saveReturnUrl(window.location.pathname + window.location.search);
    this.state.set('reauthenticating');
    this.auth.login();
    // Mock mode navigates in-app instead of reloading the page: re-check so /sso can render.
    if (environment.mock) this.checkSession();
  }

  /** Call when a draft is submitted or abandoned: removes the local and server copies. */
  clearDraft(type: string): void {
    this.saved.delete(type);
    this.clearLocal(type).catch(() => undefined);
    this.api.deleteDraftsByType(type).subscribe({ error: () => undefined });
  }

  /** True when this tab owns the leader key (or no key is readable: single-tab fallback). */
  isLeader(): boolean {
    const leader = readLeader();
    return leader === null || leader.id === this.tabId;
  }

  private async lockAndCapture(origin: boolean): Promise<void> {
    if (this.hidesContent() || this.state() === 'anonymous') return;
    // Serialize before hiding the outlet: hiding destroys the components that own the drafts.
    const snapshot = this.snapshotDirty();
    this.state.set('locking');
    this.drafts.clearAll();
    const failed = await this.persist(snapshot.items);
    this.draftSaveFailed.set(snapshot.failed || failed);
    this.auth.clearUserInfo();
    this.state.set('locked');
    if (origin) this.broadcast('lock');
    if (this.isLeader()) this.api.lock().subscribe({ error: () => undefined });
  }

  private async periodicSave(): Promise<void> {
    this.saving = true;
    try {
      const snapshot = this.snapshotDirty();
      if (!snapshot.items.length && !snapshot.failed) return;
      const failed = await this.persist(snapshot.items);
      this.draftSaveFailed.set(snapshot.failed || failed);
    } finally {
      this.saving = false;
    }
  }

  private snapshotDirty(): { items: DraftEncryptRequest[]; failed: boolean } {
    const items: DraftEncryptRequest[] = [];
    let failed = false;
    for (const h of this.drafts.dirty()) {
      try {
        items.push({
          draft_type: h.type,
          schema_version: h.schemaVersion,
          label: h.label?.() ?? null,
          payload: h.serialize(),
        });
      } catch {
        failed = true;
      }
    }
    return { items, failed };
  }

  /** Encrypts each changed draft server-side, then keeps the envelope locally. True if one failed. */
  private async persist(items: DraftEncryptRequest[]): Promise<boolean> {
    let failed = false;
    for (const draft of items) {
      const fingerprint = JSON.stringify(draft);
      if (this.saved.get(draft.draft_type) === fingerprint) continue;
      try {
        const envelope = await firstValueFrom(
          this.api.encryptDraft(draft).pipe(timeout(ENCRYPT_TIMEOUT_MS)),
        );
        this.saved.set(draft.draft_type, fingerprint);
        // The server keeps the authoritative copy (one per type), so the local copy is best effort.
        await this.clearLocal(draft.draft_type)
          .then(() => this.store.put(envelope))
          .catch(() => undefined);
      } catch {
        failed = true;
      }
    }
    return failed;
  }

  private async clearLocal(type: string): Promise<void> {
    const entries = await this.store.list();
    await Promise.all(
      entries.filter((e) => e.draft_type === type).map((e) => this.store.delete(e.draft_id)),
    );
  }

  private tick(): void {
    const now = Date.now();
    if (now - this.lastHeartbeat >= HEARTBEAT_MS) this.heartbeat();
    const s = this.state();
    if (s !== 'authenticated' && s !== 'warning') return;
    const left = IDLE_MS - (now - this.lastActivity);
    this.remainingMs.set(Math.max(0, left));
    if (left <= 0) {
      this.lock();
      return;
    }
    if (left <= WARNING_LEAD_MS && s === 'authenticated') this.state.set('warning');
    if (now - this.lastDraftSave >= DRAFT_SAVE_MS && !this.saving) {
      this.lastDraftSave = now;
      void this.periodicSave();
    }
  }

  private onActivity(e: Event): void {
    if (!e.isTrusted) return;
    // During warning/lock only an explicit "stay connected" resets the countdown.
    if (this.state() !== 'authenticated') return;
    const now = Date.now();
    if (now - this.lastActivitySent < ACTIVITY_THROTTLE_MS) return;
    this.lastActivitySent = now;
    this.touch();
    this.broadcast('activity');
  }

  private touch(): void {
    this.lastActivity = Date.now();
    this.remainingMs.set(IDLE_MS);
  }

  private markRefreshed(): void {
    this.touch();
    if (!this.hidesContent()) this.state.set('authenticated');
  }

  // ---- Multi-tab ----

  private heartbeat(): void {
    const now = Date.now();
    this.lastHeartbeat = now;
    const leader = readLeader();
    if (!leader || leader.id === this.tabId || now - leader.at > LEADER_TIMEOUT_MS) {
      try {
        localStorage.setItem(LEADER_KEY, JSON.stringify({ id: this.tabId, at: now }));
      } catch {
        /* storage disabled: isLeader() falls back to single-tab mode */
      }
    }
  }

  private releaseLeadership(): void {
    if (readLeader()?.id === this.tabId) localStorage.removeItem(LEADER_KEY);
  }

  private broadcast(type: TabEvent): void {
    const msg: TabMessage = { type, id: `${this.tabId}:${++this.seq}`, from: this.tabId };
    this.channel?.postMessage(msg);
    try {
      localStorage.setItem(EVENT_PREFIX + type, JSON.stringify(msg));
    } catch {
      /* storage disabled: BroadcastChannel only */
    }
  }

  private onStorage(e: StorageEvent): void {
    if (e.key === LEADER_KEY || !e.key?.startsWith(EVENT_PREFIX) || !e.newValue) return;
    try {
      this.onMessage(JSON.parse(e.newValue) as TabMessage);
    } catch {
      /* foreign or corrupt value */
    }
  }

  /** Both transports deliver the same message: the id makes handling idempotent. */
  private onMessage(msg: TabMessage | null): void {
    if (!msg || typeof msg.id !== 'string' || msg.from === this.tabId || this.seen.has(msg.id)) return;
    if (this.seen.size > 200) this.seen.clear();
    this.seen.add(msg.id);
    switch (msg.type) {
      case 'activity':
        if (this.state() === 'authenticated') this.touch();
        break;
      case 'refreshed':
        this.markRefreshed();
        this.refreshed$.next();
        break;
      case 'refresh-request':
        if (this.isLeader() && !this.refreshing) this.refresh$().subscribe();
        break;
      case 'lock':
        void this.lockAndCapture(false);
        break;
    }
  }
}
