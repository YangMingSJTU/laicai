import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { publicMonitorConfig } from '../public-monitor/config';
import type { Opportunities } from './contract';
import { OpportunityHome } from './OpportunityHome';
import { chartBinding, chartFixture } from './charts.test-support';

const current = vi.hoisted(() => ({
  snapshot: undefined as Opportunities | undefined,
  visible: true,
}));
vi.mock('./use-opportunities', async (original) => ({
  ...(await original<typeof import('./use-opportunities')>()),
  useOpportunities: () => ({
    data: current.snapshot,
    pending: false,
    error: false,
    visible: current.visible,
    expired: false,
    refresh: () => undefined,
  }),
}));
vi.mock('../local-ai/storage', () => ({
  listFavorites: async () => [],
  subscribeFavorites: () => () => {},
}));
vi.mock('./OpportunityPriceChart', () => ({
  default: ({ chart }: { chart: { name: string } }) => (
    <div role="img" aria-label={`TEST走势图 ${chart.name}`} />
  ),
}));

const config = publicMonitorConfig({
  VITE_LAICAI_PUBLIC_API_ORIGIN: 'https://test-chart.tailfixture.ts.net',
  VITE_LAICAI_PUBLIC_API_HOST: 'test-chart.tailfixture.ts.net',
});
const response = (value: unknown) =>
  new Response(JSON.stringify(value), {
    headers: { 'content-type': 'application/json', 'cache-control': 'no-store' },
  });
function snapshot(revision = 0): Opportunities {
  const binding = chartBinding();
  if (revision) {
    binding.analysis.id = 'f'.repeat(64);
    binding.analysis.input_hash = 'e'.repeat(64);
    binding.candidates[0].id = 'd'.repeat(64);
    binding.candidates[0].name = 'TEST新版本';
  }
  return {
    contract: 'opportunities/v1',
    checked_at: '2026-12-08T01:00:00Z',
    status: 'ready',
    reason_code: null,
    ...binding,
  };
}
function nextCharts() {
  const charts = chartFixture();
  const next = snapshot(1);
  return {
    ...charts,
    analysis_id: next.analysis!.id,
    input_hash: next.analysis!.input_hash,
    items: [
      { ...charts.items[0], candidate_id: next.candidates[0].id, name: next.candidates[0].name },
    ],
  };
}
const dialogPrototype = HTMLDialogElement.prototype;
const originalShow = Object.getOwnPropertyDescriptor(dialogPrototype, 'showModal');
const originalClose = Object.getOwnPropertyDescriptor(dialogPrototype, 'close');
beforeEach(() => {
  current.snapshot = snapshot();
  current.visible = true;
  for (const [name, open] of [
    ['showModal', true],
    ['close', false],
  ] as const) {
    Object.defineProperty(dialogPrototype, name, {
      configurable: true,
      value: function (this: HTMLDialogElement) {
        this.toggleAttribute('open', open);
      },
    });
  }
});
afterEach(() => {
  cleanup();
  if (originalShow) Object.defineProperty(dialogPrototype, 'showModal', originalShow);
  else Reflect.deleteProperty(dialogPrototype, 'showModal');
  if (originalClose) Object.defineProperty(dialogPrototype, 'close', originalClose);
  else Reflect.deleteProperty(dialogPrototype, 'close');
  vi.unstubAllGlobals();
});

it('fills an already open exact selection after its first chart request completes', async () => {
  let complete!: (value: Response) => void;
  vi.stubGlobal(
    'fetch',
    vi.fn(
      () =>
        new Promise<Response>((resolve) => {
          complete = resolve;
        }),
    ),
  );
  render(<OpportunityHome config={config} />);
  fireEvent.click(screen.getByRole('button', { name: '走势与依据' }));
  const dialog = within(screen.getByRole('dialog'));
  expect(dialog.getByText(/这份日线走势尚未读取成功/)).toBeInTheDocument();
  await act(async () => complete(response(chartFixture())));
  expect(await dialog.findByRole('img', { name: 'TEST走势图 TEST候选甲' })).toBeInTheDocument();
  expect(dialog.getByText('查看 60 日明细与来源')).toBeInTheDocument();
});

it.each(['403', 'invalid'] as const)(
  'withdraws copied open chart facts on %s without replacing the original stock',
  async (failure) => {
    const fetcher = vi.fn<typeof fetch>(async () => response(chartFixture()));
    vi.stubGlobal('fetch', fetcher);
    const { rerender } = render(<OpportunityHome config={config} />);
    await screen.findByRole('img', { name: /最近60交易日收盘走势/ });
    fireEvent.click(screen.getByRole('button', { name: '走势与依据' }));
    const dialog = within(screen.getByRole('dialog'));
    await dialog.findByRole('img', { name: 'TEST走势图 TEST候选甲' });
    fireEvent.click(dialog.getByText('查看 60 日明细与来源'));
    expect(dialog.getByRole('table')).toBeInTheDocument();
    fetcher.mockImplementation(async () =>
      failure === '403'
        ? new Response('', { status: 403 })
        : response({ ...nextCharts(), input_hash: '0'.repeat(64) }),
    );
    current.snapshot = snapshot(1);
    rerender(<OpportunityHome config={config} />);
    await waitFor(() => expect(dialog.queryByRole('img')).not.toBeInTheDocument());
    expect(dialog.queryByRole('table')).not.toBeInTheDocument();
    expect(dialog.queryByText(/来源：TEST-closed-chart-source/)).not.toBeInTheDocument();
    expect(dialog.getByText(/这份日线走势尚未读取成功/)).toBeInTheDocument();
    expect(dialog.getByRole('heading', { name: /TEST候选甲/ })).toBeInTheDocument();
    expect(dialog.getByText(/首页资料已更新或暂不可用/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '加入观察' })).toBeInTheDocument();
  },
);

it('keeps admitted original historical facts across an ordinary new analysis', async () => {
  const fetcher = vi.fn<typeof fetch>(async () => response(chartFixture()));
  vi.stubGlobal('fetch', fetcher);
  const { rerender } = render(<OpportunityHome config={config} />);
  await screen.findByRole('img', { name: /最近60交易日收盘走势/ });
  fireEvent.click(screen.getByRole('button', { name: '走势与依据' }));
  const dialog = within(screen.getByRole('dialog'));
  await dialog.findByRole('img', { name: 'TEST走势图 TEST候选甲' });
  fetcher.mockImplementation(async () => response(nextCharts()));
  current.snapshot = snapshot(1);
  rerender(<OpportunityHome config={config} />);
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
  await screen.findByRole('img', { name: /TEST新版本最近60交易日收盘走势/ });
  expect(dialog.getByRole('img', { name: 'TEST走势图 TEST候选甲' })).toBeInTheDocument();
  expect(dialog.queryByRole('img', { name: 'TEST走势图 TEST新版本' })).not.toBeInTheDocument();
  expect(dialog.getByText(/首页资料已更新或暂不可用/)).toBeInTheDocument();
  current.visible = false;
  rerender(<OpportunityHome config={config} />);
  expect(dialog.queryByRole('img')).not.toBeInTheDocument();
});

it('does not fill a newer selection with an older cancelled batch', async () => {
  let completeOld!: (value: Response) => void;
  const fetcher = vi.fn<typeof fetch>(
    () =>
      new Promise<Response>((resolve) => {
        completeOld = resolve;
      }),
  );
  vi.stubGlobal('fetch', fetcher);
  const { rerender } = render(<OpportunityHome config={config} />);
  fireEvent.click(screen.getByRole('button', { name: '走势与依据' }));
  fireEvent.click(screen.getByRole('button', { name: '关闭股票详情' }));
  fetcher.mockImplementation(async () => response(nextCharts()));
  current.snapshot = snapshot(1);
  rerender(<OpportunityHome config={config} />);
  fireEvent.click(screen.getByRole('button', { name: '走势与依据' }));
  const dialog = within(screen.getByRole('dialog'));
  await dialog.findByRole('img', { name: 'TEST走势图 TEST新版本' });
  await act(async () => completeOld(response(chartFixture())));
  expect(dialog.getByRole('img', { name: 'TEST走势图 TEST新版本' })).toBeInTheDocument();
  expect(dialog.queryByRole('img', { name: 'TEST走势图 TEST候选甲' })).not.toBeInTheDocument();
});
