import { Injectable, inject } from '@angular/core';
import { ToastService } from '../core/toast.service';

/** A piece of in-progress UI state that survives a session lock (encrypted server-side). */
export interface DraftHandler<T = unknown> {
  type: string;
  schemaVersion: number;
  label?: () => string;
  serialize(): T;
  validate(payload: unknown): payload is T;
  restore(payload: T): void;
  clear(): void;
  isDirty(): boolean;
}

interface Pending {
  schemaVersion: number;
  payload: unknown;
}

@Injectable({ providedIn: 'root' })
export class DraftRegistry {
  private readonly toast = inject(ToastService);
  private readonly handlers = new Map<string, DraftHandler>();
  private readonly pending = new Map<string, Pending>();

  /** Returns the unregister function (call it in DestroyRef.onDestroy). */
  register<T>(handler: DraftHandler<T>): () => void {
    this.handlers.set(handler.type, handler as DraftHandler);
    const queued = this.pending.get(handler.type);
    if (queued) {
      this.pending.delete(handler.type);
      this.apply(handler as DraftHandler, queued);
    }
    return () => {
      if (this.handlers.get(handler.type) === handler) this.handlers.delete(handler.type);
    };
  }

  all(): DraftHandler[] {
    return [...this.handlers.values()];
  }
  dirty(): DraftHandler[] {
    return this.all().filter((h) => h.isDirty());
  }

  /** Restores now if the handler is registered, otherwise when it registers (after navigation). */
  queueRestore(type: string, schemaVersion: number, payload: unknown): void {
    const handler = this.handlers.get(type);
    if (handler) this.apply(handler, { schemaVersion, payload });
    else this.pending.set(type, { schemaVersion, payload });
  }

  clearAll(): void {
    this.handlers.forEach((h) => h.clear());
    this.pending.clear();
  }

  private apply(handler: DraftHandler, draft: Pending): void {
    if (draft.schemaVersion !== handler.schemaVersion || !handler.validate(draft.payload)) {
      this.toast.show('DRAFTS.INCOMPATIBLE');
      return;
    }
    handler.restore(draft.payload);
  }
}
