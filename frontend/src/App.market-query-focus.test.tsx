import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { dispatchMarketQueryReadingFocus } from './market/market-query-reading-focus';

vi.mock('./market/CatalogWatchlist', () => ({
  CatalogWatchlist: () => (
    <div className="real-market">
      <article
        className="stock-market"
        data-market-reading-scope="real"
        data-market-reading-instrument="XSHG:600519"
      >
        <details className="stock-query-history" open>
          <summary>查询入口</summary>
          <button className="stock-query-more">追加测试记录</button>
        </details>
        <button>其他阅读控件</button>
      </article>
      <article
        className="published-market"
        data-market-reading-scope="fixture"
        data-market-reading-instrument="TEST:APP_EXPERIMENT"
      >
        <section className="me-section" id="market-experiment">
          <div className="me-directory">
            <button data-market-experiment-append="directory">追加实验目录</button>
          </div>
          <div className="me-history">
            <button data-market-experiment-append="reports">追加固定报告</button>
          </div>
          <details className="me-point-details" open>
            <summary>报告时点</summary>
            <button data-market-experiment-append="points">追加报告时点</button>
          </details>
        </section>
      </article>
    </div>
  ),
}));
vi.mock('./platform/SystemAlerts', () => ({ SystemAlerts: () => null }));
vi.mock('./platform/ApiRuntimeStatus', () => ({ ApiRuntimeStatus: () => null }));
vi.mock('./strategies/StrategyWorkspace', () => ({ StrategyWorkspace: () => null }));

let client: QueryClient;
let y: number;
let controlTop: number;
let clock: number;
let control: HTMLElement;
const originalIntersectionObserver = globalThis.IntersectionObserver;
const originalResizeObserver = globalThis.ResizeObserver;
const descriptor = (object: object, key: string) => Object.getOwnPropertyDescriptor(object, key);
const originals = {
  scroll: descriptor(window, 'scrollY'),
  height: descriptor(document.documentElement, 'clientHeight'),
  scrollHeight: descriptor(document.documentElement, 'scrollHeight'),
  scrolling: descriptor(document, 'scrollingElement'),
};
const restore = (object: object, key: string, value: PropertyDescriptor | undefined) => {
  if (value) Object.defineProperty(object, key, value);
  else Reflect.deleteProperty(object, key);
};
const send = (phase: 'start' | 'settled' | 'cancel', token: object) =>
  act(() => dispatchMarketQueryReadingFocus({ phase, token, control }));
function mount() {
  const view = render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  );
  control = screen.getByRole('button', { name: '追加测试记录' });
  control.focus();
  return view;
}
function pending() {
  const token = {};
  send('start', token);
  controlTop = 2000;
  return token;
}

beforeEach(() => {
  vi.useFakeTimers();
  // Reinstall the shared jsdom browser fixtures after per-test global cleanup.
  vi.stubGlobal('IntersectionObserver', originalIntersectionObserver);
  vi.stubGlobal('ResizeObserver', originalResizeObserver);
  y = 800;
  controlTop = 1500;
  clock = 0;
  sessionStorage.clear();
  sessionStorage.setItem('laicai.mode', '"real"');
  window.history.replaceState(null, '', '/?page=market');
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  Object.defineProperty(window, 'scrollY', { configurable: true, get: () => y });
  Object.defineProperty(document.documentElement, 'clientHeight', {
    configurable: true,
    value: 900,
  });
  Object.defineProperty(document.documentElement, 'scrollHeight', {
    configurable: true,
    value: 8000,
  });
  Object.defineProperty(document, 'scrollingElement', {
    configurable: true,
    get: () => document.documentElement,
  });
  vi.spyOn(performance, 'now').mockImplementation(() => clock);
  vi.spyOn(window, 'scrollTo').mockImplementation((value: ScrollToOptions | number) => {
    if (typeof value === 'object') y = value.top ?? y;
  });
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
    this: HTMLElement,
  ) {
    if (this.classList.contains('site-header')) return new DOMRect(0, 0, 1000, 72);
    if (this.classList.contains('stock-query-more'))
      return new DOMRect(20, controlTop - y, 180, 44);
    if (this.dataset.marketExperimentAppend) return new DOMRect(20, controlTop - y, 180, 44);
    if (this.matches('.published-market')) return new DOMRect(0, 600 - y, 1000, 5000);
    if (this.matches('#market-experiment, .me-directory, .me-history, .me-point-details'))
      return new DOMRect(0, 1200 - y, 1000, 3000);
    if (this.classList.contains('stock-market')) return new DOMRect(0, 600 - y, 1000, 5000);
    if (this.matches('details.stock-query-history')) return new DOMRect(0, 1200 - y, 1000, 3000);
    return new DOMRect();
  });
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.reject(new Error('Unexpected focus source IO'))),
  );
});

describe.each(['追加实验目录', '追加固定报告', '追加报告时点'])(
  'App owns the same bounded experiment control: %s',
  (name) => {
    function experiment() {
      mount();
      control = screen.getByRole('button', { name });
      control.focus();
    }
    it('consumes one minimal adjustment without changing URL, history or focus', () => {
      experiment();
      const href = location.href;
      const entry = history.state.laicaiEntryId;
      const length = history.length;
      const token = pending();
      send('settled', token);
      expect(y).toBe(1156);
      expect(control).toHaveFocus();
      expect(window.scrollTo).toHaveBeenCalledExactlyOnceWith({ top: 1156, behavior: 'instant' });
      send('settled', token);
      expect(window.scrollTo).toHaveBeenCalledTimes(1);
      expect(location.href).toBe(href);
      expect(history.state.laicaiEntryId).toBe(entry);
      expect(history.length).toBe(length);
    });
    it.each(['wheel', 'pointerdown', 'keydown'])(
      'never regains authority after a user %s cancellation event',
      (input) => {
        experiment();
        const token = pending();
        fireEvent(window, new Event(input));
        y = 100;
        send('settled', token);
        expect(y).toBe(100);
        expect(window.scrollTo).not.toHaveBeenCalled();
      },
    );
    it.each([4999, 5000])('keeps the original five-second deadline at %sms', (elapsed) => {
      experiment();
      const token = pending();
      clock = elapsed;
      send('settled', token);
      expect(y).toBe(elapsed < 5000 ? 1156 : 800);
      expect(window.scrollTo).toHaveBeenCalledTimes(elapsed < 5000 ? 1 : 0);
    });
    it('cannot reacquire authority after focus leaves and returns', () => {
      experiment();
      const token = pending();
      screen.getByRole('button', { name: '其他阅读控件' }).focus();
      control.focus();
      send('settled', token);
      expect(window.scrollTo).not.toHaveBeenCalled();
    });
    it('cannot regain append authority after the browser document was hidden', () => {
      experiment();
      const token = pending();
      const state = vi.spyOn(document, 'visibilityState', 'get');
      state.mockReturnValue('hidden');
      fireEvent(document, new Event('visibilitychange'));
      state.mockReturnValue('visible');
      fireEvent(document, new Event('visibilitychange'));
      send('settled', token);
      expect(window.scrollTo).not.toHaveBeenCalled();
    });
  },
);
afterEach(() => {
  cleanup();
  client.clear();
  expect(fetch).not.toHaveBeenCalled();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.clearAllTimers();
  vi.useRealTimers();
  restore(window, 'scrollY', originals.scroll);
  restore(document.documentElement, 'clientHeight', originals.height);
  restore(document.documentElement, 'scrollHeight', originals.scrollHeight);
  restore(document, 'scrollingElement', originals.scrolling);
});

describe('App owns bounded, cancellable query append visibility', () => {
  it('cancels an existing stock token when the document becomes hidden, even after reveal', () => {
    mount();
    const token = pending();
    const state = vi.spyOn(document, 'visibilityState', 'get');
    state.mockReturnValue('hidden');
    fireEvent(document, new Event('visibilitychange'));
    state.mockReturnValue('visible');
    fireEvent(document, new Event('visibilitychange'));
    send('settled', token);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });
  it('does not start a stock token while its browser document is hidden', () => {
    mount();
    const state = vi.spyOn(document, 'visibilityState', 'get');
    state.mockReturnValue('hidden');
    const token = pending();
    state.mockReturnValue('visible');
    send('settled', token);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });
  it('does not grant stock append authority to a focusable nonbutton with the same class', () => {
    mount();
    const fake = document.createElement('div');
    fake.className = 'stock-query-more';
    fake.tabIndex = 0;
    control.replaceWith(fake);
    control = fake;
    control.focus();
    const token = pending();
    send('settled', token);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });
  it('moves only enough to expose the same focused control and consumes the intent once', () => {
    mount();
    const token = pending(),
      href = window.location.href,
      entry = window.history.state.laicaiEntryId,
      length = window.history.length;
    send('settled', token);
    expect(y).toBe(1156);
    expect(control).toHaveFocus();
    expect(window.scrollTo).toHaveBeenCalledExactlyOnceWith({ top: 1156, behavior: 'instant' });
    send('settled', token);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
    expect(window.location.href).toBe(href);
    expect(window.history.state.laicaiEntryId).toBe(entry);
    expect(window.history.length).toBe(length);
  });

  it('does not scroll a control that already fits', () => {
    mount();
    const token = {};
    send('start', token);
    send('settled', token);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  it('ignores completion without the original start', () => {
    mount();
    controlTop = 2000;
    send('settled', {});
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  it.each(['wheel', 'pointerdown', 'keydown', 'popstate', 'hashchange'])(
    'never pulls a reader back after %s',
    (name) => {
      mount();
      const token = pending();
      fireEvent(window, new Event(name));
      y = 100;
      send('settled', token);
      expect(y).toBe(100);
      expect(window.scrollTo).not.toHaveBeenCalled();
    },
  );

  it('does not regain authority when focus left and later returned', () => {
    mount();
    const token = pending();
    screen.getByRole('button', { name: '其他阅读控件' }).focus();
    control.focus();
    send('settled', token);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  it('only cancels the matching request and never reuses an older completion', () => {
    mount();
    const old = pending(),
      latest = pending();
    send('cancel', old);
    send('settled', old);
    expect(window.scrollTo).not.toHaveBeenCalled();
    send('settled', latest);
    expect(y).toBe(1156);
  });

  it('consumes an explicit cancellation without a scroll', () => {
    mount();
    const token = pending();
    send('cancel', token);
    send('settled', token);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  it.each(['url', 'entry'] as const)(
    'rejects a changed %s even without an input event',
    (change) => {
      mount();
      const token = pending();
      if (change === 'url')
        window.history.replaceState(window.history.state, '', '/?page=market#other');
      else
        window.history.replaceState(
          { laicaiEntryId: crypto.randomUUID() },
          '',
          window.location.href,
        );
      send('settled', token);
      expect(window.scrollTo).not.toHaveBeenCalled();
    },
  );

  it.each([5000, 5001])('rejects completion at or beyond its original deadline %s', (elapsed) => {
    mount();
    const token = pending();
    clock = elapsed;
    send('settled', token);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  it('permits a completion just before the unchanged deadline', () => {
    mount();
    const token = pending();
    clock = 4999;
    send('settled', token);
    expect(y).toBe(1156);
  });

  it.each(['page', 'mode'] as const)('drops the append intent on a %s change', (change) => {
    mount();
    const token = pending();
    if (change === 'page') fireEvent.click(screen.getByRole('button', { name: /^策略$/ }));
    else {
      fireEvent.click(screen.getByRole('button', { name: '预览设置' }));
      fireEvent.change(screen.getByRole('combobox', { name: '数据模式' }), {
        target: { value: 'demo' },
      });
    }
    const calls = vi.mocked(window.scrollTo).mock.calls.length;
    send('settled', token);
    expect(window.scrollTo).toHaveBeenCalledTimes(calls);
  });

  it('does not move detached query controls', () => {
    const view = mount();
    const token = pending();
    view.unmount();
    send('settled', token);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });
});

describe.each(['fixed', 'history', 'preview', 'directory'] as const)(
  'App owns the closed strategy %s append control',
  (kind) => {
    it('uses the existing same-entry token and consumes one minimal adjustment', () => {
      mount();
      const root = document.querySelector<HTMLElement>('.published-market')!;
      const section = document.createElement('section');
      section.id = 'real-observations';
      section.className = 'msc-history';
      section.dataset.marketStrategyHistory = kind === 'fixed' ? 'fixed' : 'registered';
      const selector = document.createElement('div');
      selector.className = 'msc-selector';
      const directory = document.createElement('div');
      directory.className = 'msc-directory';
      selector.append(directory);
      root.append(selector, section);
      for (const element of [section, selector, directory])
        element.getBoundingClientRect = () => new DOMRect(0, 1000 - y, 1000, 2000);
      const button = document.createElement('button');
      button.dataset.marketStrategyAppend = kind;
      button.textContent = '追加策略历史';
      button.getBoundingClientRect = () => new DOMRect(20, controlTop - y, 180, 44);
      (kind === 'directory' ? directory : section).append(button);
      control = button;
      control.focus();
      const href = location.href,
        entry = history.state.laicaiEntryId,
        token = pending();
      send('settled', token);
      expect(y).toBe(1156);
      expect(control).toHaveFocus();
      expect(window.scrollTo).toHaveBeenCalledExactlyOnceWith({ top: 1156, behavior: 'instant' });
      send('settled', token);
      expect(window.scrollTo).toHaveBeenCalledTimes(1);
      expect(location.href).toBe(href);
      expect(history.state.laicaiEntryId).toBe(entry);
    });
  },
);

describe('App owns the same fund distribution append deadline', () => {
  function fund() {
    mount();
    const root = document.querySelector<HTMLElement>('.published-market')!;
    root.dataset.marketReadingScope = 'real';
    root.dataset.marketReadingInstrument = 'XSHG:510300';
    const section = document.createElement('section');
    section.id = 'real-distributions';
    section.className = 'fund-distributions';
    section.dataset.marketDistributionHistory = 'fund';
    section.getBoundingClientRect = () => new DOMRect(0, 1000 - y, 1000, 2000);
    const button = document.createElement('button');
    button.dataset.marketDistributionAppend = 'fund';
    button.getBoundingClientRect = () => new DOMRect(20, controlTop - y, 180, 44);
    section.append(button);
    root.append(section);
    control = button;
    control.focus();
  }
  it('exposes the same terminal control once without focus or history changes', () => {
    fund();
    const href = location.href,
      entry = history.state.laicaiEntryId,
      token = pending();
    control.setAttribute('aria-disabled', 'true');
    control.tabIndex = -1;
    send('settled', token);
    expect(window.scrollTo).toHaveBeenCalledExactlyOnceWith({ top: 1156, behavior: 'instant' });
    expect(control).toHaveFocus();
    expect(location.href).toBe(href);
    expect(history.state.laicaiEntryId).toBe(entry);
    send('settled', token);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
  });
  it.each([4999, 5000])('preserves the original deadline at %sms', (elapsed) => {
    fund();
    const token = pending();
    clock = elapsed;
    send('settled', token);
    expect(y).toBe(elapsed < 5000 ? 1156 : 800);
    expect(window.scrollTo).toHaveBeenCalledTimes(elapsed < 5000 ? 1 : 0);
  });
  it('never pulls back a user who scrolled away', () => {
    fund();
    const token = pending();
    fireEvent.wheel(window, { deltaY: -480 });
    y = 100;
    send('settled', token);
    expect(y).toBe(100);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });
  it('cannot revive authority after a hidden document returns', () => {
    fund();
    const token = pending(),
      state = vi.spyOn(document, 'visibilityState', 'get');
    state.mockReturnValue('hidden');
    fireEvent(document, new Event('visibilitychange'));
    state.mockReturnValue('visible');
    fireEvent(document, new Event('visibilitychange'));
    send('settled', token);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });
  it('does not regain authority after focus leaves and returns', () => {
    fund();
    const token = pending();
    screen.getByRole('button', { name: '其他阅读控件' }).focus();
    control.focus();
    send('settled', token);
    expect(window.scrollTo).not.toHaveBeenCalled();
  });
});
