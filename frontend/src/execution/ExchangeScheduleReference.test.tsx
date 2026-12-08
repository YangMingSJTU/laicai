import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '../market/api.test-support';
import { ExchangeScheduleReference } from './ExchangeScheduleReference';
import { SourceInventory } from './SourceInventory';
import { sourceInventoryFixture } from './source-inventory.test-support';
import { deferredResponse } from './readiness.test-support';
import {
  exchangeSessionReferenceFixture,
  SESSION_REFERENCE_ETF,
  SESSION_REFERENCE_STOCK,
} from './exchange-session-reference.test-support';

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
const expand = async () => userEvent.click(screen.getByText('查看交易所常规时段参考'));

describe('explicit same-page exchange schedule reference', () => {
  it('does not read until its own disclosure opens and keeps all restrictions visible', async () => {
    const fetch = vi.fn().mockResolvedValue(jsonResponse(exchangeSessionReferenceFixture()));
    vi.stubGlobal('fetch', fetch);
    render(<ExchangeScheduleReference instrument={SESSION_REFERENCE_ETF} />);
    expect(fetch).not.toHaveBeenCalled();
    await expand();
    expect(await screen.findByText('上交所常规竞价时段')).toBeVisible();
    expect(screen.getByText('09:15–09:25')).toBeVisible();
    expect(screen.getByText('14:57–15:00')).toBeVisible();
    expect(screen.getByText(/不是实际开盘记录/)).toBeVisible();
    expect(screen.getByText(/不表示全年均使用7月6日起的规则/)).toBeVisible();
    expect(screen.queryByRole('button', { name: /启用|开户|采集/ })).not.toBeInTheDocument();
    await userEvent.click(screen.getByText('查看4份官方原件与记录'));
    expect(screen.getAllByRole('link')).toHaveLength(4);
    expect(screen.getByText('本次参考登记')).toBeVisible();
    expect(screen.getByText('a'.repeat(64))).toBeVisible();
    expect(screen.getAllByText(/SHA-256/)).toHaveLength(4);
    for (const link of screen.getAllByRole('link')) {
      expect(link).toHaveAttribute('target', '_blank');
      expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    }
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });

  it('shows a missing-record explanation rather than inferred times or zero coverage', async () => {
    const value = exchangeSessionReferenceFixture();
    value.reference = null;
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(value)));
    render(<ExchangeScheduleReference instrument={SESSION_REFERENCE_ETF} />);
    await expand();
    expect(await screen.findByText(/尚未保存已核验的官方时段参考/)).toBeVisible();
    expect(screen.queryByText('09:15–09:25')).not.toBeInTheDocument();
    expect(screen.queryByText(/0 日/)).not.toBeInTheDocument();
  });

  it.each([403, 404, 503, 'invalid'] as const)(
    'removes old content during reread and after %s',
    async (outcome) => {
      const gate = deferredResponse();
      const fetch = vi
        .fn()
        .mockResolvedValueOnce(jsonResponse(exchangeSessionReferenceFixture()))
        .mockReturnValueOnce(gate.promise);
      vi.stubGlobal('fetch', fetch);
      render(<ExchangeScheduleReference instrument={SESSION_REFERENCE_ETF} />);
      await expand();
      await screen.findByText('上交所常规竞价时段');
      await userEvent.click(screen.getByRole('button', { name: '重新读取时段参考' }));
      expect(screen.getByRole('status')).toHaveTextContent('正在读取');
      expect(screen.queryByText('09:15–09:25')).not.toBeInTheDocument();
      const value = exchangeSessionReferenceFixture(SESSION_REFERENCE_STOCK);
      await act(async () =>
        gate.resolve(
          outcome === 'invalid'
            ? jsonResponse(value)
            : new Response('secret-diagnostics', { status: outcome }),
        ),
      );
      expect(await screen.findByRole('alert')).toBeVisible();
      expect(screen.queryByText('09:15–09:25')).not.toBeInTheDocument();
      expect(screen.queryByText(/secret-diagnostics/)).not.toBeInTheDocument();
      expect(fetch).toHaveBeenCalledTimes(2);
    },
  );

  it('closing aborts only this read and reopening makes one fresh read without reviving late content', async () => {
    const gate = deferredResponse();
    const calls: RequestInit[] = [];
    const fetch = vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
      calls.push(init!);
      return calls.length === 1
        ? gate.promise
        : Promise.resolve(jsonResponse({ ...exchangeSessionReferenceFixture(), reference: null }));
    });
    vi.stubGlobal('fetch', fetch);
    render(<ExchangeScheduleReference instrument={SESSION_REFERENCE_ETF} />);
    await expand();
    await screen.findByRole('status');
    await expand();
    await waitFor(() => expect(calls[0].signal?.aborted).toBe(true));
    await expand();
    expect(await screen.findByText(/尚未保存已核验/)).toBeVisible();
    await act(async () => gate.resolve(jsonResponse(exchangeSessionReferenceFixture())));
    expect(screen.queryByText('09:15–09:25')).not.toBeInTheDocument();
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(calls[1].signal?.aborted).toBe(false);
  });

  it('unmount and instrument replacement abort old reads and require fresh explicit expansion', async () => {
    const gate = deferredResponse();
    let signal: AbortSignal | undefined;
    const fetch = vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
      signal = init?.signal ?? undefined;
      return gate.promise;
    });
    vi.stubGlobal('fetch', fetch);
    const view = render(<ExchangeScheduleReference instrument={SESSION_REFERENCE_ETF} />);
    await expand();
    await screen.findByRole('status');
    view.rerender(<ExchangeScheduleReference instrument={SESSION_REFERENCE_STOCK} />);
    expect(signal?.aborted).toBe(true);
    expect(fetch).toHaveBeenCalledTimes(1);
    await act(async () => gate.resolve(jsonResponse(exchangeSessionReferenceFixture())));
    expect(screen.queryByText('09:15–09:25')).not.toBeInTheDocument();
    view.unmount();
  });

  it('hides the reference for unsupported or fixture identities without reading', () => {
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    const view = render(
      <ExchangeScheduleReference
        instrument={{ ...SESSION_REFERENCE_ETF, verification_status: 'fixture' }}
      />,
    );
    expect(screen.queryByText('查看交易所常规时段参考')).not.toBeInTheDocument();
    view.rerender(
      <ExchangeScheduleReference instrument={{ ...SESSION_REFERENCE_STOCK, venue: 'XTEST' }} />,
    );
    expect(screen.queryByText('查看交易所常规时段参考')).not.toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });

  it('does not reread for an equivalent instrument object or ambient focus changes', async () => {
    const fetch = vi.fn().mockResolvedValue(jsonResponse(exchangeSessionReferenceFixture()));
    vi.stubGlobal('fetch', fetch);
    const view = render(<ExchangeScheduleReference instrument={SESSION_REFERENCE_ETF} />);
    await expand();
    await screen.findByText('上交所常规竞价时段');
    view.rerender(<ExchangeScheduleReference instrument={{ ...SESSION_REFERENCE_ETF }} />);
    await act(async () => {
      window.dispatchEvent(new Event('focus'));
      window.dispatchEvent(new Event('online'));
    });
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(screen.getByText('09:15–09:25')).toBeVisible();
  });

  it('fits inside source details without changing the original five items or issuing an eager GET', async () => {
    const inventory = sourceInventoryFixture(SESSION_REFERENCE_ETF);
    const gate = deferredResponse();
    let referenceSignal: AbortSignal | undefined;
    const fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).startsWith('/api/v1/simulations/sources?'))
        return Promise.resolve(jsonResponse(inventory));
      if (String(input).startsWith('/api/v1/simulations/session-reference?')) {
        referenceSignal = init?.signal ?? undefined;
        return gate.promise;
      }
      throw new Error('unexpected request');
    });
    vi.stubGlobal('fetch', fetch);
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <SourceInventory instrument={SESSION_REFERENCE_ETF} />
      </QueryClientProvider>,
    );
    await screen.findByText('日线行情 183 条 · 交易日历 242 条');
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(screen.queryByText('查看交易所常规时段参考')).not.toBeInTheDocument();
    await userEvent.click(screen.getByText('展开来源库存明细'));
    expect(await screen.findByText('查看交易所常规时段参考')).toBeVisible();
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(
      within(screen.getByRole('region', { name: '已存来源与模拟缺项' })).getAllByRole('region'),
    ).toHaveLength(5);
    await expand();
    await screen.findByRole('status');
    await userEvent.click(screen.getByText('展开来源库存明细'));
    await waitFor(() => expect(referenceSignal?.aborted).toBe(true));
    await act(async () => gate.resolve(jsonResponse(exchangeSessionReferenceFixture())));
    await userEvent.click(screen.getByText('展开来源库存明细'));
    expect(await screen.findByText('查看交易所常规时段参考')).toBeVisible();
    expect(screen.queryByText('09:15–09:25')).not.toBeInTheDocument();
    expect(fetch).toHaveBeenCalledTimes(2);
  });
});
