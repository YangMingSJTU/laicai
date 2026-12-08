export type AccessSession = {
  contract: 'single-user-session/v1';
  mode: 'disabled' | 'password';
  state: 'disabled' | 'anonymous' | 'authenticated';
  csrf_token: string | null;
  expires_in_seconds: number | null;
};
export type AccessRegistration = {
  action: 'login' | 'logout';
  id: string | null;
  status: 'recorded' | 'unconfirmed' | 'read_only';
};
export type ReceivedAccessSession = {
  session: AccessSession;
  deadline: number | null;
  registration: AccessRegistration | null;
};
export function accessRegistration(
  action: 'login' | 'logout',
  headers?: Headers,
): AccessRegistration {
  const id = headers?.get('X-Laicai-Access-Audit-ID');
  const status = headers?.get('X-Laicai-Access-Audit-Status');
  if (
    id &&
    /^[0-9a-f]{32}$/.test(id) &&
    (status === 'recorded' || status === 'unconfirmed' || status === 'read_only')
  )
    return { action, id, status };
  return { action, id: null, status: 'unconfirmed' };
}
export class AccessRequestError extends Error {
  constructor(
    readonly code: 'UNAVAILABLE' | 'INVALID_RESPONSE' | 'LOGIN_REJECTED' | 'RATE_LIMITED',
    readonly registration: AccessRegistration | null = null,
  ) {
    super(code);
    this.name = 'AccessRequestError';
  }
}

export function parseAccessSession(value: unknown): AccessSession {
  const invalid = () => new AccessRequestError('INVALID_RESPONSE');
  if (typeof value !== 'object' || value === null || Array.isArray(value)) throw invalid();
  const keys = ['contract', 'mode', 'state', 'csrf_token', 'expires_in_seconds'];
  const row = value as Record<string, unknown>;
  if (
    Object.keys(row).length !== keys.length ||
    !keys.every((key) => Object.hasOwn(row, key)) ||
    row.contract !== 'single-user-session/v1'
  )
    throw invalid();
  if (row.state === 'authenticated') {
    if (
      row.mode !== 'password' ||
      typeof row.csrf_token !== 'string' ||
      !/^[0-9a-f]{64}$/.test(row.csrf_token) ||
      !Number.isSafeInteger(row.expires_in_seconds) ||
      Number(row.expires_in_seconds) < 1 ||
      Number(row.expires_in_seconds) > 28800
    )
      throw invalid();
  } else if (
    !(
      (row.mode === 'disabled' && row.state === 'disabled') ||
      (row.mode === 'password' && row.state === 'anonymous')
    ) ||
    row.csrf_token !== null ||
    row.expires_in_seconds !== null
  )
    throw invalid();
  return row as AccessSession;
}

async function requestWithinBudget(
  path: 'session' | 'login' | 'logout',
  init: RequestInit,
  signal: AbortSignal,
): Promise<ReceivedAccessSession> {
  const started = performance.now();
  let registration = path === 'session' ? null : accessRegistration(path);
  let response: Response;
  try {
    response = await fetch(`/api/v1/auth/${path}`, {
      ...init,
      signal,
      credentials: 'same-origin',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json', ...init.headers },
    });
  } catch {
    throw new AccessRequestError('UNAVAILABLE', registration);
  }
  if (path !== 'session') registration = accessRegistration(path, response.headers);
  if (path === 'login' && response.status === 429)
    throw new AccessRequestError('RATE_LIMITED', registration);
  if (path === 'login' && response.status === 401)
    throw new AccessRequestError('LOGIN_REJECTED', registration);
  if (response.status !== 200) throw new AccessRequestError('UNAVAILABLE', registration);
  if (
    response.redirected ||
    !/^application\/json(?:\s*;|$)/i.test(response.headers.get('content-type') ?? '') ||
    !/(?:^|,)\s*no-store\s*(?:,|$)/i.test(response.headers.get('cache-control') ?? '')
  )
    throw new AccessRequestError('INVALID_RESPONSE', registration);
  let session: AccessSession;
  try {
    const body = await response.text();
    if (new TextEncoder().encode(body).length > 4096)
      throw new AccessRequestError('INVALID_RESPONSE');
    session = parseAccessSession(JSON.parse(body));
  } catch {
    throw new AccessRequestError('INVALID_RESPONSE', registration);
  }
  // An explicitly enabled entry never downgrades itself to an unprotected application.
  if (
    session.mode !== 'password' ||
    (path === 'login' && session.state !== 'authenticated') ||
    (path === 'logout' && session.state !== 'anonymous')
  )
    throw new AccessRequestError('INVALID_RESPONSE', registration);
  const deadline =
    session.expires_in_seconds === null ? null : started + session.expires_in_seconds * 1000;
  if (deadline !== null && performance.now() >= deadline)
    throw new AccessRequestError('INVALID_RESPONSE', registration);
  return { session, deadline, registration };
}

async function request(
  path: 'session' | 'login' | 'logout',
  init: RequestInit = {},
): Promise<ReceivedAccessSession> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), 10_000);
  try {
    return await requestWithinBudget(path, init, controller.signal);
  } catch (error) {
    if (controller.signal.aborted)
      throw new AccessRequestError(
        'UNAVAILABLE',
        error instanceof AccessRequestError
          ? error.registration
          : path === 'session'
            ? null
            : accessRegistration(path),
      );
    throw error;
  } finally {
    window.clearTimeout(timer);
  }
}

export function getAccessSession() {
  return request('session');
}
export function loginAccess(password: string) {
  return request('login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Laicai-Request': 'same-origin' },
    body: JSON.stringify({ password }),
  });
}
export function logoutAccess(csrfToken: string) {
  return request('logout', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Laicai-CSRF': csrfToken },
    body: '{}',
  });
}
