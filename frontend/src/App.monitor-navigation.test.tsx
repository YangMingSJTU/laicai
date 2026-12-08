import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';

vi.mock('./monitor/MonitorWorkspace', () => ({
  MonitorWorkspace: ({ onBrowseMarket }: { onBrowseMarket: () => void }) => (
    <section>
      <h1>盯盘测试首页</h1>
      <button onClick={onBrowseMarket}>查看原有行情</button>
    </section>
  ),
}));
vi.mock('./market/CatalogWatchlist', () => ({
  CatalogWatchlist: () => <h1>原有市场详情</h1>,
}));
vi.mock('./strategies/StrategyWorkspace', () => ({
  StrategyWorkspace: () => <h1>高级研究工作区</h1>,
}));
vi.mock('./platform/SystemAlerts', () => ({ SystemAlerts: () => null }));

beforeEach(() => sessionStorage.setItem('laicai.mode', '"real"'));
function mount(url = '/') {
  window.history.replaceState(null, '', url);
  return render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <App />
    </QueryClientProvider>,
  );
}

describe('monitor-first product navigation', () => {
  it('opens the minute monitor on a clean entry and keeps advanced tools collapsed', async () => {
    mount();
    expect(await screen.findByRole('heading', { name: '盯盘测试首页' })).toBeVisible();
    const nav = within(screen.getByRole('navigation', { name: '主导航' }));
    expect(nav.getByRole('button', { name: '盯盘' })).toHaveAttribute('aria-current', 'page');
    expect(nav.getByRole('button', { name: '策略' })).not.toBeVisible();
    expect(nav.getByRole('button', { name: '模拟盘' })).not.toBeVisible();
    fireEvent.click(nav.getByText('高级工具'));
    fireEvent.click(nav.getByRole('button', { name: '策略' }));
    expect(await screen.findByRole('heading', { name: '高级研究工作区' })).toBeVisible();
    expect(new URLSearchParams(window.location.search).get('page')).toBe('strategies');
  });

  it('preserves market links and returns home without retaining an account selection', async () => {
    mount('/?page=market&account_id=old-account');
    expect(await screen.findByRole('heading', { name: '原有市场详情' })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: '策略观察台首页' }));
    expect(await screen.findByRole('heading', { name: '盯盘测试首页' })).toBeVisible();
    expect(new URLSearchParams(window.location.search).get('page')).toBe('monitor');
    expect(new URLSearchParams(window.location.search).has('account_id')).toBe(false);
  });

  it('keeps an existing instrument fragment on its market page', async () => {
    mount('/?instrument=XSHG%3A510300#real-sources');
    expect(await screen.findByRole('heading', { name: '原有市场详情' })).toBeVisible();
    expect(screen.queryByRole('heading', { name: '盯盘测试首页' })).not.toBeInTheDocument();
    expect(window.location.hash).toBe('#real-sources');
  });

  it('preserves monitor and market selection across back-forward events', async () => {
    mount();
    await screen.findByRole('heading', { name: '盯盘测试首页' });
    fireEvent.click(screen.getByRole('button', { name: '查看原有行情' }));
    expect(await screen.findByRole('heading', { name: '原有市场详情' })).toBeVisible();
    window.history.replaceState(null, '', '/?page=monitor');
    fireEvent(window, new PopStateEvent('popstate'));
    expect(await screen.findByRole('heading', { name: '盯盘测试首页' })).toBeVisible();
  });
});
