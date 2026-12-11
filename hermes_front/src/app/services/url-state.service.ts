import { Injectable, inject } from '@angular/core';
import { ActivatedRoute, Router } from '@angular/router';

/** Reads/writes list state (search, sort, page, filters) in the query string. */
@Injectable({ providedIn: 'root' })
export class UrlStateService {
  private readonly router = inject(Router);
  private lastControlsUrl = '/controls';
  private executionOrigin = '/executions';

  /**
   * Where the back link of an execution page leads: the page the user was on before opening it
   * (dashboard, control tab, filtered list). Call while the page is being created.
   */
  executionBackUrl(): string {
    const prev = this.router.currentNavigation()?.previousNavigation?.finalUrl?.toString();
    // A sub-page of an execution (its audit) is not an origin: keep the one recorded on the way in.
    if (prev && !prev.startsWith('/executions/')) this.executionOrigin = prev;
    return this.executionOrigin;
  }

  getParam(route: ActivatedRoute, key: string): string | null {
    return route.snapshot.queryParamMap.get(key);
  }
  getNumberParam(route: ActivatedRoute, key: string, fallback: number): number {
    const n = Number(this.getParam(route, key));
    return Number.isFinite(n) && n > 0 ? n : fallback;
  }
  /** Merges params; null/'' removes the key. */
  setParams(route: ActivatedRoute, params: Record<string, string | number | null | undefined>): void {
    const clean: Record<string, string | number | null> = {};
    for (const [k, v] of Object.entries(params)) clean[k] = v === '' || v === undefined ? null : v;
    void this.router.navigate([], {
      relativeTo: route,
      queryParams: clean,
      queryParamsHandling: 'merge',
      replaceUrl: true,
    });
  }
  setLastControlsUrl(url: string): void {
    this.lastControlsUrl = url;
  }
  getLastControlsUrl(): string {
    return this.lastControlsUrl;
  }
}
