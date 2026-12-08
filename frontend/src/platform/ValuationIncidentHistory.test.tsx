import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { IncidentHistory } from './IncidentHistory';
import { json, page } from './incident-api.test-support';
import { valuationIncident, valuationTimeline } from './valuation-incident.test-support';

const originalFetch = globalThis.fetch;
const clients: QueryClient[] = [];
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

describe('same-page sealed valuation observations', () => {
  it('shows a sealed-check recovery without inventing report numbers, current value correctness or trading authority', async () => {
    const row = valuationIncident();
    const fetch = setup(() => json(page([row])));
    expect(fetch).not.toHaveBeenCalled();
    const region = await open();
    expect(within(region).getByText('后续检查已就绪，已核对完整报告封存依据')).toBeVisible();
    fireEvent.click(within(region).getByText('查看当时快照与知悉依据'));
    expect(
      within(region).getByText(/仅核对报告哈希与前缀锚点，不表示数值已重演、当前净值正确/),
    ).toBeVisible();
    expect(within(region).getByText(/r9 \/ r7；报告前缀不一定是检查时的最新版本/)).toBeVisible();
    expect(within(region).getByText(row.snapshot.valuation!.report!.report_id)).toBeVisible();
    expect(within(region).getByText(row.snapshot.valuation!.report!.last_fact_id!)).toBeVisible();
    expect(
      region.querySelector('time[datetime="2026-10-16T07:40:00.000001Z"]'),
    ).toBeInTheDocument();
    expect(region.querySelector('a')).toBeNull();
    expect(within(region).queryByText('现金', { exact: true })).not.toBeInTheDocument();
    expect(
      fetch.mock.calls.every(([, init]) => init?.method === 'GET' && init.body === undefined),
    ).toBe(true);
  });
  it('shows only safe unverified fields and does not manufacture a source clock, revision or report', async () => {
    const row = valuationIncident('unverified');
    setup(() => json(page([row])));
    const region = await open();
    expect(within(region).getByText('后续候选未通过核验，未证明恢复')).toBeVisible();
    fireEvent.click(within(region).getByText('查看当时快照与知悉依据'));
    expect(
      within(region).getByText(
        '后续候选未通过核验，未证明恢复；未公开不可信来源时点、版本或报告。',
      ),
    ).toBeVisible();
    expect(within(region).getByText(row.snapshot.valuation!.record_fingerprint)).toBeVisible();
    expect(within(region).queryByText('封存报告', { exact: true })).not.toBeInTheDocument();
    expect(within(region).queryByText('后续来源检查', { exact: true })).not.toBeInTheDocument();
    expect(
      within(region).queryByText('检查版本 / 报告前缀', { exact: true }),
    ).not.toBeInTheDocument();
  });
  it('labels benchmark report revisions as the independent side without exposing a private account ID', async () => {
    const row = valuationIncident();
    row.snapshot.valuation!.account_role = 'benchmark';
    setup(() => json(page([row])));
    const region = await open();
    fireEvent.click(within(region).getByText('查看当时快照与知悉依据'));
    expect(
      within(region).getByText(/独立基准侧 · CNY；版本属于独立基准侧，不是可见策略账户版本/),
    ).toBeVisible();
    expect(within(region).getByText(row.snapshot.valuation!.object_id)).toBeVisible();
    expect(region.querySelector('a')).toBeNull();
  });
  it('renders copied valuation evidence in the timeline without treating notReported or an ACK as a new positive check', async () => {
    const timeline = valuationTimeline('verified', 'not_reported');
    const fetch = setup((url) =>
      json(url.pathname.endsWith('/events') ? timeline : page([timeline.items[0].record])),
    );
    const region = await open();
    expect(within(region).getByText('本次未再报告，未证明恢复')).toBeVisible();
    fireEvent.click(within(region).getByRole('button', { name: '查看此记录的变化历史' }));
    const history = within(region).getByRole('region', { name: '此记录的变化历史' });
    await within(history).findByText('v3 · 本次未再报告（未证明恢复）');
    const observed = within(history).getByText('v2 · 来源观测').closest('li')!;
    fireEvent.click(within(observed).getByText('展开此事件的当时依据'));
    expect(
      within(observed).getByText(timeline.items[1].record.snapshot.valuation!.report!.report_id),
    ).toBeVisible();
    expect(within(observed).getByText(/这仍是当时观测，不代表当前状态/)).toBeVisible();
    expect(within(history).queryByRole('button', { name: '确认已知悉' })).not.toBeInTheDocument();
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(fetch.mock.calls.every(([, init]) => init?.method === 'GET')).toBe(true);
  });
  it.each([403, 404, 'invalid200'] as const)(
    'withdraws new report references on %s and does not revive them on a 503',
    async (refusal) => {
      let phase: 'verified' | 'refused' | 'unavailable' = 'verified';
      const row = valuationIncident();
      setup(() =>
        phase === 'verified'
          ? json(page([row]))
          : phase === 'unavailable'
            ? new Response(null, { status: 503 })
            : refusal === 'invalid200'
              ? json(page([{ ...row, snapshot: { ...row.snapshot, payload: 'PRIVATE' } } as never]))
              : new Response(refusal === 403 ? '<html>PRIVATE</html>' : null, { status: refusal }),
      );
      const region = await open();
      fireEvent.click(within(region).getByText('查看当时快照与知悉依据'));
      expect(within(region).getByText(row.snapshot.valuation!.report!.report_id)).toBeVisible();
      phase = 'refused';
      fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
      await within(region).findByRole('alert');
      expect(region.querySelectorAll('.incident-record')).toHaveLength(0);
      phase = 'unavailable';
      fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
      await waitFor(() =>
        expect(within(region).getByRole('alert')).toHaveTextContent('暂时无法更新异常记录'),
      );
      expect(
        within(region).queryByText(row.snapshot.valuation!.report!.report_id),
      ).not.toBeInTheDocument();
      expect(region).not.toHaveTextContent('PRIVATE');
      expect(region.querySelectorAll('.incident-record')).toHaveLength(0);
    },
  );
});
