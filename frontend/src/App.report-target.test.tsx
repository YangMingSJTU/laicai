import { useEffect } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import {
  boundedReleaseReportScroll,
  initialReleaseReportEntry,
  releaseReportEntry,
  releaseReportIdentityMatches,
  releaseReportPosition,
  reloadedReleaseReportScroll,
  sameReleaseReportEntry,
} from './release-report-entry';
import { historyEntryKey } from './navigation-history';
import {
  parseStrategyTarget,
  strategyTargetUrl,
  type ReleaseReportTarget,
} from './strategies/strategy-links';

const release = '11111111-1111-4111-8111-111111111111';
const runA = '22222222-2222-4222-8222-222222222222';
const runB = '33333333-3333-4333-8333-333333333333';
const pairA = { runId: runA, reportId: 'a'.repeat(64) };
const pairB = { runId: runB, reportId: 'b'.repeat(64) };
const entryKey = '44444444-4444-4444-8444-444444444444';
const positionScope = '55555555-5555-4555-8555-555555555555';
const exact = {
  kind: 'release' as const,
  releaseId: release,
  scope: 'fixture' as const,
  instrumentId: 'TEST:REPORT-LINK',
};
let probe: {
  parent: 'pending' | 'ready' | 'unavailable';
  report: 'pending' | 'ready' | 'unavailable';
  chartRequired: boolean;
  chart: boolean;
  wrongIdentity: boolean;
};
const mounted = vi.fn();
const unmounted = vi.fn();
let lastReportChange: ((report: ReleaseReportTarget | null) => void) | undefined;
vi.mock('./strategies/ReleaseFocus', () => ({
  ReleaseFocus: function ReportProbe(props: {
    releaseId: string;
    scope: string;
    instrumentId: string;
    report?: ReleaseReportTarget;
    onReportChange?: (report: ReleaseReportTarget | null) => void;
  }) {
    lastReportChange = props.onReportChange;
    useEffect(() => {
      mounted();
      return unmounted;
    }, []);
    const markedRelease = probe.wrongIdentity ? runB : props.releaseId;
    return (
      <section
        data-release-focus-state={probe.parent}
        data-release-focus-release={markedRelease}
        data-release-focus-scope={props.scope}
        data-release-focus-instrument={props.instrumentId}
      >
        <h1>精确发布导航探针</h1>
        <a href="#release-backtests">历史回测锚点探针</a>
        <button onClick={() => props.onReportChange?.(pairA)}>选择报告 A</button>
        <button onClick={() => props.onReportChange?.(pairB)}>选择报告 B</button>
        <button onClick={() => props.onReportChange?.(null)}>关闭报告</button>
        {probe.parent === 'ready' && (
          <section id="release-backtests">
            <h2>回测目录探针</h2>
            {props.report && (
              <section
                id="release-backtest-report"
                data-release-report-state={probe.report}
                data-release-report-run={props.report.runId}
                data-release-report-id={props.report.reportId}
                data-release-report-release={markedRelease}
                data-release-report-scope={props.scope}
                data-release-report-instrument={props.instrumentId}
                data-release-report-chart-required={String(probe.chartRequired)}
              >
                <h3>固定报告 {props.report.runId}</h3>
                {probe.chart && (
                  <div className="bt-chart">
                    <canvas />
                  </div>
                )}
              </section>
            )}
          </section>
        )}
      </section>
    );
  },
}));
vi.mock('./market/PriceChart', () => ({ default: () => null }));
vi.mock('./market/CatalogWatchlist', () => ({ CatalogWatchlist: () => null }));
vi.mock('./platform/SystemAlerts', () => ({ SystemAlerts: () => null }));
vi.mock('./platform/ApiRuntimeStatus', () => ({ ApiRuntimeStatus: () => null }));
vi.mock('./platform/AccessSessionControl', () => ({ AccessSessionControl: () => null }));
vi.mock('./platform/SecurityAuditHistory', () => ({ SecurityAuditHistory: () => null }));

const clients: QueryClient[] = [];
let scroll = 0;
let navigationType: string | undefined;
let clock = 0;
let scrollTo: ReturnType<typeof vi.fn>;
const originalScrollY = Object.getOwnPropertyDescriptor(window, 'scrollY');
const state = (top = 0) => ({
  unrelated: 'preserved',
  laicaiEntryId: entryKey,
  laicaiEntryPosition: { scope: positionScope, index: 2 },
  laicaiEntryScroll: top,
  laicaiEntryScrollKey: entryKey,
});
function url(report: ReleaseReportTarget | null = pairA) {
  return `${strategyTargetUrl({ ...exact, ...(report ? { report } : {}) }, 'http://localhost/?page=market')}&kept=context`;
}
function rect(top: number, width = 960, height = 500): DOMRect {
  return {
    x: 0,
    y: top,
    top,
    bottom: top + height,
    left: 0,
    right: width,
    width,
    height,
    toJSON() {},
  };
}
beforeEach(() => {
  probe = {
    parent: 'ready',
    report: 'ready',
    chartRequired: false,
    chart: false,
    wrongIdentity: false,
  };
  scroll = 0;
  clock = 0;
  navigationType = 'navigate';
  mounted.mockClear();
  unmounted.mockClear();
  sessionStorage.setItem('laicai.mode', '"real"');
  window.history.replaceState(state(1750), '', url());
  vi.spyOn(performance, 'getEntriesByType').mockImplementation((type) =>
    type === 'navigation' ? ([{ type: navigationType }] as unknown as PerformanceEntry[]) : [],
  );
  vi.spyOn(performance, 'now').mockImplementation(() => clock);
  Object.defineProperty(window, 'scrollY', { configurable: true, get: () => scroll });
  vi.stubGlobal('innerHeight', 800);
  vi.spyOn(document.documentElement, 'scrollHeight', 'get').mockReturnValue(4000);
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
    this: HTMLElement,
  ) {
    if (this.classList.contains('site-header')) return rect(0, 1024, 72);
    if (this.id === 'release-backtest-report') return rect(1200 - scroll);
    if (this.id === 'release-backtests') return rect(1000 - scroll);
    if (this.tagName === 'CANVAS') return rect(1300 - scroll, 900, 300);
    return rect(0);
  });
  scrollTo = vi.fn((options: ScrollToOptions) => {
    if (typeof options.top === 'number') scroll = options.top;
  });
  vi.stubGlobal('scrollTo', scrollTo);
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.reject(new Error('UNDECLARED_TEST_READ'))),
  );
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  if (originalScrollY) Object.defineProperty(window, 'scrollY', originalScrollY);
});
async function setup() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const element = () => (
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>
  );
  const view = render(element());
  await screen.findByRole('heading', { name: '精确发布导航探针' });
  return { ...view, refresh: () => view.rerender(element()) };
}
const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 70)));

describe('exact report entry primitives', () => {
  it('recognizes only a fragment-free closed exact report URL', () => {
    const intent = initialReleaseReportEntry(`http://localhost${url()}`);
    expect(intent).toEqual({
      releaseId: release,
      scope: 'fixture',
      instrumentId: 'TEST:REPORT-LINK',
      report: pairA,
    });
    expect(initialReleaseReportEntry(`http://localhost${url()}#`)).toBeNull();
    expect(initialReleaseReportEntry(`http://localhost${url()}#release-backtests`)).toBeNull();
    expect(
      initialReleaseReportEntry(`http://localhost${url().replace('release_run=', 'other=')}`),
    ).toBeNull();
    expect(
      initialReleaseReportEntry(`http://localhost${url()}&release_report=${pairA.reportId}`),
    ).toBeNull();
    expect(initialReleaseReportEntry('not a URL')).toBeNull();
  });

  it('matches the complete release/report identity without using an unrelated market context', () => {
    const intent = releaseReportEntry({ ...exact, report: pairA });
    expect(sameReleaseReportEntry(intent, `http://localhost${url()}`)).toBe(true);
    expect(sameReleaseReportEntry(intent, `http://localhost${url(pairB)}`)).toBe(false);
    expect(sameReleaseReportEntry(intent, `http://localhost${url().replace(release, runB)}`)).toBe(
      false,
    );
    expect(
      releaseReportIdentityMatches(intent, {
        releaseId: release,
        scope: 'fixture',
        instrumentId: exact.instrumentId,
      }),
    ).toBe(true);
    expect(
      releaseReportIdentityMatches(intent, {
        releaseId: release,
        scope: 'real',
        instrumentId: exact.instrumentId,
      }),
    ).toBe(false);
  });

  it.each(['reload', 'back_forward'])('trusts a matching saved zero only for %s', (type) => {
    expect(reloadedReleaseReportScroll(state(0), type)).toBe(0);
    expect(reloadedReleaseReportScroll(state(1700), type)).toBe(1700);
    expect(
      reloadedReleaseReportScroll({ ...state(), laicaiEntryScrollKey: runB }, type),
    ).toBeUndefined();
    expect(
      reloadedReleaseReportScroll({ ...state(), laicaiEntryScroll: Infinity }, type),
    ).toBeUndefined();
    expect(
      reloadedReleaseReportScroll({ ...state(), laicaiEntryScroll: -1 }, type),
    ).toBeUndefined();
    expect(
      reloadedReleaseReportScroll({ ...state(), laicaiEntryScroll: 10_000_001 }, type),
    ).toBeUndefined();
  });

  it('does not trust inherited coordinates on a cold navigation', () => {
    expect(reloadedReleaseReportScroll(state(1750), 'navigate')).toBeUndefined();
    expect(reloadedReleaseReportScroll(state(1750), undefined)).toBeUndefined();
  });

  it('allows a report fragment only with an explicitly bounded trusted position, including zero', () => {
    const href = `http://localhost${url()}#release-backtests`;
    const intent = releaseReportEntry({ ...exact, report: pairA });
    for (const top of [0, 1900, 10_000_000]) {
      expect(initialReleaseReportEntry(href, top)).toEqual(intent);
      expect(sameReleaseReportEntry(intent, href, top)).toBe(true);
    }
    for (const top of [undefined, -1, NaN, Infinity, 10_000_001]) {
      expect(initialReleaseReportEntry(href, top)).toBeNull();
      expect(sameReleaseReportEntry(intent, href, top)).toBe(false);
      expect(boundedReleaseReportScroll(top)).toBeUndefined();
    }
    expect(sameReleaseReportEntry(intent, href.replace(release, runB), 1900)).toBe(false);
  });

  it('aligns the target below the header but preserves saved zero and rejects unsettled geometry', () => {
    const geometry = {
      elementTop: 800,
      elementWidth: 960,
      scrollY: 400,
      headerBottom: 72,
      scrollMargin: 88,
      maximum: 3200,
    };
    expect(releaseReportPosition(geometry)).toBe(1112);
    expect(releaseReportPosition({ ...geometry, savedTop: 0 })).toBe(0);
    expect(releaseReportPosition({ ...geometry, savedTop: 3000 })).toBe(3000);
    expect(releaseReportPosition({ ...geometry, savedTop: 3201 })).toBeNull();
    expect(releaseReportPosition({ ...geometry, elementWidth: 0 })).toBeNull();
    expect(releaseReportPosition({ ...geometry, headerBottom: NaN })).toBeNull();
  });
});

describe('App-owned exact report navigation and bounded reading', () => {
  it('locates a cold report without inheriting old coordinates or writing market reading state', async () => {
    sessionStorage.setItem('laicai.market-reading-positions.v1', 'untouched');
    await setup();
    await waitFor(() => expect(scrollTo).toHaveBeenCalledWith({ top: 1128, behavior: 'instant' }));
    expect(window.location.hash).toBe('');
    expect(window.history.state.unrelated).toBe('preserved');
    expect(sessionStorage.getItem('laicai.market-reading-positions.v1')).toBe('untouched');
    expect(fetch).not.toHaveBeenCalled();
  });

  it.each([0, 1900])(
    'restores matching same-entry reload position %s before the report heading',
    async (top) => {
      navigationType = 'reload';
      window.history.replaceState(state(top), '', url());
      await setup();
      await waitFor(() => expect(scrollTo).toHaveBeenCalledWith({ top, behavior: 'instant' }));
      expect(scrollTo).toHaveBeenCalledTimes(1);
    },
  );

  it('waits for both admitted parent and exact report, independently of a tall directory', async () => {
    probe.parent = 'pending';
    const view = await setup();
    await settle();
    expect(scrollTo).not.toHaveBeenCalled();
    probe.parent = 'ready';
    probe.report = 'pending';
    view.refresh();
    await settle();
    expect(scrollTo).not.toHaveBeenCalled();
    probe.report = 'ready';
    view.refresh();
    await waitFor(() => expect(scrollTo).toHaveBeenCalledTimes(1));
    expect(mounted).toHaveBeenCalledTimes(1);
  });

  it.each([0, 1900])(
    'restores trusted reload position %s with the original hash only after parent, report and canvas admission',
    async (top) => {
      navigationType = 'reload';
      window.history.replaceState(state(top), '', `${url()}#release-backtests`);
      const href = window.location.href;
      const length = window.history.length;
      const push = vi.spyOn(history, 'pushState');
      probe.parent = 'pending';
      probe.chartRequired = true;
      const view = await setup();
      await settle();
      expect(scrollTo).not.toHaveBeenCalled();
      probe.parent = 'ready';
      probe.report = 'pending';
      view.refresh();
      await settle();
      expect(scrollTo).not.toHaveBeenCalled();
      probe.report = 'ready';
      view.refresh();
      await settle();
      expect(scrollTo).not.toHaveBeenCalled();
      probe.chart = true;
      view.refresh();
      await waitFor(() => expect(scrollTo).toHaveBeenCalledWith({ top, behavior: 'instant' }));
      expect(window.location.href).toBe(href);
      expect(window.history.length).toBe(length);
      expect(push).not.toHaveBeenCalled();
    },
  );

  it('keeps a same-document back-forward startup hash and waits for the admitted report', async () => {
    navigationType = 'back_forward';
    window.history.replaceState(state(1800), '', `${url()}#release-backtests`);
    probe.report = 'pending';
    const view = await setup();
    await settle();
    expect(scrollTo).not.toHaveBeenCalled();
    probe.report = 'ready';
    view.refresh();
    await waitFor(() => expect(scrollTo).toHaveBeenCalledWith({ top: 1800, behavior: 'instant' }));
    expect(window.location.hash).toBe('#release-backtests');
  });

  it.each(['deadline', 'wheel', 'hidden'])(
    'keeps %s cancellation authoritative for a trusted hash reload',
    async (reason) => {
      navigationType = 'reload';
      window.history.replaceState(state(1900), '', `${url()}#release-backtests`);
      probe.report = 'pending';
      const view = await setup();
      await settle();
      if (reason === 'deadline') {
        clock = 5001;
        await settle();
      } else if (reason === 'wheel') {
        fireEvent(window, new Event('wheel'));
      } else {
        vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
        fireEvent(document, new Event('visibilitychange'));
        vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
      }
      probe.report = 'ready';
      view.refresh();
      await settle();
      expect(scrollTo).not.toHaveBeenCalled();
      expect(window.location.hash).toBe('#release-backtests');
    },
  );

  it.each(['navigate', 'reload'])('leaves an unowned cold fragment native on %s', async (type) => {
    navigationType = type;
    const stored = type === 'reload' ? { ...state(1900), laicaiEntryScrollKey: runB } : state(1900);
    window.history.replaceState(stored, '', `${url()}#release-backtests`);
    const href = window.location.href;
    const push = vi.spyOn(history, 'pushState');
    await setup();
    await settle();
    expect(scrollTo).not.toHaveBeenCalled();
    expect(window.location.href).toBe(href);
    expect(push).not.toHaveBeenCalled();
  });

  it('waits for the actual nonzero canvas when the exact report requires a chart', async () => {
    probe.chartRequired = true;
    const view = await setup();
    await settle();
    expect(scrollTo).not.toHaveBeenCalled();
    probe.chart = true;
    view.refresh();
    await waitFor(() => expect(scrollTo).toHaveBeenCalledTimes(1));
  });

  it('never admits markers for another release identity', async () => {
    probe.wrongIdentity = true;
    await setup();
    await settle();
    expect(scrollTo).not.toHaveBeenCalled();
  });

  it.each(['parent', 'report'] as const)(
    'cancels unavailable %s without a later success jump',
    async (family) => {
      probe[family] = 'unavailable';
      const view = await setup();
      await settle();
      probe[family] = 'ready';
      view.refresh();
      await settle();
      expect(scrollTo).not.toHaveBeenCalled();
    },
  );

  it('keeps the original five-second deadline when report readiness arrives late', async () => {
    probe.report = 'pending';
    const view = await setup();
    await settle();
    clock = 5001;
    await settle();
    probe.report = 'ready';
    view.refresh();
    await settle();
    expect(scrollTo).not.toHaveBeenCalled();
  });

  it.each(['wheel', 'pointerdown', 'keydown', 'pagehide'])(
    'cancels an unfinished report intent on %s',
    async (type) => {
      probe.report = 'pending';
      const view = await setup();
      fireEvent(window, new Event(type));
      probe.report = 'ready';
      view.refresh();
      await settle();
      expect(scrollTo).not.toHaveBeenCalled();
    },
  );

  it('pushes only the explicit selection, keeps the release mounted and closes at the backtest section', async () => {
    window.history.replaceState(state(1700), '', url(null));
    await setup();
    scroll = 1700;
    const oldKey = historyEntryKey(window.history.state);
    const length = window.history.length;
    fireEvent.click(screen.getByRole('button', { name: '选择报告 A' }));
    await waitFor(() => expect(scrollTo).toHaveBeenCalledWith({ top: 1128, behavior: 'instant' }));
    expect(window.history.length).toBe(length + 1);
    expect(historyEntryKey(window.history.state)).not.toBe(oldKey);
    expect(window.history.state).not.toHaveProperty('laicaiEntryScrollKey');
    expect(window.history.state.unrelated).toBe('preserved');
    const params = new URLSearchParams(window.location.search);
    expect(params.get('strategy_from')).toBe('market');
    expect(params.get('kept')).toBe('context');
    expect(parseStrategyTarget(window.location.search)).toEqual({ ...exact, report: pairA });
    expect(mounted).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: '选择报告 A' }));
    expect(window.history.length).toBe(length + 1);
    fireEvent.click(screen.getByRole('button', { name: '关闭报告' }));
    await waitFor(() =>
      expect(scrollTo).toHaveBeenLastCalledWith({ top: 928, behavior: 'instant' }),
    );
    expect(parseStrategyTarget(window.location.search)).toEqual(exact);
    expect(mounted).toHaveBeenCalledTimes(1);
    expect(unmounted).not.toHaveBeenCalled();
    expect(fetch).not.toHaveBeenCalled();
  });

  it('restores an owned report traversal with saved zero rather than using another report heading', async () => {
    await setup();
    await waitFor(() => expect(scrollTo).toHaveBeenCalledTimes(1));
    scrollTo.mockClear();
    // Controlled popstate tests the App admission path, not native browser
    // history delivery. Native back/forward remains a separate browser check.
    window.history.replaceState(
      { ...state(0), laicaiEntryId: runB, laicaiEntryScrollKey: runB },
      '',
      url(pairB),
    );
    fireEvent.popState(window, { state: window.history.state });
    await waitFor(() => expect(scrollTo).toHaveBeenCalledWith({ top: 0, behavior: 'instant' }));
    expect(parseStrategyTarget(window.location.search)).toEqual({ ...exact, report: pairB });
    expect(mounted).toHaveBeenCalledTimes(1);
  });

  it('does not reuse an inherited foreign scroll key on a controlled report traversal', async () => {
    await setup();
    await waitFor(() => expect(scrollTo).toHaveBeenCalledTimes(1));
    scrollTo.mockClear();
    window.history.replaceState({ ...state(2300), laicaiEntryId: runB }, '', url(pairB));
    fireEvent.popState(window, { state: window.history.state });
    await waitFor(() => expect(scrollTo).toHaveBeenCalledWith({ top: 1128, behavior: 'instant' }));
  });

  it('holds an owned hash traversal until the parent, exact report and canvas are admitted', async () => {
    const view = await setup();
    await waitFor(() => expect(scrollTo).toHaveBeenCalledTimes(1));
    scrollTo.mockClear();
    probe.parent = 'pending';
    probe.chartRequired = true;
    view.refresh();
    window.history.replaceState(
      { ...state(2100), laicaiEntryId: runB, laicaiEntryScrollKey: runB },
      '',
      `${url(pairB)}#release-backtests`,
    );
    const href = window.location.href;
    // Controlled delivery covers admission order, not native traversal proof.
    fireEvent.popState(window, { state: window.history.state });
    await settle();
    expect(scrollTo).not.toHaveBeenCalled();
    probe.parent = 'ready';
    probe.report = 'pending';
    view.refresh();
    await settle();
    expect(scrollTo).not.toHaveBeenCalled();
    probe.report = 'ready';
    view.refresh();
    await settle();
    expect(scrollTo).not.toHaveBeenCalled();
    probe.chart = true;
    view.refresh();
    await waitFor(() => expect(scrollTo).toHaveBeenCalledWith({ top: 2100, behavior: 'instant' }));
    expect(window.location.href).toBe(href);
    expect(mounted).toHaveBeenCalledTimes(1);
  });

  it('does not send a hash traversal with a foreign scroll key through generic secondary restoration', async () => {
    await setup();
    await waitFor(() => expect(scrollTo).toHaveBeenCalledTimes(1));
    scrollTo.mockClear();
    window.history.replaceState(
      { ...state(2300), laicaiEntryId: runB },
      '',
      `${url(pairB)}#release-backtests`,
    );
    const href = window.location.href;
    fireEvent.popState(window, { state: window.history.state });
    await settle();
    expect(scrollTo).not.toHaveBeenCalled();
    expect(window.location.href).toBe(href);
  });

  it('does not intercept a native same-document report anchor as a new selected-report navigation', async () => {
    await setup();
    await waitFor(() => expect(scrollTo).toHaveBeenCalledTimes(1));
    scrollTo.mockClear();
    const push = vi.spyOn(history, 'pushState');
    // jsdom's anchor activation is a DOM regression only. The normal browser
    // acceptance separately verifies native history delivery and reading.
    fireEvent.click(screen.getByRole('link', { name: '历史回测锚点探针' }));
    await waitFor(() => expect(window.location.hash).toBe('#release-backtests'));
    await settle();
    expect(scrollTo).not.toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();
    expect(parseStrategyTarget(window.location.search)).toEqual({ ...exact, report: pairA });
    expect(mounted).toHaveBeenCalledTimes(1);
  });

  it('keeps explicit TEST scope readable on a cold report link in global demo mode', async () => {
    sessionStorage.setItem('laicai.mode', '"demo"');
    await setup();
    await waitFor(() => expect(scrollTo).toHaveBeenCalledWith({ top: 1128, behavior: 'instant' }));
    expect(parseStrategyTarget(window.location.search)).toEqual({ ...exact, report: pairA });
    expect(sessionStorage.getItem('laicai.mode')).toBe('"demo"');
    expect(fetch).not.toHaveBeenCalled();
  });

  it('selects and closes a TEST report in global demo mode without changing mode or release', async () => {
    sessionStorage.setItem('laicai.mode', '"demo"');
    window.history.replaceState(state(1700), '', url(null));
    await setup();
    fireEvent.click(screen.getByRole('button', { name: '选择报告 A' }));
    await waitFor(() => expect(scrollTo).toHaveBeenCalledWith({ top: 1128, behavior: 'instant' }));
    expect(parseStrategyTarget(window.location.search)).toEqual({ ...exact, report: pairA });
    fireEvent.click(screen.getByRole('button', { name: '关闭报告' }));
    await waitFor(() =>
      expect(scrollTo).toHaveBeenLastCalledWith({ top: 928, behavior: 'instant' }),
    );
    expect(parseStrategyTarget(window.location.search)).toEqual(exact);
    expect(sessionStorage.getItem('laicai.mode')).toBe('"demo"');
    expect(mounted).toHaveBeenCalledTimes(1);
    expect(fetch).not.toHaveBeenCalled();
  });

  it('restores a controlled TEST report traversal while preserving global demo mode', async () => {
    sessionStorage.setItem('laicai.mode', '"demo"');
    await setup();
    await waitFor(() => expect(scrollTo).toHaveBeenCalledTimes(1));
    scrollTo.mockClear();
    window.history.replaceState(
      { ...state(0), laicaiEntryId: runB, laicaiEntryScrollKey: runB },
      '',
      url(pairB),
    );
    fireEvent.popState(window, { state: window.history.state });
    await waitFor(() => expect(scrollTo).toHaveBeenCalledWith({ top: 0, behavior: 'instant' }));
    expect(sessionStorage.getItem('laicai.mode')).toBe('"demo"');
    expect(fetch).not.toHaveBeenCalled();
  });

  it('cancels a hidden document intent without reviving it when visible again', async () => {
    probe.report = 'pending';
    const view = await setup();
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    fireEvent(document, new Event('visibilitychange'));
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
    probe.report = 'ready';
    view.refresh();
    await settle();
    expect(scrollTo).not.toHaveBeenCalled();
  });

  it('rejects a late selection callback owned by a different release', async () => {
    await setup();
    const originalCallback = lastReportChange!;
    window.history.replaceState(
      { ...state(0), laicaiEntryId: runB, laicaiEntryScrollKey: runB },
      '',
      url().replace(release, runB),
    );
    fireEvent.popState(window, { state: window.history.state });
    await waitFor(() => expect(mounted).toHaveBeenCalledTimes(2));
    const href = window.location.href;
    const originalState = structuredClone(window.history.state);
    const length = window.history.length;
    act(() => originalCallback(pairB));
    expect(window.location.href).toBe(href);
    expect(window.history.state).toEqual(originalState);
    expect(window.history.length).toBe(length);
    expect(fetch).not.toHaveBeenCalled();
  });
});
