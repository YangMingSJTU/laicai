import { requirePreviewRead } from './restore-preview-mode';

// Authentication is an independent access boundary; business DTOs and permissions stay unchanged.
export class ApiAccessError extends Error {
  constructor(readonly code: 'ACCESS_CLOSED' | 'SESSION_CHANGED' | 'INVALID_API_TARGET') {
    super(code);
    this.name = 'ApiAccessError';
  }
}

export type AccessEndReason = 'expired' | 'unauthorized';
export type ApiAccessLease = {
  readonly deadline: number;
  readonly csrfToken: string;
  readonly onEnd: (reason: AccessEndReason) => void;
  live: boolean;
};

let enabled = false;
let active: ApiAccessLease | null = null;

export function configureApiAccess(value: boolean) {
  if (active) active.live = false;
  active = null;
  enabled = value;
}

export function admitApiAccess(
  csrfToken: string,
  deadline: number,
  onEnd: ApiAccessLease['onEnd'],
): ApiAccessLease {
  if (!enabled || !/^[0-9a-f]{64}$/.test(csrfToken) || !Number.isFinite(deadline))
    throw new ApiAccessError('ACCESS_CLOSED');
  if (active) active.live = false;
  const lease = { csrfToken, deadline, onEnd, live: true };
  active = lease;
  return lease;
}

export function retireApiAccess(lease: ApiAccessLease) {
  lease.live = false;
  if (active === lease) active = null;
}

export function checkApiAccess(lease: ApiAccessLease): boolean {
  if (!enabled || active !== lease || !lease.live) return false;
  if (performance.now() < lease.deadline) return true;
  retireApiAccess(lease);
  lease.onEnd('expired');
  return false;
}

function current(lease: ApiAccessLease) {
  if (!checkApiAccess(lease)) throw new ApiAccessError('SESSION_CHANGED');
}

// A response's body may finish after logout. Do not hand that old body to a business callback.
function guardedResponse(response: Response, lease: ApiAccessLease): Response {
  return new Proxy(response, {
    get(target, key) {
      if (key === 'clone')
        return () => {
          current(lease);
          return guardedResponse(target.clone(), lease);
        };
      const value: unknown = Reflect.get(target, key, target);
      if (['json', 'text', 'blob', 'arrayBuffer', 'formData', 'bytes'].includes(String(key)))
        return async (...args: unknown[]) => {
          current(lease);
          const result: unknown = await Reflect.apply(
            value as (...args: unknown[]) => unknown,
            target,
            args,
          );
          current(lease);
          return result;
        };
      return typeof value === 'function' ? value.bind(target) : value;
    },
  });
}

export function apiFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  requirePreviewRead(input, init);
  // The default-off path deliberately preserves existing fetch arguments and semantics.
  if (!enabled) return fetch(input, init);
  return protectedFetch(input, init);
}

async function protectedFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const lease = active;
  if (!lease || !checkApiAccess(lease)) throw new ApiAccessError('ACCESS_CLOSED');
  const url = new URL(input instanceof Request ? input.url : String(input), window.location.href);
  if (
    url.origin !== window.location.origin ||
    (url.pathname !== '/api/v1' && !url.pathname.startsWith('/api/v1/')) ||
    url.username ||
    url.password ||
    url.hash
  )
    throw new ApiAccessError('INVALID_API_TARGET');
  const method = (init?.method ?? (input instanceof Request ? input.method : 'GET')).toUpperCase();
  const headers = new Headers(input instanceof Request ? input.headers : undefined);
  new Headers(init?.headers).forEach((value, key) => headers.set(key, value));
  if (!['GET', 'HEAD', 'OPTIONS'].includes(method)) headers.set('X-Laicai-CSRF', lease.csrfToken);
  const response = await fetch(input, {
    ...init,
    headers,
    credentials: 'same-origin',
    cache: 'no-store',
    redirect: 'error',
  });
  current(lease);
  if (response.status === 401) {
    retireApiAccess(lease);
    lease.onEnd('unauthorized');
    throw new ApiAccessError('SESSION_CHANGED');
  }
  return guardedResponse(response, lease);
}
