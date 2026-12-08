import { Activity } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { FundCashYield, FundCashYieldMetric } from './FundCashYield';
import { useFundCashYield } from './use-fund-cash-yield';
import { FundCashYieldApiError, type FundCashYieldReading } from './fund-cash-yield-api';
import { cashYieldFixture } from './fund-cash-yield.test-support';
import type { PublishedOverview } from './api';
import { fundProfileKey, FundProfileApiError } from './fund-profile-api';

const mocks = vi.hoisted(() => ({ get: vi.fn(), getRefresh: vi.fn() }));
vi.mock('./fund-cash-yield-api', async (original) => ({
  ...(await original<typeof import('./fund-cash-yield-api')>()),
  getFundCashYield: mocks.get,
}));
vi.mock('./fund-cash-refresh-api', async (original) => ({
  ...(await original<typeof import('./fund-cash-refresh-api')>()),
  getFundCashRefresh: mocks.getRefresh,
}));
const clients: QueryClient[] = [];
beforeEach(() => {
  mocks.getRefresh.mockReset().mockRejectedValue(new Error('CLOSED_STATUS_NOT_UNDER_TEST'));
  mocks.get.mockReset().mockImplementation(async () => ({
    response: cashYieldFixture().response,
    expiresAtMonotonic: performance.now() + 60_000,
  }));
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.restoreAllMocks();
  vi.useRealTimers();
});
type Props = {
  overview: PublishedOverview;
  disabled?: boolean;
  checking?: boolean;
  capture?: (response: boolean) => void;
};
function Probe({ overview, disabled, checking, capture }: Props) {
  const state = useFundCashYield(overview, disabled, checking);
  capture?.(state.response !== undefined);
  return (
    <>
      <dl aria-label="报价分配指标">
        <FundCashYieldMetric state={state} />
      </dl>
      <FundCashYield state={state} />
    </>
  );
}
function mount(options: Partial<Props> = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  });
  clients.push(client);
  const overview = cashYieldFixture().overview;
  const tree = (props: Partial<Props> = {}, hidden = false) => (
    <QueryClientProvider client={client}>
      <Activity mode={hidden ? 'hidden' : 'visible'}>
        <Probe overview={overview} {...options} {...props} />
      </Activity>
    </QueryClientProvider>
  );
  return { ...render(tree()), tree, client, overview };
}
const summary = () => screen.getByLabelText('报价分配指标');
const section = () => screen.getByRole('region', { name: '近12月现金分配率' });

describe('single-reader fund cash yield summary and same-page evidence', () => {
  it('shares one read between the core value and native inline details without navigation/IO on expansion', async () => {
    mount();
    await waitFor(() => expect(within(summary()).getByText('2.46%')).toBeVisible());
    expect(mocks.get).toHaveBeenCalledTimes(1);
    const location = window.location.href;
    fireEvent.click(within(section()).getByText('展开计算、来源与覆盖依据'));
    const details = section().querySelector('details')!;
    await waitFor(() => expect(details.open).toBe(true));
    expect(within(details).getByText('123 / 1000 元 / 份')).toBeVisible();
    expect(within(details).getByText('第 9223372036854775807 次收据')).toBeVisible();
    expect(within(details).getByText('2026-10-23T05:59:55.0000123Z')).toBeVisible();
    expect(within(details).getByText(/不是当时实际收取或精确发布时间/)).toBeVisible();
    expect(within(details).getByText(/不是上述12个月窗口起点/)).toBeVisible();
    expect(section()).toHaveTextContent('支付状态未核验');
    expect(window.location.href).toBe(location);
    expect(mocks.get).toHaveBeenCalledTimes(1);
  });
  it('keeps unknown visible and specific without treating missing facts as zero', async () => {
    const response = {
      ...cashYieldFixture().response,
      status: 'unknown',
      reason_code: 'SOURCE_NOT_COLLECTED',
      source: null,
      result: null,
    };
    mocks.get.mockResolvedValue({ response, expiresAtMonotonic: performance.now() + 60_000 });
    mount();
    await waitFor(() => expect(summary()).toHaveTextContent('尚未保存完整分配来源'));
    expect(within(summary()).getByText('—')).toBeVisible();
    expect(section()).not.toHaveTextContent('0.00%');
    expect(section()).not.toHaveTextContent('2.46%');
  });
  it('does not query or render a real yield on fixtures', () => {
    const overview = cashYieldFixture().overview;
    overview.data_mode = 'fixture';
    mount({ overview });
    expect(screen.queryByRole('region', { name: '近12月现金分配率' })).not.toBeInTheDocument();
    expect(mocks.get).not.toHaveBeenCalled();
  });
  it('known display withdrawal disables the initial read and hides any prior rate immediately', async () => {
    const view = mount({ disabled: true });
    expect(mocks.get).not.toHaveBeenCalled();
    expect(summary()).toHaveTextContent('资料展示已停用');
    view.rerender(view.tree({ disabled: false }));
    await waitFor(() => expect(summary()).toHaveTextContent('2.46%'));
    view.rerender(view.tree({ disabled: true }));
    expect(summary()).not.toHaveTextContent('2.46%');
    expect(section()).not.toHaveTextContent('123 / 1000');
  });
  it('observes a separate explicit profile 403 without another profile GET or reviving cash on profile recovery', async () => {
    const view = mount();
    await waitFor(() => expect(summary()).toHaveTextContent('2.46%'));
    const key = fundProfileKey(view.overview.instrument.id);
    act(() => {
      view.client.setQueryData(key, { independent: true });
      view.client
        .getQueryCache()
        .find({ queryKey: key, exact: true })!
        .setState({ error: new FundProfileApiError('UNAVAILABLE', 403), status: 'error' });
    });
    expect(summary()).not.toHaveTextContent('2.46%');
    expect(summary()).toHaveTextContent('资料展示已停用');
    expect(mocks.get).toHaveBeenCalledTimes(1);
    mocks.get.mockImplementation(() => new Promise(() => {}));
    act(() => view.client.setQueryData(key, { recovered: true }));
    expect(summary()).not.toHaveTextContent('2.46%');
    await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(2));
  });
  it.each([503, 502])(
    'keeps independent cash evidence when the profile reader alone fails %i',
    async (status) => {
      const view = mount();
      await waitFor(() => expect(summary()).toHaveTextContent('2.46%'));
      const key = fundProfileKey(view.overview.instrument.id);
      act(() => {
        view.client.setQueryData(key, { independent: true });
        view.client
          .getQueryCache()
          .find({ queryKey: key, exact: true })!
          .setState({
            error: new FundProfileApiError(
              status === 502 ? 'INVALID_RESPONSE' : 'UNAVAILABLE',
              status,
            ),
            status: 'error',
          });
      });
      expect(summary()).toHaveTextContent('2.46%');
      expect(mocks.get).toHaveBeenCalledTimes(1);
    },
  );
  it('never exposes a retained ratio on first reveal after a hidden profile withdrawal', async () => {
    const view = mount();
    await waitFor(() => expect(summary()).toHaveTextContent('2.46%'));
    view.rerender(view.tree({}, true));
    const key = fundProfileKey(view.overview.instrument.id);
    act(() => {
      view.client.setQueryData(key, { independent: true });
      view.client
        .getQueryCache()
        .find({ queryKey: key, exact: true })!
        .setState({ error: new FundProfileApiError('UNAVAILABLE', 403), status: 'error' });
    });
    const revealed: boolean[] = [];
    view.rerender(view.tree({ capture: (present) => revealed.push(present) }));
    expect(revealed[0]).toBe(false);
    expect(summary()).not.toHaveTextContent('2.46%');
    expect(summary()).toHaveTextContent('资料展示已停用');
  });
  it('ignores a cancelled old cash 403 after a replacement context has been admitted', async () => {
    let rejectOld: (error: unknown) => void = () => {};
    let oldSignal: AbortSignal | undefined;
    mocks.get.mockImplementationOnce((_overview, signal) => {
      oldSignal = signal;
      return new Promise((_resolve, reject) => {
        rejectOld = reject;
      });
    });
    const view = mount();
    await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(1));
    const { overview, response } = cashYieldFixture();
    overview.view_context = {
      ...overview.view_context,
      id: `v1:${'1'.repeat(64)}:none:25`,
      snapshot_id: '1'.repeat(64),
    };
    response.view_context = { ...overview.view_context };
    mocks.get.mockResolvedValueOnce({ response, expiresAtMonotonic: performance.now() + 60_000 });
    view.rerender(view.tree({ overview }));
    await waitFor(() => expect(summary()).toHaveTextContent('2.46%'));
    expect(oldSignal!.aborted).toBe(true);
    await act(async () => rejectOld(new FundCashYieldApiError('UNAVAILABLE', 403)));
    expect(summary()).toHaveTextContent('2.46%');
  });
  it('does not reread for equivalent overview references, unrelated fields or same-price content', async () => {
    const view = mount();
    await waitFor(() => expect(summary()).toHaveTextContent('2.46%'));
    view.rerender(
      view.tree({ overview: { ...view.overview, quote: { ...view.overview.quote }, metrics: [] } }),
    );
    expect(mocks.get).toHaveBeenCalledTimes(1);
    expect(summary()).toHaveTextContent('2.46%');
  });
  it('hides the old ratio during reread, on ordinary failure, and recovers only by successful retry', async () => {
    mount();
    await waitFor(() => expect(summary()).toHaveTextContent('2.46%'));
    let reject: (value: unknown) => void = () => {};
    mocks.get.mockImplementationOnce(
      () =>
        new Promise((_resolve, rejecter) => {
          reject = rejecter;
        }),
    );
    fireEvent.click(screen.getByRole('button', { name: '重新读取分配率' }));
    await waitFor(() => expect(summary()).not.toHaveTextContent('2.46%'));
    await act(async () => reject(new FundCashYieldApiError('UNAVAILABLE', 503)));
    await waitFor(() => expect(summary()).toHaveTextContent('读取未确认'));
    expect(section()).not.toHaveTextContent('2.46%');
    fireEvent.click(screen.getByRole('button', { name: '重新读取分配率' }));
    await waitFor(() => expect(summary()).toHaveTextContent('2.46%'));
    expect(mocks.get).toHaveBeenCalledTimes(3);
  });
  it.each([403, 404, 409, 502])(
    'withdraws only its query family after %i/rejected evidence',
    async (status) => {
      const view = mount();
      const unrelated = ['service', 'v1', 'XSHG:510300', 'real', 'bars'];
      view.client.setQueryData(unrelated, { retained: 'original prices' });
      await waitFor(() => expect(summary()).toHaveTextContent('2.46%'));
      mocks.get.mockRejectedValueOnce(
        new FundCashYieldApiError(status === 502 ? 'INVALID_RESPONSE' : 'UNAVAILABLE', status),
      );
      fireEvent.click(screen.getByRole('button', { name: '重新读取分配率' }));
      await waitFor(() =>
        expect(summary()).toHaveTextContent(status === 409 ? '上下文已变化' : '已撤下'),
      );
      expect(summary()).not.toHaveTextContent('2.46%');
      expect(view.client.getQueryData(unrelated)).toEqual({ retained: 'original prices' });
      expect(
        view.client
          .getQueryCache()
          .findAll({ queryKey: ['service', 'fund-cash-yield'] })
          .every((query) => query.state.data === undefined),
      ).toBe(true);
    },
  );
  it('rebinds every public context field rather than trusting the unchanged opaque id', async () => {
    const view = mount();
    await waitFor(() => expect(summary()).toHaveTextContent('2.46%'));
    mocks.get.mockImplementationOnce(() => new Promise(() => {}));
    const overview = {
      ...view.overview,
      view_context: { ...view.overview.view_context, quote_cutoff: '2026-10-22T10:00:01Z' },
    };
    view.rerender(view.tree({ overview }));
    expect(summary()).not.toHaveTextContent('2.46%');
    await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(2));
  });
  it('Activity disconnect cancels its unfinished read and cannot admit a cancelled late success', async () => {
    let finish: (reading: FundCashYieldReading) => void = () => {};
    let signal: AbortSignal | undefined;
    mocks.get.mockImplementationOnce((_overview, receivedSignal) => {
      signal = receivedSignal;
      return new Promise((resolve) => {
        finish = resolve;
      });
    });
    const view = mount();
    await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(1));
    view.rerender(view.tree({}, true));
    expect(signal!.aborted).toBe(true);
    await act(async () =>
      finish({
        response: cashYieldFixture().response,
        expiresAtMonotonic: performance.now() + 60_000,
      }),
    );
    expect(
      view.client
        .getQueryCache()
        .findAll({ queryKey: ['service', 'fund-cash-yield'] })
        .every((query) => query.state.data === undefined),
    ).toBe(true);
    view.rerender(view.tree());
    await waitFor(() => expect(summary()).toHaveTextContent('2.46%'));
    expect(mocks.get).toHaveBeenCalledTimes(2);
  });
  it('does not expose expired evidence on the first Activity-revealed render', async () => {
    vi.useFakeTimers({
      toFake: ['Date', 'performance', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'],
    });
    const view = mount();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(summary()).toHaveTextContent('2.46%');
    view.rerender(view.tree({}, true));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_001);
    });
    expect(mocks.get).toHaveBeenCalledTimes(1);
    mocks.get.mockImplementation(() => new Promise(() => {}));
    const revealed: boolean[] = [];
    view.rerender(view.tree({ capture: (present) => revealed.push(present) }));
    expect(revealed[0]).toBe(false);
    expect(summary()).not.toHaveTextContent('2.46%');
  });
});
