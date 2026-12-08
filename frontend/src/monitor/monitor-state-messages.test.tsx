import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { MonitorWorkspace } from './MonitorWorkspace';
import { parseMonitorSnapshot, type MonitorSnapshotV2 } from './monitor-contract';
import { monitorDemo } from './monitor-demo';
import { monitorSampleState } from './monitor-reading';
import { sampledMonitorFixture } from './monitor-sampling.test-support';

const json = (body: unknown) =>
  new Response(JSON.stringify(body), {
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
function failedSample(code: string) {
  const sample = sampledMonitorFixture();
  Object.assign(sample, {
    availability: 'unavailable',
    quote_status: 'unavailable',
    source_id: null,
    last_error_code: code,
    last_success_at: null,
    fresh_until: null,
    snapshot_expires_at: null,
    instruments: [],
    rules: [],
    alerts: [],
  });
  return sample;
}
function closedSample(): MonitorSnapshotV2 {
  const sample = sampledMonitorFixture();
  sample.fresh_until = null;
  sample.snapshot_expires_at = null;
  sample.alerts = [];
  sample.instruments.forEach((item) => {
    item.availability = 'closed';
    item.last_price = null;
    item.previous_close = null;
    item.quote_at = new Date(Date.parse(sample.checked_at) - 86_400_000).toISOString();
    item.fresh_until = new Date(Date.parse(item.quote_at) + 180_000).toISOString();
    item.reason = 'INTRADAY_CLOSED';
  });
  return sample;
}
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it.each(['INTRADAY_SOURCE_DENIED', 'INTRADAY_SOURCE_RATE_LIMITED'])(
  'keeps the original minute parser compatible with the closed source code %s',
  (code) => {
    const legacy = monitorDemo();
    legacy.quote_status = 'unavailable';
    legacy.last_error_code = code;
    legacy.fresh_until = null;
    legacy.instruments.forEach((item) => {
      item.availability = 'unavailable';
      item.last_price = null;
      item.previous_close = null;
    });
    expect(parseMonitorSnapshot(legacy)).toBe(legacy);
  },
);

it.each([
  ['INTRADAY_SOURCE_UNAVAILABLE', /来源连接或响应失败/, /检查本机行情中继.*网络/],
  ['INTRADAY_SOURCE_INVALID', /来源返回的数据格式异常/, /检查本机行情中继/],
  ['INTRADAY_SOURCE_CLOCK_INVALID', /来源行情时间异常/, /来源时间.*本机时钟/],
  ['INTRADAY_SOURCE_CLOCK_CONFLICT', /同一行情时间返回了不同内容/, /来源时间与报价/],
  ['INTRADAY_SOURCE_STALE', /来源行情已过旧/, /等待来源提供新报价/],
  ['INTRADAY_RECEIPT_EXPIRED', /采集结果已超过接收有效期/, /等待下一轮自动采集/],
  ['INTRADAY_SOURCE_DENIED', /行情来源拒绝访问/, /确认来源访问权限/],
  ['INTRADAY_SOURCE_RATE_LIMITED', /行情来源暂时限流/, /按来源要求重试/],
])(
  'shows a fixed, actionable source message for %s without exposing error codes',
  async (code, reason, action) => {
    const sample = failedSample(code as string);
    expect(parseMonitorSnapshot(sample)).toBe(sample);
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => json(sample)),
    );
    render(<MonitorWorkspace mode="real" onBrowseMarket={vi.fn()} />);
    await screen.findByText(reason as RegExp);
    expect(screen.getByRole('alert')).toHaveTextContent(action as RegExp);
    expect(screen.getByText('最新价格采集未完成')).toBeInTheDocument();
    expect(screen.queryByText('监控读取未完成')).not.toBeInTheDocument();
    expect(screen.queryByText(code as string)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '添加价格条件' })).toBeDisabled();
  },
);

it('keeps unknown source details private and refreshes only the saved monitor state', async () => {
  const raw = 'unexpected-provider-detail-keep-private';
  const fetcher = vi.fn<typeof fetch>(async () => json(failedSample(raw)));
  vi.stubGlobal('fetch', fetcher);
  render(<MonitorWorkspace mode="real" onBrowseMarket={vi.fn()} />);
  await screen.findByText('最新价格采集未完成');
  expect(screen.queryByText(raw)).not.toBeInTheDocument();
  const refresh = screen.getByRole('button', { name: '刷新监控' });
  expect(refresh).toHaveAttribute('title', '仅重新读取已保存状态，不触发价格采集');
  expect(refresh).toHaveAccessibleDescription(/刷新监控不会触发价格采集/);
  fireEvent.click(refresh);
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
  for (const [url, init] of fetcher.mock.calls) {
    expect(url).toBe('/api/v1/monitor');
    expect(init?.method ?? 'GET').toBe('GET');
  }
});

it('distinguishes a failed API read from a source failure without exposing exception text', async () => {
  const raw = 'private-transport-exception';
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new Error(raw);
    }),
  );
  render(<MonitorWorkspace mode="real" onBrowseMarket={vi.fn()} />);
  await screen.findByText('监控读取未完成');
  expect(screen.getByRole('alert')).toHaveTextContent('本次监控读取失败，当前报价已撤下');
  expect(screen.queryByText('最新价格采集未完成')).not.toBeInTheDocument();
  expect(screen.queryByText(raw)).not.toBeInTheDocument();
});

it('labels a verified closed batch honestly while preserving its original quote clock and null price', async () => {
  const sample = closedSample();
  expect(parseMonitorSnapshot(sample)).toBe(sample);
  const original = JSON.stringify(sample);
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => json(sample)),
  );
  const view = render(<MonitorWorkspace mode="real" onBrowseMarket={vi.fn()} />);
  await screen.findByText('当前为非交易时段');
  expect(screen.queryByText(/采集时样本延迟/)).not.toBeInTheDocument();
  expect(screen.getAllByText('非交易时段，保留来源最后行情时间')).toHaveLength(
    sample.instruments.length,
  );
  expect(view.container.querySelectorAll('.monitor-price')).toHaveLength(sample.instruments.length);
  for (const price of view.container.querySelectorAll('.monitor-price'))
    expect(price.childNodes[0].textContent).toBe('—');
  const clock = new Date(sample.instruments[0].quote_at).toLocaleString('zh-CN', {
    timeZone: 'Asia/Shanghai',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  });
  expect(screen.getByText('行情时间 · 上海').nextElementSibling).toHaveTextContent(clock);
  expect(screen.getByText('上次采集 · 上海').nextElementSibling).not.toHaveTextContent(clock);
  expect(JSON.stringify(sample)).toBe(original);
});

it('does not let historical closed rows hide unavailable, expired, mixed or empty states', () => {
  const sample = closedSample();
  expect(monitorSampleState(sample, false)).toBe('当前为非交易时段');
  expect(monitorSampleState(sample, true)).toBe('已超过预计采集窗口');
  expect(
    monitorSampleState(
      { ...sample, availability: 'unavailable', quote_status: 'unavailable' },
      false,
    ),
  ).toBe('最新价格采集未完成');
  expect(monitorSampleState({ ...sample, availability: 'waiting' }, false)).toBe(
    '等待首次价格采集',
  );
  expect(monitorSampleState({ ...sample, instruments: [] }, false)).not.toBe('当前为非交易时段');
  expect(monitorSampleState({ ...sample, quote_status: 'unavailable' }, false)).not.toBe(
    '当前为非交易时段',
  );
  const mixed = structuredClone(sample);
  mixed.instruments[0].availability = 'snapshot';
  expect(monitorSampleState(mixed, false)).not.toBe('当前为非交易时段');
});
