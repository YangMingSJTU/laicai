import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useIncidents } from './use-incidents';
import { deferred, firstPage, incident, json, lastPage, page } from './incident-api.test-support';
import { getIncidents, IncidentApiError } from './incident-api';

const originalFetch = globalThis.fetch;
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
});
function probe(handler: (url: URL, init: RequestInit) => Response | Promise<Response>) {
  const fetch = vi.fn((url: RequestInfo | URL, init: RequestInit = {}) =>
    handler(new URL(String(url), 'http://localhost'), init),
  );
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return {
    ...renderHook(() => useIncidents('fixture', 'unacknowledged'), { wrapper }),
    fetch,
    client,
  };
}
describe('fixed-watermark incident reads', () => {
  it('aborts a manual cursor on authority withdrawal and ignores its late successful body', async () => {
    const pending = deferred<Response>();
    let signal: AbortSignal | undefined;
    const { result } = probe((url, init) => {
      if (url.searchParams.has('cursor')) {
        signal = init.signal as AbortSignal;
        return pending.promise;
      }
      return json(firstPage());
    });
    await waitFor(() => expect(result.current.items).toHaveLength(20));
    let append!: Promise<void>;
    act(() => {
      append = result.current.append();
    });
    await waitFor(() => expect(signal).toBeDefined());
    act(() => result.current.withdraw(new IncidentApiError('INCIDENTS_UNAVAILABLE', 403)));
    expect(signal?.aborted).toBe(true);
    await act(async () => {
      pending.resolve(json(lastPage()));
      await append;
    });
    expect(result.current.items).toHaveLength(0);
    expect(result.current.snapshot).toBeUndefined();
  });
  it('cancels another cached-filter GET without reverting or accepting its late private result', async () => {
    const pending = deferred<Response>();
    let signal: AbortSignal | undefined;
    const { result, client } = probe((url, init) => {
      if (url.searchParams.get('status') === 'all') {
        signal = init.signal as AbortSignal;
        return pending.promise;
      }
      return json(page());
    });
    await waitFor(() => expect(result.current.items).toHaveLength(1));
    const key = ['service', 'incident-history', 'fixture', 'all'];
    let late!: Promise<unknown>;
    act(() => {
      late = client
        .fetchQuery({
          queryKey: key,
          queryFn: ({ signal: requestSignal }) => getIncidents('fixture', 'all', requestSignal),
          retry: false,
        })
        .catch((error: unknown) => error);
    });
    await waitFor(() => expect(signal).toBeDefined());
    act(() => result.current.withdraw(new IncidentApiError('INCIDENTS_UNAVAILABLE', 403)));
    expect(signal?.aborted).toBe(true);
    await act(async () => {
      pending.resolve(json(page()));
      await late;
    });
    expect(client.getQueryData(key)).toBeUndefined();
    expect(client.getQueryState(key)?.status).toBe('error');
    expect(result.current.items).toHaveLength(0);
  });
  it('blocks reusing an expired cursor until an explicit first-page refresh', async () => {
    let refreshed = false;
    const { result, fetch } = probe((url) =>
      url.searchParams.has('cursor')
        ? json({ detail: { code: 'INCIDENTS_CURSOR_INVALID' } }, 400)
        : json(refreshed ? page([]) : firstPage()),
    );
    await waitFor(() => expect(result.current.items).toHaveLength(20));
    await act(async () => result.current.append());
    expect(result.current.changed).toBe(true);
    await act(async () => result.current.append());
    expect(fetch.mock.calls.filter(([url]) => String(url).includes('cursor='))).toHaveLength(1);
    refreshed = true;
    await act(async () => result.current.refresh());
    expect(result.current.changed).toBe(false);
    expect(result.current.items).toHaveLength(0);
  });
  it('aborts a cursor read before explicit refresh and never merges its late response', async () => {
    const pending = deferred<Response>();
    let refreshed = false,
      signal: AbortSignal | undefined;
    const { result } = probe((url, init) => {
      if (url.searchParams.has('cursor')) {
        signal = init.signal as AbortSignal;
        return pending.promise;
      }
      return json(refreshed ? page([]) : firstPage());
    });
    await waitFor(() => expect(result.current.items).toHaveLength(20));
    let append!: Promise<void>;
    act(() => {
      append = result.current.append();
    });
    await waitFor(() => expect(signal).toBeDefined());
    refreshed = true;
    await act(async () => result.current.refresh());
    expect(signal?.aborted).toBe(true);
    await act(async () => {
      pending.resolve(json(lastPage()));
      await append;
    });
    expect(result.current.items).toHaveLength(0);
    expect(result.current.next).toBeNull();
  });
  it('aborts a pending first GET on unmount', async () => {
    const pending = deferred<Response>();
    let signal: AbortSignal | undefined;
    const { unmount } = probe((_url, init) => {
      signal = init.signal as AbortSignal;
      return pending.promise;
    });
    await waitFor(() => expect(signal).toBeDefined());
    unmount();
    expect(signal?.aborted).toBe(true);
    await act(async () => pending.resolve(json(page())));
  });
  it('keeps current-task and scan query keys untouched by a history refresh', async () => {
    const { result, fetch } = probe(() => json(page()));
    await waitFor(() => expect(result.current.items).toHaveLength(1));
    await act(async () => result.current.refresh());
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(
      fetch.mock.calls.every(([url]) => String(url).startsWith('/api/v1/system/incidents?')),
    ).toBe(true);
  });
  it('does not latch ordinary network errors as withdrawal and permits cursor retry', async () => {
    let failed = true;
    const { result } = probe((url) =>
      !url.searchParams.has('cursor')
        ? json(firstPage())
        : failed
          ? Promise.reject(new TypeError('private'))
          : json(lastPage()),
    );
    await waitFor(() => expect(result.current.items).toHaveLength(20));
    await act(async () => result.current.append());
    expect(result.current.items).toHaveLength(20);
    expect(result.current.changed).toBe(false);
    expect(result.current.hidden).toBe(false);
    failed = false;
    await act(async () => result.current.append());
    expect(result.current.items).toHaveLength(21);
  });
  it('withdraws rows on a write refusal and restores them only after verified GET success', async () => {
    const { result } = probe(() => json(page([incident()])));
    await waitFor(() => expect(result.current.items).toHaveLength(1));
    act(() => result.current.withdraw(new IncidentApiError('INCIDENTS_UNAVAILABLE', 403)));
    expect(result.current.items).toHaveLength(0);
    expect(result.current.hidden).toBe(true);
    await act(async () => result.current.refresh());
    expect(result.current.items).toHaveLength(1);
  });
});
