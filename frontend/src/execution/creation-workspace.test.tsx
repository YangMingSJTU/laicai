import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { SimulationWorkspace } from './SimulationWorkspace';
import { accountFixture, accountService } from './accounts.test-support';
import { accountTargetUrl } from './account-links';
import { creationFixture, creationResponse } from './creation.test-support';
import type { CreationCommand } from './creation-api';

afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState({}, '', '/');
});

it('retains an unknown creation owner while existing account controls, focus and viewer scope change', async () => {
  const f = creationFixture();
  const first = accountFixture('10000000-0000-4000-8000-000000000001');
  first.release_id = first.strategy_release.id = '20000000-0000-4000-8000-000000000001';
  const second = accountFixture('10000000-0000-4000-8000-000000000002');
  second.name = '另一个正常账户';
  const accounts = accountService([first, second]);
  let command: CreationCommand | null = null;
  const lookups: URL[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), window.location.href);
      if (url.pathname === '/api/v1/strategies/drafts')
        return Promise.resolve(creationResponse({ items: [f.draft] }));
      if (url.pathname === '/api/v1/strategies/releases')
        return Promise.resolve(creationResponse({ items: [f.release] }));
      if (url.pathname === '/api/v1/simulations/creation-check')
        return Promise.resolve(creationResponse(f.check));
      if (url.pathname === '/api/v1/simulations' && init?.method === 'POST') {
        command = JSON.parse(String(init.body));
        return Promise.resolve(creationResponse({}, 503));
      }
      if (url.pathname.startsWith('/api/v1/simulations/creation-commands/')) {
        lookups.push(url);
        return Promise.resolve(
          creationResponse({
            contract: 'simulation-creation-command/v1',
            idempotency_key: command?.idempotency_key,
            scope: f.request.scope,
            release_id: f.release.id,
            status: 'not_found',
            request: null,
            result: null,
          }),
        );
      }
      return accounts.fetch(input, init);
    }),
  );
  window.history.replaceState(
    {},
    '',
    accountTargetUrl({
      accountId: first.id,
      releaseId: first.release_id,
      instrumentId: first.instrument_id,
      scope: 'fixture',
      includeArchived: false,
    }),
  );
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <SimulationWorkspace onBack={() => {}} />
    </QueryClientProvider>,
  );
  await screen.findByRole('heading', { name: first.name });
  fireEvent.click(screen.getByRole('button', { name: '配置新实验' }));
  await screen.findByRole('option', { name: f.draft.config.name });
  fireEvent.change(screen.getByLabelText('选择策略'), { target: { value: f.draft.id } });
  await screen.findByRole('option', { name: new RegExp(`^v${f.release.version}`) });
  fireEvent.change(screen.getByLabelText('冻结发布版本'), { target: { value: f.release.id } });
  fireEvent.change(screen.getByLabelText('实验名称'), { target: { value: f.request.name } });
  fireEvent.change(screen.getByLabelText('初始资金'), {
    target: { value: f.request.initial_cash },
  });
  fireEvent.click(screen.getByRole('button', { name: '检查创建条件' }));
  await screen.findByText('本次条件通过，尚未创建');
  fireEvent.click(
    within(screen.getByRole('region', { name: '新建模拟实验' })).getByRole('checkbox'),
  );
  fireEvent.click(screen.getByRole('button', { name: '确认创建实验' }));
  await screen.findByText('创建结果待确认');
  const input = screen.getByLabelText('实验名称');
  const original = structuredClone(command as CreationCommand | null);
  expect(screen.getByRole('button', { name: '暂停账户' })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: '暂停账户' }));
  fireEvent.click(screen.getByRole('button', { name: '确认操作' }));
  await screen.findByText('已暂停');
  await waitFor(() => expect(screen.getByLabelText('查看账户')).toBeEnabled());
  fireEvent.change(screen.getByLabelText('查看账户'), { target: { value: second.id } });
  await screen.findByRole('heading', { name: second.name });
  expect(new URLSearchParams(window.location.search).has('account_from')).toBe(false);
  expect(screen.getByLabelText('实验名称')).toBe(input);
  act(() => {
    window.history.replaceState({}, '', '/?page=simulation');
    window.dispatchEvent(new PopStateEvent('popstate'));
  });
  await screen.findByText('尚无实验账户');
  expect(screen.getByLabelText('实验名称')).toBe(input);
  expect(screen.getByText('TEST 隔离实验 · 合成来源，不是真实行情或收益。')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '核对本次创建结果' }));
  await screen.findByText(/尚未查到已确认结果/);
  expect(lookups).toHaveLength(1);
  expect(lookups[0].searchParams.get('scope')).toBe('fixture');
  expect(lookups[0].pathname).toContain(original!.idempotency_key);
  expect(command).toEqual(original);
  expect(input).toHaveValue(f.request.name);
});
