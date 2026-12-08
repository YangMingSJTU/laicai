import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  admitApiAccess,
  apiFetch,
  checkApiAccess,
  configureApiAccess,
  retireApiAccess,
} from './api-fetch';

const csrf = 'a'.repeat(64);
beforeEach(() => configureApiAccess(false));
afterEach(() => {
  configureApiAccess(false);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
function lease(onEnd = vi.fn(), token = csrf) {
  configureApiAccess(true);
  return admitApiAccess(token, performance.now() + 60_000, onEnd);
}
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((accept) => {
    resolve = accept;
  });
  return { promise, resolve };
}

describe('explicit business API access transport', () => {
  it('preserves default-off fetch arguments and the original Response identity', async () => {
    const response = new Response('plain');
    const promise = Promise.resolve(response);
    const fetcher = vi.fn().mockReturnValue(promise);
    vi.stubGlobal('fetch', fetcher);
    const init = { method: 'PUT', headers: { 'X-Business': 'unchanged' }, body: '{}' };
    const received = apiFetch('/api/v1/watchlist/a', init);
    expect(received).toBe(promise);
    expect(await received).toBe(response);
    expect(fetcher).toHaveBeenCalledExactlyOnceWith('/api/v1/watchlist/a', init);
  });
  it('adds only the current unsafe CSRF header while preserving business headers', async () => {
    lease();
    const fetcher = vi.fn().mockResolvedValue(new Response('{}'));
    vi.stubGlobal('fetch', fetcher);
    await apiFetch('/api/v1/orders', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Idempotency-Key': 'original' },
      body: '{}',
    });
    const options = fetcher.mock.calls[0][1] as RequestInit;
    expect(new Headers(options.headers).get('X-Laicai-CSRF')).toBe(csrf);
    expect(new Headers(options.headers).get('Idempotency-Key')).toBe('original');
    expect(options).toMatchObject({
      credentials: 'same-origin',
      cache: 'no-store',
      redirect: 'error',
      method: 'POST',
      body: '{}',
    });
    await apiFetch('/api/v1/quotes');
    expect(new Headers(fetcher.mock.calls[1][1].headers).has('X-Laicai-CSRF')).toBe(false);
  });
  it.each([
    'https://other.invalid/api/v1/quotes',
    '/not-api',
    '/api/v10/quotes',
    '/api/v1/x#fragment',
    'https://user:secret@other.invalid/api/v1/x',
  ])('rejects an out-of-bound target without sending credentials: %s', async (target) => {
    lease();
    const fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    await expect(apiFetch(target)).rejects.toMatchObject({ code: 'INVALID_API_TARGET' });
    expect(fetcher).not.toHaveBeenCalled();
  });
  it('denies a closed gate without a request', async () => {
    configureApiAccess(true);
    const fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    await expect(apiFetch('/api/v1/quotes')).rejects.toMatchObject({ code: 'ACCESS_CLOSED' });
    expect(fetcher).not.toHaveBeenCalled();
  });
  it('locks only once on a current 401 and never retries a request', async () => {
    const onEnd = vi.fn();
    lease(onEnd);
    const fetcher = vi.fn().mockResolvedValue(new Response('', { status: 401 }));
    vi.stubGlobal('fetch', fetcher);
    await expect(apiFetch('/api/v1/quotes')).rejects.toMatchObject({ code: 'SESSION_CHANGED' });
    await expect(apiFetch('/api/v1/quotes')).rejects.toMatchObject({ code: 'ACCESS_CLOSED' });
    expect(onEnd).toHaveBeenCalledExactlyOnceWith('unauthorized');
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it.each([200, 401])(
    'rejects old epoch status %i without ending a newer session',
    async (status) => {
      const firstEnd = vi.fn();
      const old = lease(firstEnd);
      const pending = deferred<Response>();
      const fetcher = vi
        .fn()
        .mockReturnValueOnce(pending.promise)
        .mockResolvedValue(new Response('{}'));
      vi.stubGlobal('fetch', fetcher);
      const request = apiFetch('/api/v1/quotes');
      retireApiAccess(old);
      const newerEnd = vi.fn();
      const newer = admitApiAccess('b'.repeat(64), performance.now() + 60_000, newerEnd);
      pending.resolve(new Response('{}', { status }));
      await expect(request).rejects.toMatchObject({ code: 'SESSION_CHANGED' });
      expect(checkApiAccess(newer)).toBe(true);
      expect(firstEnd).not.toHaveBeenCalled();
      expect(newerEnd).not.toHaveBeenCalled();
    },
  );
  it.each(['json', 'text', 'blob', 'arrayBuffer'] as const)(
    'rejects a delayed %s body after logout, including clones',
    async (method) => {
      const own = lease();
      let finish!: () => void;
      const stream = new ReadableStream({
        start(controller) {
          finish = () => {
            controller.enqueue(new TextEncoder().encode('{}'));
            controller.close();
          };
        },
      });
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(stream)));
      const response = await apiFetch('/api/v1/quotes');
      const clone = response.clone();
      const body = clone[method]();
      retireApiAccess(own);
      finish();
      await expect(body).rejects.toMatchObject({ code: 'SESSION_CHANGED' });
      await expect(response.text()).rejects.toMatchObject({ code: 'SESSION_CHANGED' });
    },
  );
  it('checks the original monotonic deadline before sending and after receiving', async () => {
    const clock = vi.spyOn(performance, 'now').mockReturnValue(100);
    const onEnd = vi.fn();
    configureApiAccess(true);
    admitApiAccess(csrf, 200, onEnd);
    const pending = deferred<Response>();
    const fetcher = vi.fn().mockReturnValue(pending.promise);
    vi.stubGlobal('fetch', fetcher);
    const request = apiFetch('/api/v1/quotes');
    clock.mockReturnValue(200);
    pending.resolve(new Response('{}'));
    await expect(request).rejects.toMatchObject({ code: 'SESSION_CHANGED' });
    await expect(apiFetch('/api/v1/quotes')).rejects.toMatchObject({ code: 'ACCESS_CLOSED' });
    expect(onEnd).toHaveBeenCalledExactlyOnceWith('expired');
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it('does not abort a submitted write when its lease is retired', async () => {
    const own = lease();
    const pending = deferred<Response>();
    const fetcher = vi.fn().mockReturnValue(pending.promise);
    vi.stubGlobal('fetch', fetcher);
    const request = apiFetch('/api/v1/orders', { method: 'POST', body: '{}' });
    retireApiAccess(own);
    expect(fetcher.mock.calls[0][1].signal).toBeUndefined();
    pending.resolve(new Response('{}'));
    await expect(request).rejects.toMatchObject({ code: 'SESSION_CHANGED' });
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
});
