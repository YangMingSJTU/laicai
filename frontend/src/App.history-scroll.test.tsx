import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { historyEntryKey, pushHistoryEntry } from './navigation-history';

vi.mock('./market/CatalogWatchlist', () => ({
  CatalogWatchlist: () => (
    <section>
      <a href="#test-sources">资料来源测试锚点</a>
      <a href="#test-company">公司测试锚点</a>
      <section id="test-company">公司测试区</section>
      <section id="test-sources">来源测试区</section>
    </section>
  ),
}));
vi.mock('./platform/SystemAlerts', () => ({ SystemAlerts: () => null }));

const scrollDescriptor = Object.getOwnPropertyDescriptor(window, 'scrollY')!;
const heightDescriptor = Object.getOwnPropertyDescriptor(document.documentElement, 'scrollHeight');

function position(top: number) {
  Object.defineProperty(window, 'scrollY', { configurable: true, value: top });
}

function height(value: number) {
  Object.defineProperty(document.documentElement, 'scrollHeight', {
    configurable: true,
    value,
  });
}

function mount() {
  return render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } })}
    >
      <App />
    </QueryClientProvider>,
  );
}

function pop(state: unknown, href: string) {
  window.history.replaceState(state, '', href);
  fireEvent(window, new PopStateEvent('popstate', { state }));
}

function hashChange(oldURL: string) {
  fireEvent(window, new HashChangeEvent('hashchange', { oldURL, newURL: window.location.href }));
}

beforeEach(() => {
  vi.useFakeTimers();
  sessionStorage.setItem('laicai.mode', '"real"');
  window.history.replaceState(null, '', '/?page=market');
  position(320);
  height(10_000);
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
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.restoreAllMocks();
  Object.defineProperty(window, 'scrollY', scrollDescriptor);
  if (heightDescriptor)
    Object.defineProperty(document.documentElement, 'scrollHeight', heightDescriptor);
  else Reflect.deleteProperty(document.documentElement, 'scrollHeight');
});

describe('native fragments and application history restoration', () => {
  it('observes the actual jsdom anchor event sequence without assuming inherited state or browser layout', async () => {
    mount();
    const events: Array<{ type: string; state?: unknown }> = [];
    const observePop = (event: PopStateEvent) =>
      events.push({ type: event.type, state: event.state });
    const observeHash = (event: HashChangeEvent) => events.push({ type: event.type });
    window.addEventListener('popstate', observePop);
    window.addEventListener('hashchange', observeHash);
    try {
      // This is jsdom's real hyperlink default action, not a dispatched popstate.
      fireEvent.click(screen.getByRole('link', { name: '资料来源测试锚点' }));
      await act(async () => vi.advanceTimersByTimeAsync(20));
      expect(window.location.hash).toBe('#test-sources');
      expect(events).toEqual([{ type: 'popstate', state: undefined }, { type: 'hashchange' }]);
      expect(window.scrollTo).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener('popstate', observePop);
      window.removeEventListener('hashchange', observeHash);
    }
  });

  it('does not replay inherited scroll in an explicitly modeled fragment state sequence', () => {
    mount();
    fireEvent.scroll(window);
    const oldURL = window.location.href;
    const previous = window.history.state;
    const key = historyEntryKey(previous);
    const length = window.history.length;
    // The inherited-state case is an explicit conditional model, not a claim
    // that jsdom or a real browser produced this state from the preceding test.
    pop({ ...previous, laicaiEntryScroll: 320, other: 'keep' }, '/?page=market#test-sources');
    position(3200); // Model UA fragment positioning; jsdom has no layout engine.
    hashChange(oldURL);
    act(() => vi.advanceTimersByTime(100));
    expect(window.scrollTo).not.toHaveBeenCalled();
    expect(window.scrollY).toBe(3200);
    expect(historyEntryKey(window.history.state)).not.toBe(key);
    expect(window.history.state).toMatchObject({ other: 'keep' });
    expect(window.history.state).not.toHaveProperty('laicaiEntryScroll');
    expect(window.history.length).toBe(length);
  });

  it('handles a hashchange-only inherited entry without replaying its stale position', () => {
    mount();
    const oldURL = window.location.href;
    const key = historyEntryKey(window.history.state);
    window.history.replaceState(
      { ...window.history.state, laicaiEntryScroll: 320 },
      '',
      '/?page=market#test-company',
    );
    hashChange(oldURL);
    act(() => vi.advanceTimersByTime(100));
    expect(historyEntryKey(window.history.state)).not.toBe(key);
    expect(window.history.state).not.toHaveProperty('laicaiEntryScroll');
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  it('does not treat a same-URL same-entry popstate as traversal to a different saved entry', () => {
    window.history.replaceState(null, '', '/?page=market#test-sources');
    mount();
    fireEvent.scroll(window);
    const state = window.history.state;
    const key = historyEntryKey(state);
    // Chromium diagnostic: repeated same-fragment activation emits null event
    // state while history.state retains this key. jsdom does not emit this
    // sequence itself, so reproduce the observed event explicitly here.
    fireEvent(window, new PopStateEvent('popstate', { state: null }));
    position(3200);
    act(() => vi.advanceTimersByTime(100));
    expect(window.scrollTo).not.toHaveBeenCalled();
    expect(window.scrollY).toBe(3200);
    expect(historyEntryKey(window.history.state)).toBe(key);
  });

  it('cancels an older retry timer even when a repeated native anchor has the same hash', async () => {
    mount();
    const schedule = vi.spyOn(globalThis, 'setTimeout');
    const cancel = vi.spyOn(globalThis, 'clearTimeout');
    pushHistoryEntry('/?page=market#test-sources', { laicaiEntryScroll: 6000 });
    fireEvent(window, new PopStateEvent('popstate', { state: window.history.state }));
    height(1000);
    act(() => vi.advanceTimersByTime(1)); // The old restore now waits for DOM height.
    const retryIndex = schedule.mock.calls.map(([, delay]) => delay).lastIndexOf(50);
    expect(retryIndex).toBeGreaterThanOrEqual(0);
    const retryTimer = schedule.mock.results[retryIndex].value;
    const key = historyEntryKey(window.history.state);
    const length = window.history.length;
    fireEvent.click(screen.getByRole('link', { name: '资料来源测试锚点' }));
    expect(cancel).toHaveBeenCalledWith(retryTimer);
    position(3200);
    height(10_000);
    await act(async () => vi.advanceTimersByTimeAsync(100));
    expect(window.scrollTo).not.toHaveBeenCalled();
    expect(window.scrollY).toBe(3200);
    expect(historyEntryKey(window.history.state)).toBe(key);
    expect(window.history.length).toBe(length);
  });

  it('restores a genuinely different entry on the same page despite a following hashchange', () => {
    mount();
    const oldURL = window.location.href;
    pushHistoryEntry('/?page=market#test-sources', { laicaiEntryScroll: 2300 });
    const key = historyEntryKey(window.history.state);
    fireEvent(window, new PopStateEvent('popstate', { state: window.history.state }));
    hashChange(oldURL);
    act(() => vi.advanceTimersByTime(1));
    expect(historyEntryKey(window.history.state)).toBe(key);
    expect(window.scrollTo).toHaveBeenLastCalledWith({ top: 2300, behavior: 'instant' });
  });

  it('restores distinct entries with exactly equal URLs through actual jsdom back and forward', async () => {
    mount();
    fireEvent.scroll(window);
    const first = historyEntryKey(window.history.state);
    pushHistoryEntry(window.location.href, { laicaiEntryScroll: 2300 });
    fireEvent(window, new PopStateEvent('popstate', { state: window.history.state }));
    act(() => vi.advanceTimersByTime(1));
    fireEvent.scroll(window);
    const second = historyEntryKey(window.history.state);
    expect(second).not.toBe(first);
    window.history.back();
    await act(async () => vi.advanceTimersByTimeAsync(20));
    expect(historyEntryKey(window.history.state)).toBe(first);
    expect(window.scrollTo).toHaveBeenLastCalledWith({ top: 320, behavior: 'instant' });
    window.history.forward();
    await act(async () => vi.advanceTimersByTimeAsync(20));
    expect(historyEntryKey(window.history.state)).toBe(second);
    expect(window.scrollTo).toHaveBeenLastCalledWith({ top: 2300, behavior: 'instant' });
  });
});
