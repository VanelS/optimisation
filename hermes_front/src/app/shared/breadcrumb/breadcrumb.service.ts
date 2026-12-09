import { Injectable, inject, signal } from '@angular/core';
import { NavigationEnd, Router } from '@angular/router';
import { filter } from 'rxjs';

export interface Crumb {
  /** i18n key, or literal text when `raw` is true. */
  label: string;
  url?: string;
  raw?: boolean;
}

const TOP: Record<string, Crumb> = {
  '': { label: 'NAV.DASHBOARD' },
  controls: { label: 'NAV.CONTROLS', url: '/controls' },
  executions: { label: 'NAV.EXECUTIONS', url: '/executions' },
  analytics: { label: 'NAV.ANALYTICS', url: '/analytics' },
  parametres: { label: 'NAV.SETTINGS', url: '/parametres' },
  'charger-donnees': { label: 'NAV.LOADER' },
  admin: { label: 'NAV.ADMIN' },
  '404': { label: 'NAV.NOT_FOUND' },
};

/** Crumbs derived from the URL; a page may override them with setCustomCrumbs() (reset on navigation). */
@Injectable({ providedIn: 'root' })
export class BreadcrumbService {
  private readonly router = inject(Router);
  readonly crumbs = signal<Crumb[]>([]);

  constructor() {
    this.router.events
      .pipe(filter((e): e is NavigationEnd => e instanceof NavigationEnd))
      .subscribe((e) => this.crumbs.set(this.fromUrl(e.urlAfterRedirects)));
  }

  setCustomCrumbs(crumbs: Crumb[]): void {
    this.crumbs.set(crumbs);
  }
  reset(): void {
    this.crumbs.set(this.fromUrl(this.router.url));
  }

  fromUrl(url: string): Crumb[] {
    const segs = url.split(/[?#]/)[0].split('/').filter(Boolean).map(decodeURIComponent);
    const head = TOP[segs[0] ?? ''];
    if (!head) return [];
    const crumbs: Crumb[] = [];
    if (segs[0] === 'charger-donnees') crumbs.push(TOP['parametres']);
    crumbs.push(head);
    if (segs[0] === 'admin' && segs[1]) crumbs.push({ label: `NAV.ADMIN_${segs[1].toUpperCase().replace(/-/g, '_')}` });
    if (segs[0] === 'controls' && segs[1]) {
      crumbs.push({ label: segs[1], raw: true, url: `/controls/${encodeURIComponent(segs[1])}` });
      const tab = segs[segs.length - 1];
      if (segs.length > 2) crumbs.push({ label: `TABS.${tab.toUpperCase().replace(/-/g, '_')}` });
    }
    if (segs[0] === 'executions' && segs[1]) {
      crumbs.push({ label: segs[1], raw: true, url: `/executions/${encodeURIComponent(segs[1])}` });
      if (segs[2] === 'audit') crumbs.push({ label: 'NAV.AUDIT' });
    }
    crumbs[crumbs.length - 1] = { ...crumbs[crumbs.length - 1], url: undefined };
    return crumbs;
  }
}
