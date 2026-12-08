import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { historyEntryKey, pushHistoryEntry } from './navigation-history';
import {
  activateMarketInstrument,
  clearMarketInstrumentLocation,
  MARKET_INSTRUMENT_CHANGE_EVENT,
} from './market/market-context-selection';
import {
  MARKET_READING_POSITION_KEY,
  readMarketReadingPosition,
  saveMarketReadingPosition,
} from './market/market-reading-position';

vi.mock('./market/CatalogWatchlist', async () => {
  const { useSyncExternalStore } = await import('react');
  const subscribe = (notify: () => void) => {
    window.addEventListener('popstate', notify);
    window.addEventListener('laicai:market-experiment-selection', notify);
    return () => {
      window.removeEventListener('popstate', notify);
      window.removeEventListener('laicai:market-experiment-selection', notify);
    };
  };
  return {
    CatalogWatchlist: () => {
      const search = useSyncExternalStore(subscribe, () => window.location.search);
      const id = new URLSearchParams(search).get('market_experiment_instrument');
      return (
        <div className="real-market">
          <a href="#stock-sources">原生资料锚点</a>
          {id && id !== 'TEST:EMPTY' && (
            <article
              className={id.startsWith('TEST:') ? 'published-market' : 'stock-market'}
              data-market-reading-instrument={id}
              data-market-reading-scope={id.startsWith('TEST:') ? 'fixture' : 'real'}
            >
              <section id={id.startsWith('TEST:') ? 'real-profile' : 'stock-company'}>资料</section>
              <section id={id.startsWith('TEST:') ? 'real-sources' : 'stock-sources'}>来源</section>
            </article>
          )}
        </div>
      );
    },
  };
});
vi.mock('./platform/SystemAlerts', () => ({ SystemAlerts: () => null }));
vi.mock('./strategies/StrategyWorkspace', () => ({ StrategyWorkspace: () => null }));

const stock = { scope: 'real', instrumentId: 'XSHG:600519' } as const;
const fund = { scope: 'fixture', instrumentId: 'TEST:READING' } as const;
const scrollDescriptor = Object.getOwnPropertyDescriptor(window, 'scrollY')!;
const heightDescriptor = Object.getOwnPropertyDescriptor(document.documentElement, 'scrollHeight');
let companyTop = 1400;
let client: QueryClient;
function position(top: number, emit = false) {
  Object.defineProperty(window, 'scrollY', { configurable: true, value: top });
  if (emit) fireEvent.scroll(window);
}
function url(id: string, hash = '') {
  const scope = id.startsWith('TEST:') ? 'fixture' : 'real';
  return `/?page=market&market_experiment_scope=${scope}&market_experiment_instrument=${encodeURIComponent(id)}&market_observation_scope=${scope}&market_observation_instrument=${encodeURIComponent(id)}&market_observation_kind=fixed${hash}`;
}
function mount() {
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  return render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  );
}
function select(id: string) {
  act(() => activateMarketInstrument(id.startsWith('TEST:') ? 'fixture' : 'real', id));
}
function tick(ms = 1) {
  act(() => vi.advanceTimersByTime(ms));
}
beforeEach(() => {
  vi.useFakeTimers();
  sessionStorage.clear();
  sessionStorage.setItem('laicai.mode', '"real"');
  window.history.replaceState(null, '', url(stock.instrumentId));
  companyTop = 1400;
  position(1700);
  Object.defineProperty(document.documentElement, 'scrollHeight', {
    configurable: true,
    value: 12_000,
  });
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
    this: HTMLElement,
  ) {
    let absolute = 0;
    let height = 0;
    if (this.classList.contains('site-header')) {
      absolute = window.scrollY;
      height = 80;
    } else if (this.matches('.stock-market,.published-market')) {
      absolute = 800;
      height = 6000;
    } else if (this.id === 'stock-company') {
      absolute = companyTop;
      height = 1500;
    } else if (this.id === 'stock-sources') {
      absolute = 4500;
      height = 1000;
    } else if (this.id === 'real-profile') {
      absolute = 1800;
      height = 1600;
    } else if (this.id === 'real-sources') {
      absolute = 4300;
      height = 1200;
    }
    return new DOMRect(0, absolute - window.scrollY, 1000, height);
  });
  vi.spyOn(window, 'requestAnimationFrame').mockImplementation((callback) => {
    callback(0);
    return 1;
  });
  vi.spyOn(window, 'scrollTo').mockImplementation((options: ScrollToOptions | number) => {
    if (typeof options === 'object') position(options.top ?? 0);
  });
});
afterEach(() => {
  cleanup();
  client?.clear();
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.restoreAllMocks();
  Object.defineProperty(window, 'scrollY', scrollDescriptor);
  if (heightDescriptor)
    Object.defineProperty(document.documentElement, 'scrollHeight', heightDescriptor);
  else Reflect.deleteProperty(document.documentElement, 'scrollHeight');
});

describe('App owns per-instrument reading restoration', () => {
  it('saves the old locator synchronously, pushes one entry and restores each instrument relative to its current section', () => {
    mount();
    const length = window.history.length;
    select(fund.instrumentId);
    expect(readMarketReadingPosition(stock)).toEqual({ sectionId: 'stock-company', offset: 380 });
    expect(window.history.length).toBe(length + 1);
    tick();
    expect(window.scrollY).toBe(720);
    position(4400, true);
    companyTop += 100; // Changed asynchronous layout, not an old absolute scroll number.
    select(stock.instrumentId);
    tick();
    expect(window.scrollY).toBe(1800);
    select(fund.instrumentId);
    tick();
    expect(window.scrollY).toBe(4400);
    expect(readMarketReadingPosition(fund)).toEqual({ sectionId: 'real-sources', offset: 180 });
  });

  it('never replaces the last article locator with directory-only scrolling', () => {
    mount();
    position(1700, true);
    position(0, true);
    select(fund.instrumentId);
    tick();
    select(stock.instrumentId);
    tick();
    expect(window.scrollY).toBe(1700);
  });

  it('keeps storage denial nonblocking and retains in-memory instrument locators', () => {
    mount();
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('denied');
    });
    select(fund.instrumentId);
    tick();
    select(stock.instrumentId);
    tick();
    expect(window.scrollY).toBe(1700);
    expect(window.history.length).toBeGreaterThan(1);
  });

  it('uses only the final paired selection URL, and clears a stale fragment in the new entry but not the old one', async () => {
    window.history.replaceState(null, '', url(stock.instrumentId, '#stock-sources'));
    mount();
    const originalKey = historyEntryKey(window.history.state);
    select(fund.instrumentId);
    expect(window.location.hash).toBe('');
    const selectedKey = historyEntryKey(window.history.state);
    expect(selectedKey).not.toBe(originalKey);
    tick();
    fireEvent.scroll(window); // Model the real scroll event emitted after App.scrollTo.
    window.history.back();
    await act(async () => vi.advanceTimersByTimeAsync(20));
    expect(window.location.hash).toBe('#stock-sources');
    expect(historyEntryKey(window.history.state)).toBe(originalKey);
    expect(window.scrollY).toBe(1700);
    window.history.forward();
    await act(async () => vi.advanceTimersByTimeAsync(20));
    expect(window.location.hash).toBe('');
    expect(historyEntryKey(window.history.state)).toBe(selectedKey);
    expect(window.scrollY).toBe(720);
  });

  it('does not restore or clear a native fragment when the current instrument is selected again', () => {
    window.history.replaceState(null, '', url(stock.instrumentId, '#stock-sources'));
    mount();
    const length = window.history.length;
    const key = historyEntryKey(window.history.state);
    select(stock.instrumentId);
    tick(5100);
    expect(window.location.hash).toBe('#stock-sources');
    expect(window.history.length).toBe(length);
    expect(historyEntryKey(window.history.state)).toBe(key);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  it('also leaves a same-instrument uncollected view with no article root at its current position', () => {
    window.history.replaceState(null, '', url('TEST:EMPTY', '#real-sources'));
    mount();
    select('TEST:EMPTY');
    tick(5100);
    expect(window.scrollTo).not.toHaveBeenCalled();
    expect(window.location.hash).toBe('#real-sources');
  });

  it('waits for existing instrument queries to settle before computing the final layout, without initiating queries', async () => {
    mount();
    let finish!: (value: string) => void;
    const pending = client.fetchQuery({
      queryKey: ['profiles', fund.instrumentId],
      queryFn: () => new Promise<string>((resolve) => (finish = resolve)),
    });
    saveMarketReadingPosition(fund, { sectionId: 'real-profile', offset: 200 });
    select(fund.instrumentId);
    tick(200);
    expect(window.scrollTo).not.toHaveBeenCalled();
    expect(client.getQueryCache().getAll()).toHaveLength(1);
    await act(async () => {
      finish('done');
      await pending;
    });
    tick(50);
    expect(window.scrollY).toBe(1920);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });

  it.each(['wheel', 'pointerdown', 'keydown'])(
    'lets %s cancel a pending restore permanently',
    (event) => {
      mount();
      void client
        .fetchQuery({
          queryKey: ['profiles', fund.instrumentId],
          queryFn: () => new Promise(() => {}),
        })
        .catch(() => {}); // An owned unresolved query is cancelled during cleanup.
      select(fund.instrumentId);
      tick(100);
      fireEvent(window, new Event(event));
      tick(5100);
      expect(window.scrollTo).not.toHaveBeenCalled();
    },
  );

  it('does not overwrite a pending instrument locator when another directory selection follows pointer cancellation', () => {
    mount();
    saveMarketReadingPosition(fund, { sectionId: 'real-sources', offset: 220 });
    void client
      .fetchQuery({
        queryKey: ['profiles', fund.instrumentId],
        queryFn: () => new Promise(() => {}),
      })
      .catch(() => {});
    select(fund.instrumentId);
    tick(100);
    fireEvent.pointerDown(window);
    select('TEST:NEXT');
    expect(readMarketReadingPosition(fund)).toEqual({ sectionId: 'real-sources', offset: 220 });
    tick();
    expect(window.scrollY).toBe(720);
  });

  it('uses the article start rather than a stale deep section after the bounded pending deadline', () => {
    mount();
    saveMarketReadingPosition(fund, { sectionId: 'real-sources', offset: 220 });
    void client
      .fetchQuery({
        queryKey: ['profiles', fund.instrumentId],
        queryFn: () => new Promise(() => {}),
      })
      .catch(() => {});
    select(fund.instrumentId);
    tick(5100);
    expect(window.scrollY).toBe(720);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });

  it('allows a subsequent deliberate scroll to replace a cancelled temporary position', () => {
    mount();
    saveMarketReadingPosition(fund, { sectionId: 'real-sources', offset: 220 });
    select(fund.instrumentId);
    fireEvent.pointerDown(window); // Cancel before its scheduled first restoration.
    position(4500, true); // A later scroll is now an actual read of this instrument.
    select(stock.instrumentId);
    tick();
    expect(readMarketReadingPosition(fund)).toEqual({ sectionId: 'real-sources', offset: 280 });
  });

  it('never replays a market reading restore after navigating to another page', () => {
    mount();
    void client
      .fetchQuery({
        queryKey: ['profiles', fund.instrumentId],
        queryFn: () => new Promise(() => {}),
      })
      .catch(() => {});
    select(fund.instrumentId);
    tick(100);
    fireEvent.click(screen.getByRole('button', { name: /^策略$/ }));
    const calls = vi.mocked(window.scrollTo).mock.calls.length;
    tick(5100);
    expect(window.scrollTo).toHaveBeenCalledTimes(calls);
    expect(window.location.search).toContain('page=strategies');
  });

  it('gives a different history entry precedence over a pending per-instrument restore', () => {
    mount();
    void client
      .fetchQuery({
        queryKey: ['profiles', fund.instrumentId],
        queryFn: () => new Promise(() => {}),
      })
      .catch(() => {});
    select(fund.instrumentId);
    tick(100);
    pushHistoryEntry(url(stock.instrumentId, '#stock-sources'), { laicaiEntryScroll: 2500 });
    fireEvent(window, new PopStateEvent('popstate', { state: window.history.state }));
    tick(5100);
    expect(window.scrollY).toBe(2500);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });

  it('lets native fragment activation cancel a pending restore without taking over the anchor', async () => {
    mount();
    void client
      .fetchQuery({
        queryKey: ['profiles', fund.instrumentId],
        queryFn: () => new Promise(() => {}),
      })
      .catch(() => {});
    select(fund.instrumentId);
    tick(100);
    fireEvent.click(screen.getByRole('link', { name: '原生资料锚点' }));
    await act(async () => vi.advanceTimersByTimeAsync(5100));
    expect(window.location.hash).toBe('#stock-sources');
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  it('clears only the target fragment on returning to the directory and performs one entry restore', () => {
    window.history.replaceState(null, '', url(stock.instrumentId, '#stock-sources'));
    mount();
    // This is a deliberate article read before returning to the directory, not
    // the temporary viewport of an unfinished cold-fragment restoration.
    fireEvent.pointerDown(window);
    position(1700, true);
    const length = window.history.length;
    act(() => clearMarketInstrumentLocation());
    tick();
    expect(window.history.length).toBe(length + 1);
    expect(window.location.hash).toBe('');
    expect(window.scrollY).toBe(0);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
    expect(JSON.parse(sessionStorage.getItem(MARKET_READING_POSITION_KEY)!)).toEqual({
      version: 1,
      items: { 'real:XSHG:600519': { sectionId: 'stock-company', offset: 380 } },
    });
  });

  it('ignores malformed selection intents instead of arming a restore or blocking ordinary history', () => {
    mount();
    fireEvent(
      window,
      new CustomEvent(MARKET_INSTRUMENT_CHANGE_EVENT, {
        detail: {
          phase: 'before',
          token: 'bad',
          target: { scope: 'real', instrumentId: 'TEST:X' },
        },
      }),
    );
    pushHistoryEntry('/?page=market', { laicaiEntryScroll: 2600 });
    fireEvent(window, new PopStateEvent('popstate', { state: window.history.state }));
    tick();
    expect(window.scrollY).toBe(2600);
  });
});
