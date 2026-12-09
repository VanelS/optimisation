import { HttpParams, HttpRequest } from '@angular/common/http';

export interface MockContext {
  req: HttpRequest<unknown>;
  /** Regex capture groups of `path` (decoded). */
  params: string[];
  query: HttpParams;
  body: any; // eslint-disable-line @typescript-eslint/no-explicit-any
}

/** Return a plain value for 200, or `reply(status, body)` / `fail(status, detail)`. */
export class MockReply {
  constructor(
    readonly status: number,
    readonly body: unknown,
  ) {}
}
export const reply = (status: number, body: unknown = null) => new MockReply(status, body);
export const fail = (status: number, detail: unknown) => new MockReply(status, { detail });

export interface MockRoute {
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  /** Matched against the URL path after environment.apiUrl, e.g. /^\/controls\/([^/]+)$/ */
  path: RegExp;
  handle: (ctx: MockContext) => unknown;
}
