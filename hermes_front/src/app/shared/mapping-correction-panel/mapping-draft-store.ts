import { Injectable } from '@angular/core';

/**
 * In-memory formula drafts per mapping source (key = control + source sha256), so closing the
 * launch drawer does not lose corrections. Lost on page reload by design: nothing is persisted.
 */
@Injectable({ providedIn: 'root' })
export class MappingDraftStore {
  private readonly drafts = new Map<string, Map<string, string>>();

  read(key: string): Map<string, string> {
    return new Map(this.drafts.get(key) ?? []);
  }

  write(key: string, drafts: Map<string, string>): void {
    if (drafts.size) this.drafts.set(key, new Map(drafts));
    else this.drafts.delete(key);
  }
}
