import { afterEach, describe, expect, it, vi } from 'vitest';
import { getAccessSession, loginAccess, logoutAccess, parseAccessSession } from './access-api';

const authenticated = {
  contract: 'single-user-session/v1',
  mode: 'password',
  state: 'authenticated',
  csrf_token: 'a'.repeat(64),
  expires_in_seconds: 1800,
};
const anonymous = {
  contract: 'single-user-session/v1',
  mode: 'password',
  state: 'anonymous',
  csrf_token: null,
  expires_in_seconds: null,
};
function response(value: unknown, status = 200) {
  return new Response(JSON.stringify(value), {
    status,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
}
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('single-user access DTO and requests', () => {
  it.each(['recorded', 'unconfirmed', 'read_only'] as const)(
    'keeps valid authentication independent from registration status%s',
    async (status) => {
      const reply = response(authenticated);
      reply.headers.set('X-Laicai-Access-Audit-ID', 'c'.repeat(32));
      reply.headers.set('X-Laicai-Access-Audit-Status', status);
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(reply));
      const result = await loginAccess('synthetic-password');
      expect(result.session).toEqual(authenticated);
      expect(result.registration).toEqual({ action: 'login', id: 'c'.repeat(32), status });
    },
  );
  it.each([
    [null, null],
    ['c'.repeat(32), null],
    [null, 'recorded'],
    ['C'.repeat(32), 'recorded'],
    ['c'.repeat(64), 'recorded'],
    ['c'.repeat(32), 'PRIVATE_ARBITRARY_TEXT'],
    ['c'.repeat(32), 'recorded, unconfirmed'],
    ['c'.repeat(32) + ', ' + 'd'.repeat(32), 'recorded'],
  ])(
    'degrades invalid/missing registration metadata%s/%s without failing valid auth',
    async (id, status) => {
      const reply = response(authenticated);
      if (id !== null) reply.headers.set('X-Laicai-Access-Audit-ID', id);
      if (status !== null) reply.headers.set('X-Laicai-Access-Audit-Status', status);
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(reply));
      const result = await loginAccess('synthetic');
      expect(result.session.state).toBe('authenticated');
      expect(result.registration).toEqual({ action: 'login', id: null, status: 'unconfirmed' });
    },
  );
  it('does not manufacture or recover a registration from a session GET, even with headers', async () => {
    const reply = response(authenticated);
    reply.headers.set('X-Laicai-Access-Audit-ID', 'c'.repeat(32));
    reply.headers.set('X-Laicai-Access-Audit-Status', 'recorded');
    const fetcher = vi.fn().mockResolvedValue(reply);
    vi.stubGlobal('fetch', fetcher);
    expect((await getAccessSession()).registration).toBeNull();
    expect(fetcher).toHaveBeenCalledOnce();
  });
  it.each([401, 429])(
    'retains safe registration feedback on rejected login%s without reading its body',
    async (status) => {
      const reply = response({ private: 'PRIVATE' }, status);
      reply.headers.set('X-Laicai-Access-Audit-ID', 'd'.repeat(32));
      reply.headers.set('X-Laicai-Access-Audit-Status', 'recorded');
      const text = vi.spyOn(reply, 'text');
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(reply));
      await expect(loginAccess('not-real')).rejects.toMatchObject({
        code: status === 401 ? 'LOGIN_REJECTED' : 'RATE_LIMITED',
        registration: { action: 'login', id: 'd'.repeat(32), status: 'recorded' },
      });
      expect(text).not.toHaveBeenCalled();
    },
  );
  it('retains receipt metadata when authentication body collection fails, without accepting authentication', async () => {
    const reply = response(authenticated);
    reply.headers.set('X-Laicai-Access-Audit-ID', 'e'.repeat(32));
    reply.headers.set('X-Laicai-Access-Audit-Status', 'recorded');
    vi.spyOn(reply, 'text').mockRejectedValue(new Error('PRIVATE_BODY_ERROR'));
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(reply));
    await expect(loginAccess('not-real')).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
      registration: { status: 'recorded', id: 'e'.repeat(32) },
    });
  });
  it('never substitutes successful registration for an expired authentication lease or valid logout body', async () => {
    const clock = vi.spyOn(performance, 'now').mockReturnValue(0);
    const reply = response({ ...authenticated, expires_in_seconds: 1 });
    reply.headers.set('X-Laicai-Access-Audit-ID', 'e'.repeat(32));
    reply.headers.set('X-Laicai-Access-Audit-Status', 'recorded');
    vi.stubGlobal(
      'fetch',
      vi.fn().mockImplementation(() => {
        clock.mockReturnValue(1001);
        return Promise.resolve(reply);
      }),
    );
    await expect(loginAccess('not-real')).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
      registration: { status: 'recorded' },
    });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response(authenticated)));
    await expect(logoutAccess('a'.repeat(64))).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
      registration: { action: 'logout', status: 'unconfirmed' },
    });
  });
  it('reports unknown registration on a transport failure with no additional request', async () => {
    const fetcher = vi.fn().mockRejectedValue(new Error('PRIVATE_NETWORK'));
    vi.stubGlobal('fetch', fetcher);
    await expect(logoutAccess('a'.repeat(64))).rejects.toMatchObject({
      code: 'UNAVAILABLE',
      registration: { action: 'logout', id: null, status: 'unconfirmed' },
    });
    expect(fetcher).toHaveBeenCalledOnce();
  });
  it.each(['session', 'login', 'logout'] as const)(
    'bounds the original %s request to ten seconds without retrying or asserting revocation',
    async (path) => {
      vi.useFakeTimers();
      const fetcher = vi.fn(
        (_url: RequestInfo | URL, init: RequestInit) =>
          new Promise<Response>((_resolve, reject) => {
            init.signal?.addEventListener(
              'abort',
              () => reject(new DOMException('Aborted', 'AbortError')),
              { once: true },
            );
          }),
      );
      vi.stubGlobal('fetch', fetcher);
      const pending =
        path === 'session'
          ? getAccessSession()
          : path === 'login'
            ? loginAccess('not-real')
            : logoutAccess('a'.repeat(64));
      const rejected = expect(pending).rejects.toMatchObject({ code: 'UNAVAILABLE' });
      await vi.advanceTimersByTimeAsync(9999);
      expect((fetcher.mock.calls[0][1].signal as AbortSignal).aborted).toBe(false);
      await vi.advanceTimersByTimeAsync(1);
      await rejected;
      expect(fetcher).toHaveBeenCalledTimes(1);
      expect(vi.getTimerCount()).toBe(0);
    },
  );
  it('admits exactly the three contract states without inventing optional fields', () => {
    for (const value of [
      authenticated,
      anonymous,
      { ...anonymous, mode: 'disabled', state: 'disabled' },
    ])
      expect(parseAccessSession(value)).toEqual(value);
  });
  it.each([
    null,
    [],
    {},
    { ...authenticated, extra: 1 },
    { ...authenticated, contract: 'other' },
    { ...authenticated, csrf_token: 'A'.repeat(64) },
    { ...authenticated, csrf_token: null },
    { ...authenticated, expires_in_seconds: 0 },
    { ...authenticated, expires_in_seconds: 28801 },
    { ...authenticated, expires_in_seconds: 1.5 },
    { ...authenticated, mode: 'disabled' },
    { ...anonymous, csrf_token: 'a'.repeat(64) },
    { ...anonymous, expires_in_seconds: 1 },
    { ...anonymous, state: 'unknown' },
    { ...anonymous, mode: 'disabled' },
  ])('rejects an invalid state %j', (value) => {
    expect(() => parseAccessSession(value)).toThrow('INVALID_RESPONSE');
  });
  it('binds expiry to request start, not response arrival, and sends same-origin no-store', async () => {
    const clock = vi.spyOn(performance, 'now').mockReturnValue(100);
    const fetcher = vi.fn().mockImplementation(() => {
      clock.mockReturnValue(500);
      return Promise.resolve(response(authenticated));
    });
    vi.stubGlobal('fetch', fetcher);
    expect((await getAccessSession()).deadline).toBe(1_800_100);
    expect(fetcher.mock.calls[0]).toEqual([
      '/api/v1/auth/session',
      expect.objectContaining({ credentials: 'same-origin', cache: 'no-store', redirect: 'error' }),
    ]);
  });
  it('sends login and logout secrets only in their intended body/header', async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(response(authenticated))
      .mockResolvedValueOnce(response(anonymous));
    vi.stubGlobal('fetch', fetcher);
    await loginAccess('not-a-real-password');
    await logoutAccess('b'.repeat(64));
    expect(fetcher.mock.calls[0]).toEqual([
      '/api/v1/auth/login',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ password: 'not-a-real-password' }),
        headers: expect.objectContaining({ 'X-Laicai-Request': 'same-origin' }),
      }),
    ]);
    expect(fetcher.mock.calls[1]).toEqual([
      '/api/v1/auth/logout',
      expect.objectContaining({
        method: 'POST',
        body: '{}',
        headers: expect.objectContaining({ 'X-Laicai-CSRF': 'b'.repeat(64) }),
      }),
    ]);
  });
  it.each([401, 429])(
    'uses a closed login error for status %i without rendering response text',
    async (status) => {
      vi.stubGlobal(
        'fetch',
        vi.fn().mockResolvedValue(new Response('PRIVATE ERROR BODY', { status })),
      );
      await expect(loginAccess('test')).rejects.toMatchObject({
        code: status === 401 ? 'LOGIN_REJECTED' : 'RATE_LIMITED',
      });
    },
  );
  it('never treats a disabled response as permission for an enabled entry', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(response({ ...anonymous, mode: 'disabled', state: 'disabled' })),
    );
    await expect(getAccessSession()).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it.each([
    new Response('{}', { headers: { 'Content-Type': 'text/html', 'Cache-Control': 'no-store' } }),
    new Response('{}', { headers: { 'Content-Type': 'application/json' } }),
    response('x'.repeat(5000)),
  ])('rejects unexpected transport evidence', async (value) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(value));
    await expect(getAccessSession()).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it('rejects an authenticated logout response instead of claiming revocation', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response(authenticated)));
    await expect(logoutAccess('a'.repeat(64))).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it('does not reuse response latency as a fresh lifetime', async () => {
    const clock = vi.spyOn(performance, 'now').mockReturnValue(100);
    vi.stubGlobal(
      'fetch',
      vi.fn().mockImplementation(() => {
        clock.mockReturnValue(1100);
        return Promise.resolve(response({ ...authenticated, expires_in_seconds: 1 }));
      }),
    );
    await expect(getAccessSession()).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
});
