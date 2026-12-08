import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { IncidentHistory } from './IncidentHistory';
import { json, page } from './incident-api.test-support';
import {
  financialCheckIncident,
  financialCheckTimeline,
  type FinancialCheckKind,
} from './financial-checks.test-support';

const originalFetch = globalThis.fetch,
  clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
});
function setup(handler: (url: URL, init: RequestInit) => Response | Promise<Response>) {
  const fetch = vi.fn((input: RequestInfo | URL, init: RequestInit = {}) =>
    handler(new URL(String(input), 'http://localhost'), init),
  );
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  render(
    <QueryClientProvider client={client}>
      <IncidentHistory scope="fixture" />
    </QueryClientProvider>,
  );
  return fetch;
}
async function open() {
  fireEvent.click(screen.getByRole('button', { name: '异常记录与知悉' }));
  const region = screen.getByRole('region', { name: '异常记录与知悉' });
  await within(region).findByText('已显示 1 / 1 条 · 后续变化请刷新');
  return region;
}
const kinds: FinancialCheckKind[] = ['corporate_action', 'account_comparison'];
describe.each(kinds)('%s original evidence stays on the same page', (kind) => {
  it('shows the sealed-check meaning and its limits, not completed phases, credited dividends or replayed returns', async () => {
    const row = financialCheckIncident(kind),
      fetch = setup(() => json(page([row])));
    expect(fetch).not.toHaveBeenCalled();
    const region = await open();
    expect(
      within(region).getByText(
        kind === 'corporate_action'
          ? '后续检查已就绪，行动证据封存引用已核对'
          : '该次比较检查已就绪，封存哈希与当时双方头已核对',
      ),
    ).toBeVisible();
    fireEvent.click(within(region).getByText('查看当时快照与知悉依据'));
    expect(within(region).getByText(/这是当时检查依据，不代表当前状态或交易许可/)).toBeVisible();
    if (kind === 'corporate_action') {
      expect(within(region).getByText(/不表示阶段全完成、分红到账或现金已核验/)).toBeVisible();
      expect(within(region).getByText(row.snapshot.corporate!.receipt!.receipt_id)).toBeVisible();
      const source = within(region).getByText('来源记录时点').closest('div')!;
      expect(source).toHaveTextContent('不是平台入库或封存时刻');
      expect(source.querySelector('time')?.dateTime).toBe(
        row.snapshot.corporate!.receipt!.recorded_at,
      );
    } else {
      expect(
        within(region).getByText(/未核对每点最新选择、行情原引用、行动连续性或收益数学/),
      ).toBeVisible();
      expect(within(region).getByText('r9 · 全局估值水位 20')).toBeVisible();
      expect(within(region).getByText('r7 · 全局估值水位 24')).toBeVisible();
      expect(within(region).getByText(row.snapshot.comparison!.report!.report_id)).toBeVisible();
    }
    expect(region.querySelector('a')).toBeNull();
    expect(
      fetch.mock.calls.every(([, init]) => init?.method === 'GET' && init.body === undefined),
    ).toBe(true);
    expect(within(region).queryByText('现金', { exact: true })).not.toBeInTheDocument();
  });
  it('never shows rejected report/source/revision fields for an unverified candidate', async () => {
    const row = financialCheckIncident(kind, 'unverified');
    setup(() => json(page([row])));
    const region = await open();
    expect(within(region).getByText('后续候选未通过核验，未证明恢复')).toBeVisible();
    fireEvent.click(within(region).getByText('查看当时快照与知悉依据'));
    expect(within(region).getByText(/未公开不可信来源时点、版本、行动证据或报告/)).toBeVisible();
    for (const text of [
      '后续来源检查',
      '实际侧已检查版本',
      '行动证据封存引用',
      '策略侧检查头',
      '基准侧检查头',
      '封存比较报告',
    ])
      expect(within(region).queryByText(text, { exact: true })).not.toBeInTheDocument();
  });
  it('preserves copied positive evidence in history without calling a later notReported event another recovery', async () => {
    const timeline = financialCheckTimeline(kind, 'verified', 'not_reported');
    const fetch = setup((url) =>
      json(url.pathname.endsWith('/events') ? timeline : page([timeline.items[0].record])),
    );
    const region = await open();
    expect(within(region).getByText('本次未再报告，未证明恢复')).toBeVisible();
    fireEvent.click(within(region).getByRole('button', { name: '查看此记录的变化历史' }));
    const events = within(region).getByRole('region', { name: '此记录的变化历史' });
    await within(events).findByText('v3 · 本次未再报告（未证明恢复）');
    const observed = within(events).getByText('v2 · 来源观测').closest('li')!;
    fireEvent.click(within(observed).getByText('展开此事件的当时依据'));
    expect(within(observed).getByText(/这是当时检查依据，不代表当前状态或交易许可/)).toBeVisible();
    expect(within(events).queryByRole('button', { name: '确认已知悉' })).not.toBeInTheDocument();
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(fetch.mock.calls.every(([, init]) => init?.method === 'GET')).toBe(true);
  });
  it.each([403, 404, 'invalid200'] as const)(
    'withdraws sealed references after %s without reviving them on a later 503',
    async (refusal) => {
      let phase: 'verified' | 'refused' | 'unavailable' = 'verified';
      const row = financialCheckIncident(kind);
      setup(() => {
        if (phase === 'verified') return json(page([row]));
        if (phase === 'unavailable') return new Response(null, { status: 503 });
        if (refusal === 'invalid200') {
          const value = structuredClone(row);
          Object.assign(value.snapshot, { task: null, private: 'PRIVATE' });
          return json(page([value]));
        }
        return new Response(refusal === 403 ? '<html>PRIVATE</html>' : null, { status: refusal });
      });
      const region = await open();
      fireEvent.click(within(region).getByText('查看当时快照与知悉依据'));
      const reference =
        row.snapshot.corporate?.receipt?.receipt_id ?? row.snapshot.comparison!.report!.report_id;
      expect(within(region).getByText(reference)).toBeVisible();
      phase = 'refused';
      fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
      await within(region).findByRole('alert');
      expect(region.querySelectorAll('.incident-record')).toHaveLength(0);
      phase = 'unavailable';
      fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
      await waitFor(() =>
        expect(within(region).getByRole('alert')).toHaveTextContent('暂时无法更新异常记录'),
      );
      expect(within(region).queryByText(reference)).not.toBeInTheDocument();
      expect(region).not.toHaveTextContent('PRIVATE');
    },
  );
});
it('labels corporate benchmark evidence as its actual independent side, not the visible owner revision', async () => {
  const row = financialCheckIncident('corporate_action');
  row.snapshot.corporate!.account_role = 'benchmark';
  setup(() => json(page([row])));
  const region = await open();
  fireEvent.click(within(region).getByText('查看当时快照与知悉依据'));
  expect(
    within(region).getByText(/独立基准侧 · CNY；版本属于独立基准侧，不是可见策略账户版本/),
  ).toBeVisible();
});
