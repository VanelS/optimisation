import { MOCK_CONTROLS, MOCK_EXECUTIONS, MOCK_USER } from './fixtures';
import { MockRoute, fail, reply } from './mock-types';

/** Auth, session and the shared list endpoints every area relies on. */
export const coreMocks: MockRoute[] = [
  { method: 'GET', path: /^\/me$/, handle: () => MOCK_USER },
  { method: 'POST', path: /^\/logout$/, handle: () => ({}) },
  {
    method: 'GET',
    path: /^\/session$/,
    handle: () => ({
      status: 'active',
      user: MOCK_USER,
      idle_expires_at: new Date(Date.now() + 30 * 60 * 1000).toISOString(),
      absolute_expires_at: new Date(Date.now() + 8 * 3600 * 1000).toISOString(),
    }),
  },
  { method: 'POST', path: /^\/session\/refresh$/, handle: () => ({ status: 'active', user: MOCK_USER }) },
  { method: 'POST', path: /^\/session\/lock$/, handle: () => ({ status: 'locked' }) },
  { method: 'DELETE', path: /^\/session\/drafts\/by-type\/[^/]+$/, handle: () => ({ status: 'deleted' }) },
  { method: 'GET', path: /^\/health$/, handle: () => reply(200, { status: 'ok' }) },

  // ---- Shared lists ----
  { method: 'GET', path: /^\/controls$/, handle: () => MOCK_CONTROLS },
  {
    method: 'GET',
    path: /^\/controls\/([^/]+)$/,
    handle: ({ params: [id] }) =>
      MOCK_CONTROLS.find((c) => c.control_id === id) ?? fail(404, `Control '${id}' not found`),
  },
  {
    method: 'GET',
    path: /^\/executions$/,
    handle: ({ query }) => {
      const control = query.get('control_id');
      const status = query.get('status');
      const since = query.get('since');
      const until = query.get('until');
      const limit = Number(query.get('limit') ?? 100);
      const offset = Number(query.get('offset') ?? 0);
      return MOCK_EXECUTIONS.filter(
        (e) =>
          (!control || e.control_id === control) &&
          (!status || e.status === status) &&
          (!since || (e.started_at ?? '') >= since) &&
          (!until || (e.started_at ?? '').slice(0, 10) <= until),
      ).slice(offset, offset + limit);
    },
  },
];
