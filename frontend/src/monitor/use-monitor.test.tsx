import { act, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { monitorDemo } from './monitor-demo';
import { useMonitor } from './use-monitor';
import { monitorCommands } from './monitor-command';
import type { MonitorCommand, MonitorMode } from './monitor-api';
import { sampledMonitorFixture } from './monitor-sampling.test-support';

function Probe({ mode = 'real' }: { mode?: MonitorMode }) {
  const monitor = useMonitor(mode);
  return (
    <>
      <output aria-label="价格">
        {!monitor.expired ? (monitor.response?.instruments[0]?.last_price ?? '未确认') : '已过期'}
      </output>
      <output aria-label="状态">
        {monitor.error ? '读取失败' : monitor.pending ? '核对中' : '已核对'}
      </output>
      <output aria-label="规则版本">{monitor.response?.rules[0]?.version ?? '未确认'}</output>
      <output aria-label="当前候选">{monitor.activeAlertIds.size}</output>
      <output aria-label="已过期记录">{monitor.expiredAlertIds.size}</output>
      <button onClick={monitor.refresh}>刷新</button>
    </>
  );
}
const json = (value = monitorDemo()) =>
  new Response(JSON.stringify(value), {
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it('expires candidates at their original deadline without another response while retaining the 330-second snapshot', async () => {
  vi.useFakeTimers();
  const snapshot = sampledMonitorFixture(Date.now(), 174_000);
  const original = JSON.stringify(snapshot);
  const fetcher = vi.fn(
    async () =>
      new Response(JSON.stringify(snapshot), {
        headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
      }),
  );
  vi.stubGlobal('fetch', fetcher);
  render(<Probe />);
  await act(async () => {});
  expect(screen.getByLabelText('当前候选')).toHaveTextContent('1');
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1_001);
  });
  expect(screen.getByLabelText('当前候选')).toHaveTextContent('0');
  expect(screen.getByLabelText('已过期记录')).toHaveTextContent('1');
  expect(screen.getByLabelText('价格')).toHaveTextContent('4.012');
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(JSON.stringify(snapshot)).toBe(original);
});

it('does not renew an original candidate deadline when the browser wall clock moves backwards', async () => {
  vi.useFakeTimers();
  const now = Date.now();
  const snapshot = sampledMonitorFixture(now, 174_000);
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async () =>
        new Response(JSON.stringify(snapshot), {
          headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
        }),
    ),
  );
  render(<Probe />);
  await act(async () => {});
  vi.setSystemTime(now - 3_600_000);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1_001);
  });
  expect(screen.getByLabelText('当前候选')).toHaveTextContent('0');
  expect(screen.getByLabelText('价格')).toHaveTextContent('4.012');
});

it('refreshes the replacement real reader once when an original mounted write confirms later', async () => {
  const before = monitorDemo();
  const after = monitorDemo();
  after.rules[0] = { ...after.rules[0], version: 2, enabled: false };
  let current = before;
  let resolvePost: ((response: Response) => void) | undefined;
  const command: MonitorCommand = {
    kind: 'enabled',
    request_id: crypto.randomUUID(),
    rule_id: before.rules[0].id,
    expected_version: 1,
    enabled: false,
  };
  const fetcher = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(
    (_input, init) =>
      init?.method === 'POST'
        ? new Promise((resolve) => {
            resolvePost = resolve;
          })
        : Promise.resolve(json(current)),
  );
  vi.stubGlobal('fetch', fetcher);
  const old = render(<Probe />);
  await act(async () => {});
  let saving: Promise<boolean> | undefined;
  await act(async () => {
    saving = monitorCommands.submit(command);
  });
  old.unmount();
  render(<Probe />);
  await act(async () => {});
  expect(screen.getByLabelText('规则版本')).toHaveTextContent('1');
  expect(monitorCommands.getSnapshot().command?.request_id).toBe(command.request_id);
  current = after;
  await act(async () => {
    resolvePost?.(
      new Response(
        JSON.stringify({
          contract: 'intraday-command/v1',
          request_id: command.request_id,
          status: 'confirmed',
          rule: after.rules[0],
        }),
        { headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' } },
      ),
    );
    expect(await saving).toBe(true);
  });
  expect(screen.getByLabelText('规则版本')).toHaveTextContent('2');
  expect(fetcher.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(1);
  expect(fetcher.mock.calls.filter(([, init]) => init?.method !== 'POST')).toHaveLength(3);
});

it('retains the original write across hidden/demo modes and defers its refresh until a visible real reader exists', async () => {
  let visibility: DocumentVisibilityState = 'visible';
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visibility);
  const snapshot = monitorDemo();
  let resolvePost: ((response: Response) => void) | undefined;
  const command: MonitorCommand = {
    kind: 'enabled',
    request_id: crypto.randomUUID(),
    rule_id: snapshot.rules[0].id,
    expected_version: 1,
    enabled: false,
  };
  const fetcher = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(
    (_input, init) =>
      init?.method === 'POST'
        ? new Promise((resolve) => {
            resolvePost = resolve;
          })
        : Promise.resolve(json(snapshot)),
  );
  vi.stubGlobal('fetch', fetcher);
  const view = render(<Probe />);
  await act(async () => {});
  let saving: Promise<boolean> | undefined;
  await act(async () => {
    saving = monitorCommands.submit(command);
  });
  await act(async () => {
    visibility = 'hidden';
    document.dispatchEvent(new Event('visibilitychange'));
  });
  view.rerender(<Probe mode="demo" />);
  expect(monitorCommands.getSnapshot().command?.request_id).toBe(command.request_id);
  await act(async () => {
    resolvePost?.(
      new Response(
        JSON.stringify({
          contract: 'intraday-command/v1',
          request_id: command.request_id,
          status: 'confirmed',
          rule: { ...snapshot.rules[0], version: 2, enabled: false },
        }),
        { headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' } },
      ),
    );
    expect(await saving).toBe(true);
  });
  expect(fetcher).toHaveBeenCalledTimes(2);
  await act(async () => {
    visibility = 'visible';
    document.dispatchEvent(new Event('visibilitychange'));
  });
  expect(fetcher).toHaveBeenCalledTimes(2);
  view.rerender(<Probe mode="real" />);
  await act(async () => {});
  expect(fetcher).toHaveBeenCalledTimes(3);
});

it('reads at 60 seconds, stops hidden reads, aborts in-flight requests and revalidates on resume', async () => {
  vi.useFakeTimers();
  let visibility: DocumentVisibilityState = 'visible';
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visibility);
  let late: ((response: Response) => void) | undefined;
  const fetcher = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(
    async () => json(),
  );
  vi.stubGlobal('fetch', fetcher);
  const view = render(<Probe />);
  await act(async () => {});
  expect(screen.getByLabelText('价格')).toHaveTextContent('4.012');
  expect(fetcher).toHaveBeenCalledTimes(1);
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
  expect(screen.getByLabelText('价格')).toHaveTextContent('未确认');
  await act(async () => {
    late?.(json());
    await vi.advanceTimersByTimeAsync(180_000);
  });
  expect(fetcher).toHaveBeenCalledTimes(2);
  await act(async () => {
    visibility = 'visible';
    document.dispatchEvent(new Event('visibilitychange'));
  });
  expect(fetcher).toHaveBeenCalledTimes(3);
  expect(screen.getByLabelText('价格')).toHaveTextContent('4.012');
  view.unmount();
});

it('withdraws old prices after an invalid response and expires current data without another HTTP response', async () => {
  vi.useFakeTimers();
  const first = monitorDemo();
  first.fresh_until = new Date(Date.now() + 1_000).toISOString();
  first.instruments.forEach((instrument) => {
    instrument.fresh_until = first.fresh_until!;
  });
  const fetcher = vi.fn(async () => json(first));
  vi.stubGlobal('fetch', fetcher);
  render(<Probe />);
  await act(async () => {});
  expect(screen.getByLabelText('价格')).toHaveTextContent('4.012');
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1_001);
  });
  expect(screen.getByLabelText('价格')).toHaveTextContent('已过期');
  fetcher.mockResolvedValueOnce(json({ ...first, unexpected: true } as typeof first));
  await act(async () => {
    screen.getByRole('button', { name: '刷新' }).click();
  });
  expect(screen.getByLabelText('价格')).toHaveTextContent('未确认');
  expect(screen.getByLabelText('状态')).toHaveTextContent('读取失败');
});
