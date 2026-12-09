interface Env {
  apiUrl?: string;
  mock?: boolean;
  secret?: string;
  ADMIN?: string;
  USER?: string;
  USER_MANAGER?: string;
}

declare global {
  interface Window {
    env?: Env;
  }
}

const env: Env = (typeof window !== 'undefined' && window.env) || {};

/** Runtime configuration, read from /env.js (window.env). No build-time replacement. */
export const environment = {
  apiUrl: env.apiUrl || '/api',
  mock: env.mock === true,
  secret: env.secret || 'hermes',
  ADMIN: env.ADMIN || 'admin',
  USER: env.USER || 'controller',
  USER_MANAGER: env.USER_MANAGER || 'manager',
};
