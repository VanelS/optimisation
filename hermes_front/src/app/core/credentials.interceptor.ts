import { HttpInterceptorFn } from '@angular/common/http';

export const CSRF_COOKIE = 'hermes_csrf';
const SAFE_METHODS = new Set(['GET', 'HEAD', 'OPTIONS']);

export function readCookie(name: string): string | null {
  const match = document.cookie.split('; ').find((c) => c.startsWith(`${name}=`));
  return match ? decodeURIComponent(match.slice(name.length + 1)) : null;
}

/** Sends the session cookie on every call and the double-submit CSRF token on every write. */
export const credentialsInterceptor: HttpInterceptorFn = (req, next) => {
  let headers = req.headers;
  if (!SAFE_METHODS.has(req.method) && !headers.has('X-CSRF-Token')) {
    const token = readCookie(CSRF_COOKIE);
    if (token) headers = headers.set('X-CSRF-Token', token);
  }
  return next(req.clone({ withCredentials: true, headers }));
};
