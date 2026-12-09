const notResumable = (): null => null;

/** Where to reopen a resumed draft; `null` means the draft cannot be resumed from the SSO page. */
export const DRAFT_ROUTES: Record<string, (payload: unknown) => string | null> = {
  'control-creation': () => '/parametres',
  'dataset-store': () => '/charger-donnees',
  'control-detail': (payload) => {
    const { controlId, tab } = (payload ?? {}) as { controlId?: unknown; tab?: unknown };
    if (typeof controlId !== 'string' || !controlId) return null;
    const segment = typeof tab === 'string' && /^[a-z-]+$/.test(tab) ? tab : 'results';
    return `/controls/${encodeURIComponent(controlId)}/${segment}`;
  },
  disposition: notResumable,
};

export function getDraftRoute(type: string, payload: unknown): string | null {
  return Object.hasOwn(DRAFT_ROUTES, type) ? DRAFT_ROUTES[type](payload) : null;
}

/** Known type with a route (the payload may still lack what the route needs). */
export function isResumableType(type: string): boolean {
  return Object.hasOwn(DRAFT_ROUTES, type) && DRAFT_ROUTES[type] !== notResumable;
}
