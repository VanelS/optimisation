import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { catchError, map, of } from 'rxjs';
import { Authenticate } from './authenticate';
import { saveReturnUrl } from './navigation-url';

/**
 * Shell guard: refreshes /me on every activation, then checks `route.data.roles`.
 * Unauthenticated → /login (target URL saved); wrong role → /login?error=unauthorized.
 */
export const authGuard: CanActivateFn = (route, state) => {
  const auth = inject(Authenticate);
  const router = inject(Router);
  const roles = (route.data['roles'] as string[] | undefined) ?? [];
  return auth.me().pipe(
    map(() =>
      roles.length === 0 || auth.hasRoles(roles)
        ? true
        : router.createUrlTree(['/login'], { queryParams: { error: 'unauthorized' } }),
    ),
    catchError(() => {
      auth.clearUserInfo();
      saveReturnUrl(state.url);
      return of(router.createUrlTree(['/login']));
    }),
  );
};
