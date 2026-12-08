import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { MonitorWorkspace } from './MonitorWorkspace';
import { monitorDemo } from './monitor-demo';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
it('keeps synthetic monitor interactions separate from the real API and browser notifications', async () => {
  const fetcher = vi.fn();
  const requestPermission = vi.fn();
  vi.stubGlobal('fetch', fetcher);
  vi.stubGlobal('Notification', { requestPermission, permission: 'default' });
  const browse = vi.fn();
  render(<MonitorWorkspace mode="demo" onBrowseMarket={browse} />);
  await screen.findByText('4.012');
  expect(screen.getByText(/报价、标的与提醒均为合成数据/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '设置价格条件' }));
  fireEvent.change(screen.getByLabelText('目标价格'), { target: { value: '4.100' } });
  fireEvent.click(screen.getByRole('button', { name: '添加演示条件' }));
  expect(screen.getByText('买入候选 · 上穿 4.100')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '开启浏览器提醒' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: '查看行情资料' }));
  expect(browse).toHaveBeenCalledOnce();
  expect(fetcher).not.toHaveBeenCalled();
  expect(requestPermission).not.toHaveBeenCalled();
});
it('shows an honest unconfigured state, prevents inventing a rule identity and never requests permission on mount', async () => {
  const snapshot = monitorDemo();
  snapshot.quote_status = 'unconfigured';
  snapshot.fresh_until = null;
  snapshot.source_id = null;
  snapshot.instruments = [];
  snapshot.rules = [];
  snapshot.alerts = [];
  const fetcher = vi.fn(
    async () =>
      new Response(JSON.stringify(snapshot), {
        headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
      }),
  );
  const requestPermission = vi.fn(async () => 'granted');
  vi.stubGlobal('fetch', fetcher);
  vi.stubGlobal('Notification', { requestPermission, permission: 'default' });
  render(<MonitorWorkspace mode="real" onBrowseMarket={vi.fn()} />);
  await screen.findByText('分钟行情尚未配置');
  expect(screen.getByRole('button', { name: '添加价格条件' })).toBeDisabled();
  expect(screen.getByLabelText('监控标的')).toBeDisabled();
  expect(requestPermission).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: '开启浏览器提醒' }));
  await waitFor(() => expect(requestPermission).toHaveBeenCalledOnce());
  expect(fetcher).toHaveBeenCalledTimes(1);
});

it('does not arm notifications when a permission response arrives after hiding or changing mode', async () => {
  let visibility: DocumentVisibilityState = 'visible';
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visibility);
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async () =>
        new Response(JSON.stringify(monitorDemo()), {
          headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
        }),
    ),
  );
  let finish: ((value: NotificationPermission) => void) | undefined;
  const requestPermission = vi.fn(
    () =>
      new Promise<NotificationPermission>((resolve) => {
        finish = resolve;
      }),
  );
  vi.stubGlobal('Notification', { requestPermission, permission: 'granted' });
  const view = render(<MonitorWorkspace mode="real" onBrowseMarket={vi.fn()} />);
  await screen.findByText('4.012');
  fireEvent.click(screen.getByRole('button', { name: '开启浏览器提醒' }));
  await act(async () => {
    visibility = 'hidden';
    document.dispatchEvent(new Event('visibilitychange'));
    visibility = 'visible';
    document.dispatchEvent(new Event('visibilitychange'));
    finish?.('granted');
  });
  expect(screen.queryByRole('button', { name: '浏览器提醒已开启' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '开启浏览器提醒' }));
  view.rerender(<MonitorWorkspace mode="demo" onBrowseMarket={vi.fn()} />);
  await act(async () => {
    finish?.('granted');
  });
  expect(screen.queryByRole('button', { name: '浏览器提醒已开启' })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: '开启浏览器提醒' })).toBeDisabled();
});
