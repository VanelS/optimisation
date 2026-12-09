import { HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { inject } from '@angular/core';
import { catchError, switchMap, throwError } from 'rxjs';
import { environment } from '../environments/environment';
import { SessionCoordinator } from '../services/session-coordinator';

const SKIPPED = new Set([
  '/login',
  '/openid',
  '/logout',
  '/session',
  '/session/refresh',
  '/session/lock',
  '/session/drafts/encrypt',
  '/session/drafts/decrypt',
  '/me',
]);
const RETRY_HEADER = 'X-Hermes-Retry';

function apiPath(url: string): string {
  const base = environment.apiUrl.replace(/\/$/, '');
  const path = url.startsWith(base) ? url.slice(base.length) : url;
  return path.split('?')[0].replace(/^\/api(?=\/)/, '');
}

/** 401 on a read: refresh the session once and retry. Any other 401: lock the session. */
export const sessionInterceptor: HttpInterceptorFn = (req, next) => {
  if (SKIPPED.has(apiPath(req.url))) return next(req);
  const session = inject(SessionCoordinator);
  return next(req).pipe(
    catchError((err: unknown) => {
      if (!(err instanceof HttpErrorResponse) || err.status !== 401) return throwError(() => err);
      const canRetry = (req.method === 'GET' || req.method === 'HEAD') && !req.headers.has(RETRY_HEADER);
      if (!canRetry) {
        session.lock();
        return throwError(() => err);
      }
      return session.refresh$().pipe(
        switchMap((ok) =>
          ok ? next(req.clone({ headers: req.headers.set(RETRY_HEADER, '1') })) : throwError(() => err),
        ),
      );
    }),
  );
};
