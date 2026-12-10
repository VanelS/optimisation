import { Injectable, computed, signal } from '@angular/core';

/**
 * What the user currently has on screen, published by the page's own components so the
 * assistant can answer about it. Each part of a page publishes under its own key and
 * removes it (null) when it goes away.
 */
@Injectable({ providedIn: 'root' })
export class PageContextService {
  private readonly parts = signal<Record<string, unknown>>({});
  readonly snapshot = computed(() => this.parts());

  set(key: string, value: unknown): void {
    this.parts.update((parts) => {
      const { [key]: _removed, ...rest } = parts;
      return value === null || value === undefined ? rest : { ...rest, [key]: value };
    });
  }
}
