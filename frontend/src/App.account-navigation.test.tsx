import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';

const heightDescriptor = Object.getOwnPropertyDescriptor(document.documentElement, 'scrollHeight');

const target = vi.hoisted(() => ({
  accountId: '11111111-1111-4111-8111-111111111111',
  releaseId: '22222222-2222-4222-8222-222222222222',
  instrumentId: 'TEST:ACCOUNT',
  scope: 'fixture' as const,
  includeArchived: true,
}));
vi.mock('./market/CatalogWatchlist', () => ({
  CatalogWatchlist: ({ onAccount }: { onAccount: (value: typeof target) => void }) => (
    <button onClick={() => onAccount(target)}>核验后查看账户</button>
  ),
}));
vi.mock('./execution/SimulationWorkspace', () => ({
  SimulationWorkspace: ({ onBack }: { onBack: () => void }) => (
    <section>
      <h1>精确模拟盘测试入口</h1>
      <button onClick={onBack}>返回市场测试入口</button>
    </section>
  ),
}));
vi.mock('./platform/SystemAlerts', () => ({ SystemAlerts: () => null }));

function mount() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <App />
    </QueryClientProvider>,
  );
}
beforeEach(() => {
  sessionStorage.clear();
  sessionStorage.setItem('laicai.mode', '"real"');
  window.history.replaceState(
    null,
    '',
    `/?page=market&market_experiment_report=${'f'.repeat(64)}&market_experiment_start=2026-01-01T00%3A00%3A00Z&market_experiment_end=2026-01-02T00%3A00%3A00Z&account=old&accounts_context=stale`,
  );
  Object.defineProperty(window, 'scrollY', { configurable: true, value: 2400 });
  // The saved market position requires an actually scrollable document; jsdom
  // has no layout and otherwise reports zero even after the market is ready.
  Object.defineProperty(document.documentElement, 'scrollHeight', {
    configurable: true,
    value: 6000,
  });
  vi.stubGlobal('requestAnimationFrame', (fn: FrameRequestCallback) => {
    fn(0);
    return 1;
  });
  vi.spyOn(window, 'scrollTo').mockImplementation((options: ScrollToOptions | number) => {
    if (typeof options === 'object')
      Object.defineProperty(window, 'scrollY', { configurable: true, value: options.top ?? 0 });
  });
});
afterEach(() => {
  if (heightDescriptor)
    Object.defineProperty(document.documentElement, 'scrollHeight', heightDescriptor);
  else Reflect.deleteProperty(document.documentElement, 'scrollHeight');
});

describe('App account navigation and return scroll', () => {
  it('pushes an exact clean account destination from the verified callback and restores market position', async () => {
    mount();
    fireEvent.click(screen.getByRole('button', { name: '核验后查看账户' }));
    expect(await screen.findByRole('heading', { name: '精确模拟盘测试入口' })).toBeVisible();
    const params = new URLSearchParams(window.location.search);
    expect(params.get('account')).toBe(target.accountId);
    expect(params.get('account_release')).toBe(target.releaseId);
    expect(params.get('account_instrument')).toBe(target.instrumentId);
    expect(params.get('accounts_context')).toBeNull();
    expect(params.get('market_experiment_report')).toBe('f'.repeat(64));
    expect(window.history.state.laicaiPageScroll.market).toBe(2400);
    expect(window.scrollTo).toHaveBeenLastCalledWith({ top: 0, behavior: 'instant' });
    fireEvent.click(screen.getByRole('button', { name: '返回市场测试入口' }));
    expect(new URLSearchParams(window.location.search).get('page')).toBe('market');
    expect(new URLSearchParams(window.location.search).has('account_from')).toBe(false);
    await waitFor(() =>
      expect(window.scrollTo).toHaveBeenLastCalledWith({ top: 2400, behavior: 'instant' }),
    );
  });

  it('retains market return position after an account-page reload', async () => {
    const view = mount();
    fireEvent.click(screen.getByRole('button', { name: '核验后查看账户' }));
    view.unmount();
    Object.defineProperty(window, 'scrollY', { configurable: true, value: 700 });
    mount();
    await screen.findByRole('heading', { name: '精确模拟盘测试入口' });
    fireEvent.click(screen.getByRole('button', { name: '返回市场测试入口' }));
    await waitFor(() =>
      expect(window.scrollTo).toHaveBeenLastCalledWith({ top: 2400, behavior: 'instant' }),
    );
    expect(new URLSearchParams(window.location.search).get('market_experiment_report')).toBe(
      'f'.repeat(64),
    );
  });
});
