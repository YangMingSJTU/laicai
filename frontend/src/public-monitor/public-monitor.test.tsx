import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { monitorDemo } from '../monitor/monitor-demo';
import { sampledMonitorFixture } from '../monitor/monitor-sampling.test-support';
import { PublicMonitor } from './PublicMonitor';
import { publicMonitorConfig, validatedPublicMonitorConfig } from './config';
import { getPublicMonitor } from './public-api';

const env = {
  VITE_LAICAI_PUBLIC_API_ORIGIN: 'https://test-monitor.tailfixture.ts.net',
  VITE_LAICAI_PUBLIC_API_HOST: 'test-monitor.tailfixture.ts.net',
  VITE_LAICAI_PUBLIC_BASE_PATH: '/laicai/',
};
const config = publicMonitorConfig(env);
const json = (value: unknown = monitorDemo()) =>
  new Response(JSON.stringify(value), {
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('public monitor build binding', () => {
  it('binds a canonical HTTPS Funnel origin, exact host and static project base without depending on key order', () => {
    expect(config.public_api_origin).toBe(env.VITE_LAICAI_PUBLIC_API_ORIGIN);
    expect(
      publicMonitorConfig({
        ...env,
        VITE_LAICAI_PUBLIC_API_ORIGIN: env.VITE_LAICAI_PUBLIC_API_ORIGIN + '/',
      }),
    ).toEqual(config);
    expect(
      validatedPublicMonitorConfig({
        base_path: config.base_path,
        expected_host: config.expected_host,
        public_api_origin: config.public_api_origin,
        contract: config.contract,
      }),
    ).toEqual(config);
  });
  it('rejects credentials, private/nonmatching hosts, ports, paths, query/fragment and unsafe Pages paths', () => {
    for (const origin of [
      'http://test-monitor.tailfixture.ts.net',
      'https://127.0.0.1',
      'https://other.tailfixture.ts.net',
      'https://test-monitor.tailfixture.ts.net.evil.example',
      'https://user:secret@test-monitor.tailfixture.ts.net',
      env.VITE_LAICAI_PUBLIC_API_ORIGIN + ':443',
      env.VITE_LAICAI_PUBLIC_API_ORIGIN + '/api',
      env.VITE_LAICAI_PUBLIC_API_ORIGIN + '?key=value',
      env.VITE_LAICAI_PUBLIC_API_ORIGIN + '#fragment',
    ])
      expect(() =>
        publicMonitorConfig({ ...env, VITE_LAICAI_PUBLIC_API_ORIGIN: origin }),
      ).toThrow();
    for (const base of ['/laicai', '//laicai/', '/x/../', '/%2f/', '/x/?foo'])
      expect(() => publicMonitorConfig({ ...env, VITE_LAICAI_PUBLIC_BASE_PATH: base })).toThrow();
    expect(() => publicMonitorConfig({})).toThrow();
  });
});

it('uses only a fixed anonymous GET and admits the existing complete no-store contract', async () => {
  const fetcher = vi.fn(async () => json());
  vi.stubGlobal('fetch', fetcher);
  await getPublicMonitor(config);
  expect(fetcher).toHaveBeenCalledWith(`${config.public_api_origin}/api/v1/monitor`, {
    method: 'GET',
    credentials: 'omit',
    mode: 'cors',
    cache: 'no-store',
    redirect: 'error',
    referrerPolicy: 'no-referrer',
    headers: { Accept: 'application/json' },
    signal: undefined,
  });
  const malformed = monitorDemo();
  malformed.instruments[0].availability = 'stale';
  fetcher.mockResolvedValueOnce(json(malformed));
  await expect(getPublicMonitor(config)).rejects.toThrow('INVALID_RESPONSE');
  fetcher.mockResolvedValueOnce(
    new Response(JSON.stringify(monitorDemo()), {
      headers: { 'Content-Type': 'application/json' },
    }),
  );
  await expect(getPublicMonitor(config)).rejects.toThrow('INVALID_RESPONSE');
});

it('renders read-only information without auth, editing, account or audit controls and withdraws a failed refresh', async () => {
  const fetcher = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(
    async () => json(),
  );
  const permission = vi.fn();
  vi.stubGlobal('fetch', fetcher);
  vi.stubGlobal('Notification', { requestPermission: permission, permission: 'default' });
  render(<PublicMonitor config={config} />);
  await screen.findByText('4.012');
  expect(screen.getByText('条件 1')).toBeInTheDocument();
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
  expect(
    screen.queryByRole('button', { name: /添加|停用|启用|登录|高级|账户/ }),
  ).not.toBeInTheDocument();
  expect(permission).not.toHaveBeenCalled();
  fetcher.mockRejectedValueOnce(new TypeError('offline'));
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: '更新页面' }));
  });
  expect(screen.queryByText('4.012')).not.toBeInTheDocument();
  expect(screen.getByText('公开行情暂不可用')).toBeInTheDocument();
  expect(fetcher).toHaveBeenCalledTimes(2);
  for (const [url] of fetcher.mock.calls)
    expect(url).toBe(`${config.public_api_origin}/api/v1/monitor`);
});

it('keeps the original 60-second interval, aborts hidden requests, ignores late bodies and reads afresh on return', async () => {
  vi.useFakeTimers();
  let visibility: DocumentVisibilityState = 'visible';
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visibility);
  let late: ((value: Response) => void) | undefined;
  const fetcher = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(
    async () => json(),
  );
  vi.stubGlobal('fetch', fetcher);
  render(<PublicMonitor config={config} />);
  await act(async () => {});
  expect(screen.getByText('4.012')).toBeInTheDocument();
  fetcher.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        late = resolve;
      }),
  );
  await act(async () => {
    await vi.advanceTimersByTimeAsync(60_000);
  });
  expect(fetcher).toHaveBeenCalledTimes(2);
  const signal = fetcher.mock.calls[1][1]?.signal;
  await act(async () => {
    visibility = 'hidden';
    document.dispatchEvent(new Event('visibilitychange'));
  });
  expect(signal?.aborted).toBe(true);
  await act(async () => {
    late?.(json());
    await vi.advanceTimersByTimeAsync(180_000);
  });
  expect(screen.queryByText('4.012')).not.toBeInTheDocument();
  expect(fetcher).toHaveBeenCalledTimes(2);
  await act(async () => {
    visibility = 'visible';
    document.dispatchEvent(new Event('visibilitychange'));
  });
  expect(fetcher).toHaveBeenCalledTimes(3);
  expect(screen.getByText('4.012')).toBeInTheDocument();
});

it('expires current prices and active alert labels locally without inventing a new successful read', async () => {
  vi.useFakeTimers();
  const now = Date.now();
  const value = monitorDemo(now);
  value.fresh_until = new Date(now + 1_000).toISOString();
  value.instruments.forEach((item) => {
    item.fresh_until = value.fresh_until!;
  });
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => json(value)),
  );
  render(<PublicMonitor config={config} />);
  await act(async () => {});
  expect(screen.getByText('4.012')).toBeInTheDocument();
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1_001);
  });
  expect(screen.queryByText('4.012')).not.toBeInTheDocument();
  expect(screen.getByText('行情需要更新')).toBeInTheDocument();
});

it('shows a valid five-minute snapshot with zero rules as an unconfigured reminder choice, without inventing conditions', async () => {
  const value = sampledMonitorFixture();
  value.rules = [];
  value.alerts = [];
  const fetcher = vi.fn(async () => json(value));
  vi.stubGlobal('fetch', fetcher);
  render(<PublicMonitor config={config} />);
  await screen.findByText('4.012');
  expect(screen.getAllByText('尚未设置关注条件')).toHaveLength(2);
  expect(
    within(screen.getByRole('region', { name: /近期记录/ })).getByText(
      '尚未配置提醒条件，由页面维护者在本机配置后同步，访客无需配置。',
    ),
  ).toBeVisible();
  expect(screen.getByText('暂未产生候选提示')).toBeInTheDocument();
  expect(screen.queryByText(/预计下轮 · 上海/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '数据详情' }));
  expect(screen.getByText(/页面每60秒读取已存状态/)).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /登录|添加|保存|配置/ })).not.toBeInTheDocument();
  expect(fetcher).toHaveBeenCalledTimes(1);
});

it('keeps unreceived and failed counts unknown instead of claiming zero or missing configuration', async () => {
  let complete: ((response: Response) => void) | undefined;
  vi.stubGlobal(
    'fetch',
    vi.fn(
      () =>
        new Promise<Response>((resolve) => {
          complete = resolve;
        }),
    ),
  );
  const { container } = render(<PublicMonitor config={config} />);
  expect(screen.getByRole('heading', { name: /关注行情 待确认/ })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: /近期记录 待确认/ })).toBeInTheDocument();
  expect(screen.queryByText('暂未产生候选提示')).not.toBeInTheDocument();
  expect(screen.queryByText(/尚未配置提醒条件/)).not.toBeInTheDocument();
  expect(container.querySelector('[data-rule-id]')).toBeNull();
  await act(async () => {
    complete?.(new Response('{}', { status: 503 }));
  });
  expect(screen.getByText('公开行情暂不可用')).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: /近期记录 待确认/ })).toBeInTheDocument();
  expect(screen.queryByText(/尚未配置提醒条件/)).not.toBeInTheDocument();
  expect(screen.queryByText('暂未产生候选提示')).not.toBeInTheDocument();
});

it('distinguishes all paused conditions from enabled conditions waiting for a crossing', async () => {
  const value = sampledMonitorFixture();
  value.alerts = [];
  value.rules[0].enabled = false;
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => json(value)),
  );
  render(<PublicMonitor config={config} />);
  await screen.findByText('4.012');
  expect(screen.getByText('该标的条件已全部停用')).toBeVisible();
  expect(screen.getByText('已保存条件全部停用，当前不会产生新的条件提醒。')).toBeVisible();
  expect(screen.queryByText(/已启用条件等待后续/)).not.toBeInTheDocument();
});

it('keeps conditions for absent instruments available without creating another editable workspace', async () => {
  const value = sampledMonitorFixture();
  value.alerts = [];
  value.rules.push({
    ...value.rules[0],
    id: '00000000-0000-4000-8000-000000000009',
    instrument_id: 'TEST:REMOVED',
    side: 'sell',
    direction: 'cross_above',
    threshold: '9.900',
  });
  const fetcher = vi.fn(async () => json(value));
  vi.stubGlobal('fetch', fetcher);
  const { container } = render(<PublicMonitor config={config} />);
  await screen.findByText('4.012');
  const other = screen.getByText('其他已保存条件 · 1 条').closest('details')!;
  fireEvent.click(within(other).getByText('其他已保存条件 · 1 条'));
  expect(other).toHaveAttribute('open');
  expect(within(other).getByText('卖出候选')).toBeVisible();
  expect(within(other).getByText('价格上穿', { exact: false })).toBeVisible();
  expect(within(other).getByText('9.900')).toBeVisible();
  expect(container.querySelectorAll('[data-rule-id]')).toHaveLength(2);
  expect(
    screen.queryByRole('button', { name: /停用|保存|登录|高级|分析|复盘/ }),
  ).not.toBeInTheDocument();
  expect(fetcher).toHaveBeenCalledTimes(1);
});

function recordsFixture(now = Date.now(), count = 5) {
  const value = sampledMonitorFixture(now);
  value.alerts = Array.from({ length: count }, (_, index) => ({
    ...value.alerts[0],
    id: (index + 1).toString(16).padStart(64, '0'),
    active: false,
    quote_at: new Date(now - 5_000 - index * 300_000).toISOString(),
    triggered_at: new Date(now - index * 300_000).toISOString(),
    valid_until: new Date(now + 175_000 - index * 300_000).toISOString(),
  }));
  return value;
}

it('shows three recent records, explicitly expands the admitted prefix and preserves its truncation warning', async () => {
  const value = recordsFixture();
  value.has_more_alerts = true;
  const fetcher = vi.fn(async () => json(value));
  vi.stubGlobal('fetch', fetcher);
  const { container } = render(<PublicMonitor config={config} />);
  await screen.findByText('4.012');
  expect(container.querySelectorAll('.public-events-list > li')).toHaveLength(3);
  fireEvent.click(screen.getByRole('button', { name: '展开其余 2 条记录' }));
  expect(container.querySelectorAll('.public-events-list > li')).toHaveLength(5);
  expect(screen.getByText(/更早提示未在本页展示，本页不代表完整当日/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '收起记录' }));
  expect(container.querySelectorAll('.public-events-list > li')).toHaveLength(3);
  expect(fetcher).toHaveBeenCalledTimes(1);
});

it('explains the original event and independent sell/above intent rather than the edited rule or yesterday close', async () => {
  const value = recordsFixture(Date.now(), 1);
  value.rules[0].version = 2;
  value.rules[0].threshold = '4.500';
  value.alerts[0].side = 'sell';
  value.alerts[0].threshold = '3.900';
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => json(value)),
  );
  const { container } = render(<PublicMonitor config={config} />);
  await screen.findByText('4.012');
  const record = container.querySelector('[data-alert-id]') as HTMLElement;
  fireEvent.click(within(record).getByRole('button', { name: '查看依据' }));
  const evidence = record.querySelector('.public-evidence') as HTMLElement;
  expect(within(evidence).getByText('卖出候选 · 价格上穿 3.900')).toBeVisible();
  expect(within(evidence).getByText('v1')).toBeVisible();
  expect(within(evidence).getByText('4.002')).toBeVisible();
  expect(within(evidence).queryByText('4.500')).not.toBeInTheDocument();
  expect(within(evidence).queryByText('3.986')).not.toBeInTheDocument();
  expect(within(evidence).getByText(/采样间实际突破时间未知/)).toBeVisible();
});

it('withdraws a candidate at its own deadline while retaining the same record and the longer-readable snapshot', async () => {
  vi.useFakeTimers();
  const value = sampledMonitorFixture(Date.now(), 174_500);
  const fetcher = vi.fn(async () => json(value));
  vi.stubGlobal('fetch', fetcher);
  const { container } = render(<PublicMonitor config={config} />);
  await act(async () => {});
  const record = container.querySelector('[data-alert-id]') as HTMLElement;
  expect(record).toHaveAttribute('data-active', 'true');
  fireEvent.click(within(record).getByRole('button', { name: '查看依据' }));
  const original = within(record).getByText(/原有效期至/, { selector: 'small' }).textContent;
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1_001);
  });
  expect(record).toHaveAttribute('data-active', 'false');
  expect(within(record).getAllByText('历史 · 已过原有效期')).toHaveLength(2);
  expect(within(record).getByText(/原有效期至/, { selector: 'small' }).textContent).toBe(original);
  expect(screen.getByText('4.012')).toBeVisible();
  expect(container.querySelectorAll('[data-alert-id]')).toHaveLength(1);
  expect(fetcher).toHaveBeenCalledTimes(1);
});

it('keeps an opened original record in place, announces arrivals and withdraws all facts after a failed read', async () => {
  const value = recordsFixture();
  const fetcher = vi.fn(async () => json(value));
  vi.stubGlobal('fetch', fetcher);
  const { container } = render(<PublicMonitor config={config} />);
  await screen.findByText('4.012');
  const first = container.querySelector('[data-alert-id]') as HTMLElement;
  const originalId = first.dataset.alertId;
  fireEvent.click(within(first).getByRole('button', { name: '查看依据' }));
  const arrival = {
    ...value,
    alerts: [{ ...value.alerts[0], id: 'f'.repeat(64) }, ...value.alerts].slice(0, 5),
  };
  fetcher.mockResolvedValueOnce(json(arrival));
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: '更新页面' }));
  });
  expect((container.querySelector('[data-alert-id]') as HTMLElement).dataset.alertId).toBe(
    originalId,
  );
  expect(within(first).getByRole('button', { name: '收起依据' })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '有 1 条新记录，更新列表' }));
  expect((container.querySelector('[data-alert-id]') as HTMLElement).dataset.alertId).toBe(
    'f'.repeat(64),
  );
  fetcher.mockRejectedValueOnce(new TypeError('offline'));
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: '更新页面' }));
  });
  expect(container.querySelector('[data-alert-id]')).toBeNull();
  expect(screen.queryByText('4.012')).not.toBeInTheDocument();
  expect(screen.getByRole('heading', { name: /近期记录 待确认/ })).toBeVisible();
});

it('does not arm a delayed permission grant after the page becomes hidden', async () => {
  let visibility: DocumentVisibilityState = 'visible';
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visibility);
  let grant: ((permission: NotificationPermission) => void) | undefined;
  const permission = vi.fn(
    () =>
      new Promise<NotificationPermission>((resolve) => {
        grant = resolve;
      }),
  );
  const delivered = vi.fn();
  class BrowserNotification {
    static permission = 'granted';
    static requestPermission = permission;
    constructor() {
      delivered();
    }
  }
  vi.stubGlobal('Notification', BrowserNotification);
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => json(sampledMonitorFixture())),
  );
  render(<PublicMonitor config={config} />);
  await screen.findByText('4.012');
  fireEvent.click(screen.getByRole('button', { name: '开启浏览器提醒' }));
  await act(async () => {
    visibility = 'hidden';
    document.dispatchEvent(new Event('visibilitychange'));
    grant?.('granted');
  });
  expect(screen.queryByRole('button', { name: '提醒已开启' })).not.toBeInTheDocument();
  expect(delivered).not.toHaveBeenCalled();
});

it('shows zero alerts with existing rules as a normal waiting state and preserves the actual condition', async () => {
  const value = sampledMonitorFixture();
  value.alerts = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => json(value)),
  );
  render(<PublicMonitor config={config} />);
  await screen.findByText('4.012');
  expect(
    screen.getByText('已启用条件等待后续有效样本穿越；空列表不代表行情持续在线。'),
  ).toBeInTheDocument();
  const condition = screen.getByText('条件 1').closest('details')!;
  expect(condition).not.toHaveAttribute('open');
  fireEvent.click(within(condition).getByText('条件 1'));
  expect(condition).toHaveAttribute('open');
  expect(within(condition).getByText('4.000')).toBeVisible();
  expect(within(condition).getByText('买入候选')).toBeVisible();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});
