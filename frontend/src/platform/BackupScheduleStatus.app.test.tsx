import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from '../App';
import { createTestService } from '../market/api.test-support';
import { backupScheduleFixture, backupScheduleResponse } from './backup-schedule.test-support';

vi.mock('../market/PriceChart', () => ({
  default: () => <div role="img" aria-label="离线图表占位" />,
}));
const originalFetch = globalThis.fetch;
beforeEach(() => window.history.replaceState(null, '', '/?page=market'));
afterEach(() => {
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
});

describe('settings-only backup integration', () => {
  it('mounts after API diagnostics with no initial read and preserves data mode and active page', async () => {
    sessionStorage.setItem('laicai.mode', '"demo"');
    const service = createTestService();
    const fetcher = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
      String(input) === '/api/v1/backup-schedule'
        ? Promise.resolve(backupScheduleResponse())
        : service.fetch(input, init),
    );
    vi.stubGlobal('fetch', fetcher);
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: Infinity } },
    });
    render(
      <QueryClientProvider client={client}>
        <App />
      </QueryClientProvider>,
    );
    await screen.findByText('42.60');
    const reads = () =>
      fetcher.mock.calls.filter(([url]) => String(url) === '/api/v1/backup-schedule');
    expect(reads()).toHaveLength(0);
    expect(screen.queryByRole('region', { name: '每日备份状态' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '预览设置' }));
    const card = screen.getByRole('region', { name: '每日备份状态' });
    expect(reads()).toHaveLength(0);
    const settings = screen.getByRole('region', { name: '预览设置' });
    expect(
      [...settings.querySelectorAll('section')]
        .map((node) => node.getAttribute('aria-label'))
        .slice(0, 2),
    ).toEqual(['API连接诊断', '每日备份状态']);
    fireEvent.click(within(card).getByRole('button', { name: '核对备份状态' }));
    await within(card).findByText('已取得计划记录');
    expect(reads()).toHaveLength(1);
    expect(screen.getByLabelText('数据模式')).toHaveValue('demo');
    expect(screen.getByText('42.60')).toBeVisible();
    expect(window.location.search).toBe('?page=market');
    fireEvent.click(screen.getByRole('button', { name: '预览设置' }));
    fireEvent.click(screen.getByRole('button', { name: '预览设置' }));
    expect(
      within(screen.getByRole('region', { name: '每日备份状态' })).getByRole('status'),
    ).toHaveTextContent('尚未核对');
    expect(reads()).toHaveLength(1);
    expect(sessionStorage.getItem('laicai.mode')).toBe('"demo"');
  });
  it('closing settings aborts its pending GET and a late body cannot populate a new mount', async () => {
    sessionStorage.setItem('laicai.mode', '"demo"');
    let resolve!: (response: Response) => void;
    const pending = new Promise<Response>((accept) => {
      resolve = accept;
    });
    const service = createTestService();
    const fetcher = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
      String(input) === '/api/v1/backup-schedule' ? pending : service.fetch(input, init),
    );
    vi.stubGlobal('fetch', fetcher);
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: Infinity } },
    });
    render(
      <QueryClientProvider client={client}>
        <App />
      </QueryClientProvider>,
    );
    await screen.findByText('42.60');
    fireEvent.click(screen.getByRole('button', { name: '预览设置' }));
    fireEvent.click(screen.getByRole('button', { name: '核对备份状态' }));
    const signal = fetcher.mock.calls.find(
      ([url]) => String(url) === '/api/v1/backup-schedule',
    )![1]!.signal!;
    fireEvent.click(screen.getByRole('button', { name: '预览设置' }));
    expect(signal.aborted).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: '预览设置' }));
    await act(async () => resolve(backupScheduleResponse(backupScheduleFixture())));
    expect(
      within(screen.getByRole('region', { name: '每日备份状态' })).getByRole('status'),
    ).toHaveTextContent('尚未核对');
    expect(screen.queryByText('最近归档记录')).not.toBeInTheDocument();
  });
});
