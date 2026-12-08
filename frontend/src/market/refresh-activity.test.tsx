import { Activity } from 'react';
import { QueryClient, QueryClientProvider, focusManager } from '@tanstack/react-query';
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useFundProfileRefresh } from './use-fund-profile-refresh';
import { useStockProfileRefresh } from './use-stock-profile-refresh';
import { useStockDailyRefresh } from './use-stock-daily-refresh';
import { FUND_PROFILE_ID } from './fund-profile-api';
import { STOCK_PROFILE_ID } from './stock-profile-api';
import { STOCK_DAILY_ID } from './stock-daily-api';
import { fundProfileRefreshFixture } from './fund-profile-refresh.test-support';
import { stockProfileRefreshFixture } from './stock-profile-refresh.test-support';
import { stockDailyRefreshFixture } from './stock-daily-refresh.test-support';

const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  focusManager.setFocused(undefined);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe('native Activity refresh expiry without a document visibility change', () => {
  it.each([
    {
      name: 'fund profile',
      useRefresh: useFundProfileRefresh,
      fixture: fundProfileRefreshFixture,
      id: FUND_PROFILE_ID,
    },
    {
      name: 'stock profile',
      useRefresh: useStockProfileRefresh,
      fixture: stockProfileRefreshFixture,
      id: STOCK_PROFILE_ID,
    },
    {
      name: 'stock daily',
      useRefresh: useStockDailyRefresh,
      fixture: stockDailyRefreshFixture,
      id: STOCK_DAILY_ID,
    },
  ])(
    '$name never exposes expired evidence on its first revealed render',
    async ({ useRefresh, fixture, id }) => {
      vi.useFakeTimers({
        toFake: [
          'Date',
          'performance',
          'setTimeout',
          'clearTimeout',
          'setInterval',
          'clearInterval',
        ],
      });
      vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
      const value = fixture();
      vi.setSystemTime(new Date(value.checked_at));
      const fetcher = vi
        .fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>()
        .mockResolvedValueOnce(
          new Response(JSON.stringify(value), {
            headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
          }),
        )
        .mockImplementation(() => new Promise<Response>(() => {}));
      vi.stubGlobal('fetch', fetcher);
      const client = new QueryClient({
        defaultOptions: { queries: { retry: false, gcTime: Infinity } },
      });
      clients.push(client);
      const revealed: { response: boolean; expired: boolean }[] = [];
      function Probe({ capture }: { capture: boolean }) {
        const reading = useRefresh(id);
        if (capture)
          revealed.push({ response: reading.response !== undefined, expired: reading.expired });
        return (
          <output aria-label="刷新依据">
            {reading.response ? '当前核查依据' : '无当前核查依据'}
          </output>
        );
      }
      const tree = (mode: 'visible' | 'hidden', capture = false) => (
        <QueryClientProvider client={client}>
          <Activity mode={mode}>
            <Probe capture={capture} />
          </Activity>
        </QueryClientProvider>
      );
      const view = render(tree('visible'));
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1);
      });
      expect(screen.getByLabelText('刷新依据')).toHaveTextContent(/^当前核查依据$/);
      expect(fetcher).toHaveBeenCalledTimes(1);
      await act(async () => view.rerender(tree('hidden')));
      expect(document.visibilityState).toBe('visible');
      expect(
        client
          .getQueryCache()
          .getAll()
          .every((query) => query.getObserversCount() === 0),
      ).toBe(true);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(60_001);
        focusManager.setFocused(false);
        focusManager.setFocused(true);
        document.dispatchEvent(new Event('visibilitychange'));
        await vi.advanceTimersByTimeAsync(1);
      });
      expect(fetcher).toHaveBeenCalledTimes(1);
      await act(async () => view.rerender(tree('visible', true)));
      expect(revealed.length).toBeGreaterThan(0);
      // Observe the first render, not just the eventual correction from reconnected effects.
      expect(revealed[0]).toEqual({ response: false, expired: true });
    },
  );
});
