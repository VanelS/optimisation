import { Injectable } from '@angular/core';
import { DraftEnvelope } from './session-api.service';

const DB_NAME = 'hermes-drafts';
const DB_VERSION = 2;
const STORE = 'envelopes';
export const DRAFT_STORAGE_QUOTA_EXCEEDED = 'DRAFT_STORAGE_QUOTA_EXCEEDED';

/** True while the envelope has not expired (unparseable expiry counts as expired). */
export function isLiveEnvelope(envelope: Pick<DraftEnvelope, 'expires_at'>, now = Date.now()): boolean {
  const expires = Date.parse(envelope.expires_at);
  return Number.isFinite(expires) && expires > now;
}

/** Quota failures become a stable error code; anything else is passed through. */
export function toStoreError(err: unknown): unknown {
  const name = (err as { name?: string } | null)?.name;
  return name === 'QuotaExceededError' ? new Error(DRAFT_STORAGE_QUOTA_EXCEEDED) : err;
}

function request<T>(req: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(toStoreError(req.error));
  });
}

/**
 * Local copy of server-encrypted drafts (IndexedDB). Only envelopes are stored: the
 * plaintext never touches the disk, only the back end can decrypt.
 */
@Injectable({ providedIn: 'root' })
export class EncryptedDraftStore {
  private db?: Promise<IDBDatabase>;

  async put(envelope: DraftEnvelope): Promise<void> {
    await this.write((store) => store.put(envelope));
  }

  /** Live envelopes, newest first; expired ones are deleted on the way. */
  async list(): Promise<DraftEnvelope[]> {
    const db = await this.open();
    const all = await request(db.transaction(STORE).objectStore(STORE).getAll() as IDBRequest<DraftEnvelope[]>);
    const now = Date.now();
    const expired = all.filter((e) => !isLiveEnvelope(e, now));
    if (expired.length) await this.write((store) => expired.forEach((e) => store.delete(e.draft_id)));
    return all
      .filter((e) => isLiveEnvelope(e, now))
      .sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  }

  async delete(draftId: string): Promise<void> {
    await this.write((store) => store.delete(draftId));
  }

  async clear(): Promise<void> {
    await this.write((store) => store.clear());
  }

  private async write(run: (store: IDBObjectStore) => void): Promise<void> {
    const db = await this.open();
    const tx = db.transaction(STORE, 'readwrite');
    run(tx.objectStore(STORE));
    await new Promise<void>((resolve, reject) => {
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(toStoreError(tx.error));
      tx.onabort = () => reject(toStoreError(tx.error));
    });
  }

  private open(): Promise<IDBDatabase> {
    if (typeof indexedDB === 'undefined') return Promise.reject(new Error('IndexedDB unavailable'));
    this.db ??= new Promise<IDBDatabase>((resolve, reject) => {
      const req = indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = () => {
        const db = req.result;
        const store = db.objectStoreNames.contains(STORE)
          ? req.transaction!.objectStore(STORE)
          : db.createObjectStore(STORE, { keyPath: 'draft_id' });
        if (!store.indexNames.contains('draft_type')) store.createIndex('draft_type', 'draft_type');
        if (!store.indexNames.contains('updated_at')) store.createIndex('updated_at', 'updated_at');
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(toStoreError(req.error));
    }).catch((err: unknown) => {
      this.db = undefined; // allow a later retry (e.g. after a transient blocked open)
      throw err;
    });
    return this.db;
  }
}
