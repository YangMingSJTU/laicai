import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { BacktestPanel } from './BacktestPanel';
import { createBacktestTestService } from './backtest.test-support';
import { datasetPreparationFixture, preparationResponse } from './dataset-preparation.test-support';

vi.mock('./BacktestChart', () => ({ default: () => <div role="img" aria-label="历史回测净值" /> }));
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.unstubAllGlobals();
});
function setup(count = 0) {
  const f = datasetPreparationFixture(),
    service = createBacktestTestService(false, false);
  service.release.id = f.release.id;
  service.release.config.instrument_ids = [...f.release.config.instrument_ids];
  service.release.config.timing.delay_minutes = 180;
  service.run.release_id = f.release.id;
  service.run.instrument_id = 'XSHG:510300';
  service.run.data_mode = 'real';
  service.state.datasets = Array.from({ length: count }, (_, index) => ({
    ...structuredClone(service.dataset),
    id: index.toString(16).padStart(64, '0'),
    instrument_id: 'XSHG:510300',
    decision_delay_minutes: 180,
  }));
  const reads: string[] = [],
    posts: unknown[] = [];
  let response: () => Promise<Response> = async () => preparationResponse(f.registration);
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://localhost');
      if (url.pathname.endsWith('/dataset-preparation')) {
        reads.push(url.search);
        return preparationResponse(f.ready);
      }
      if (url.pathname.endsWith('/reviewed-registration')) {
        posts.push(JSON.parse(String(init?.body)));
        return response();
      }
      return service.fetch(input, init);
    }),
  );
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  clients.push(client);
  render(
    <QueryClientProvider client={client}>
      <BacktestPanel releases={[service.release]} />
    </QueryClientProvider>,
  );
  return {
    ...service,
    f,
    client,
    reads,
    posts,
    registrationResponse: (value: () => Promise<Response>) => {
      response = value;
    },
  };
}
async function register() {
  fireEvent.click(screen.getByRole('button', { name: '预览本地封存数据' }));
  await screen.findByRole('button', { name: '登记这份数据集' });
  fireEvent.click(screen.getByLabelText('我确认仅按这份固定范围登记，不会开始回测。'));
  fireEvent.click(screen.getByRole('button', { name: '登记这份数据集' }));
  await screen.findByText(/数据集登记已确认并选中/);
}
describe('preparation and original historical run command boundary', () => {
  it.each([0, 100])(
    'selects exactly the acknowledgement even outside a directory of %s rows and requires a separate run confirmation',
    async (count) => {
      const service = setup(count);
      await screen.findByText('此版本还没有历史回测任务。');
      expect(service.reads).toHaveLength(0);
      expect(service.posts).toHaveLength(0);
      expect(service.calls).toHaveLength(2);
      await register();
      const selection = await screen.findByLabelText('回测数据集');
      expect(selection).toHaveValue(service.f.registration.dataset.id);
      expect(
        service.state.datasets.some((dataset) => dataset.id === service.f.registration.dataset.id),
      ).toBe(false);
      expect(service.calls.filter((call) => call.path.endsWith('/datasets'))).toHaveLength(1);
      expect(service.posts).toEqual([service.f.request]);
      expect(service.state.writes).toBe(0);
      const create = screen.getByRole('button', { name: '创建历史回测' });
      expect(create).toBeDisabled();
      fireEvent.change(screen.getByLabelText('回测初始资金'), { target: { value: '12345.67' } });
      fireEvent.click(screen.getByLabelText('我理解这是历史回测，不是前瞻模拟或真实交易。'));
      fireEvent.click(create);
      await waitFor(() => expect(service.state.writes).toBe(1));
      expect(service.calls.find((call) => call.method === 'POST')?.body).toMatchObject({
        dataset_id: service.f.registration.dataset.id,
        release_id: service.f.release.id,
        initial_cash: '12345.67',
      });
      expect(service.posts).toHaveLength(1);
    },
  );
  it('an explicit dataset which disappears cannot silently become a different first row', async () => {
    const service = setup(2);
    const select = await screen.findByLabelText('回测数据集');
    const explicit = service.state.datasets[1].id;
    fireEvent.change(select, { target: { value: explicit } });
    fireEvent.click(screen.getByLabelText('我理解这是历史回测，不是前瞻模拟或真实交易。'));
    service.state.datasets = [service.state.datasets[0]];
    await act(async () => {
      await service.client.invalidateQueries({ queryKey: ['historical-backtest', 'datasets'] });
    });
    await waitFor(() => expect(select).toHaveValue(''));
    expect(
      screen.getByRole('option', { name: '原数据集暂不可读取，请重新选择' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '创建历史回测' })).toBeDisabled();
    expect(service.state.writes).toBe(0);
    expect(service.posts).toHaveLength(0);
  });
  it('an unknown registration blocks original create and cancellation controls until the original tuple is confirmed', async () => {
    const service = setup(1);
    service.registrationResponse(async () => {
      throw new TypeError('LOST');
    });
    await screen.findByRole('button', { name: '创建历史回测' });
    fireEvent.click(screen.getByRole('button', { name: '预览本地封存数据' }));
    await screen.findByRole('button', { name: '登记这份数据集' });
    fireEvent.click(screen.getByLabelText('我确认仅按这份固定范围登记，不会开始回测。'));
    fireEvent.click(screen.getByRole('button', { name: '登记这份数据集' }));
    await screen.findByRole('button', { name: '重试同一登记请求' });
    expect(screen.getByRole('button', { name: '创建历史回测' })).toBeDisabled();
    expect(screen.getByLabelText('回测数据集')).toBeDisabled();
    expect(screen.getByLabelText('回测初始资金')).toBeDisabled();
    expect(service.state.writes).toBe(0);
    service.registrationResponse(async () => preparationResponse(service.f.registration));
    fireEvent.click(screen.getByRole('button', { name: '重试同一登记请求' }));
    await screen.findByText(/数据集登记已确认并选中/);
    expect(screen.getByLabelText('回测数据集')).toBeEnabled();
    expect(screen.getByRole('button', { name: '创建历史回测' })).toBeDisabled();
    expect(service.posts).toEqual([service.f.request, service.f.request]);
  });
});
