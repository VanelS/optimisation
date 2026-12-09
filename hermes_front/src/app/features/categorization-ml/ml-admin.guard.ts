import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { catchError, map, of } from 'rxjs';
import { Authenticate } from '../../services/authenticate';

/** Admin pages: checks the server session role (not the simulated view mode). */
export const mlAdminGuard: CanActivateFn = () => {
  const auth = inject(Authenticate);
  const router = inject(Router);
  return auth.me().pipe(
    map((u) => (u.role === 'admin' ? true : router.createUrlTree(['/']))),
    catchError(() => of(router.createUrlTree(['/login']))),
  );
};
