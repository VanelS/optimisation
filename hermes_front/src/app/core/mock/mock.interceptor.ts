import { HttpErrorResponse, HttpInterceptorFn, HttpResponse } from '@angular/common/http';
import { Observable, delay, dematerialize, materialize, of, throwError } from 'rxjs';
import { environment } from '../../environments/environment';
import { MOCK_ROUTES } from './index';
import { MockReply } from './mock-types';

const LATENCY_MS = 180;

/**
 * Dev-only fake back end, active when window.env.mock === true.
 * Unmatched API calls answer 404 and log a warning so missing fixtures are visible.
 */
export const mockInterceptor: HttpInterceptorFn = (req, next) => {
  if (!environment.mock || !req.url.startsWith(environment.apiUrl)) return next(req);
  const path = decodeURI(req.url.slice(environment.apiUrl.length).split('?')[0]) || '/';

  for (const route of MOCK_ROUTES) {
    if (route.method !== req.method) continue;
    const m = route.path.exec(path);
    if (!m) continue;
    let result: unknown;
    try {
      result = route.handle({
        req,
        params: m.slice(1).map((p) => (p === undefined ? p : decodeURIComponent(p))),
        query: req.params,
        body: req.body,
      });
    } catch (e) {
      console.error('[mock] handler crashed', req.method, path, e);
      result = new MockReply(500, { detail: 'mock handler error' });
    }
    return respond(req.url, result);
  }

  console.warn('[mock] no handler for', req.method, path);
  return respond(req.url, new MockReply(404, { detail: `mock: no handler for ${req.method} ${path}` }));
};

function respond(url: string, result: unknown): Observable<HttpResponse<unknown>> {
  const status = result instanceof MockReply ? result.status : 200;
  const body = result instanceof MockReply ? result.body : result;
  const obs: Observable<HttpResponse<unknown>> =
    status >= 400
      ? throwError(() => new HttpErrorResponse({ url, status, error: body, statusText: 'Mock error' }))
      : of(new HttpResponse({ url, status, body: structuredClone(body) }));
  // delay() does not delay errors, so delay the notification itself.
  return obs.pipe(materialize(), delay(LATENCY_MS), dematerialize());
}
