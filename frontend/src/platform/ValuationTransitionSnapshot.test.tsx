import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { IncidentHistory } from './IncidentHistory';
import {
  ValuationTransitionFields,
  ValuationTransitionSummary,
} from './ValuationTransitionSnapshot';
import {
  valuationLegacyTimeline,
  valuationTransition,
  valuationTransitionTimeline,
  VALUATION_OWNER,
  VALUATION_SUBJECT,
} from './valuation-transition.test-support';
import { deferred, json, page, receipt } from './incident-api.test-support';
import type { IncidentRow } from './incident-api';

const originalFetch = globalThis.fetch;
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((c) => c.clear());
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
});
function rowView(row: IncidentRow) {
  return render(
    <>
      <ValuationTransitionSummary row={row} />
      <dl>
        <ValuationTransitionFields evidence={row.snapshot.valuation_transition!} />
      </dl>
    </>,
  );
}
function history(handler: (url: URL, init: RequestInit) => Response | Promise<Response>) {
  const fetch = vi.fn((input: RequestInfo | URL, init: RequestInit = {}) =>
    handler(new URL(String(input), 'http://localhost'), init),
  );
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 300_000 } },
  });
  clients.push(client);
  const content = (scope: 'fixture' | 'real') => (
    <QueryClientProvider client={client}>
      <IncidentHistory scope={scope} />
    </QueryClientProvider>
  );
  const view = render(content('fixture'));
  return { ...view, fetch, scope: (scope: 'fixture' | 'real') => view.rerender(content(scope)) };
}
async function open() {
  fireEvent.click(screen.getByRole('button', { name: '异常记录与知悉' }));
  await screen.findByText(/已显示 1 \/ 1 条/);
  return screen.getByRole('region', { name: '异常记录与知悉' });
}
describe('same-page valuation source evidence', () => {
  it('shows a normal dependency wait without a fake fault or financial value', () => {
    rowView(valuationTransition());
    const core = screen.getByLabelText('当时账户估值转换');
    expect(core).toHaveTextContent('价格尚缺');
    expect(core).toHaveTextContent('正常等待估值依据，未记为故障');
    expect(core).not.toHaveTextContent('原故障');
    expect(screen.queryByText('现金', { exact: true })).not.toBeInTheDocument();
    expect(screen.getByText(VALUATION_OWNER)).toBeVisible();
    expect(screen.getByText(/独立基准侧（不公开隐藏账户编号）/)).toBeVisible();
    expect(screen.getByText(VALUATION_SUBJECT).parentElement).toHaveTextContent('不能由所有者反算');
  });
  it('does not fabricate a business check time for an unchecked initial wait', () => {
    rowView(valuationTransition('waiting', 10, { initial: true }));
    expect(screen.getByLabelText('当时账户估值转换')).toHaveTextContent('尚未检查，未记录业务时点');
  });
  it.each(['first', 'changed', 'unchanged'] as const)(
    'labels %s only as reference behavior, not a new report',
    (change) => {
      rowView(
        valuationTransition('ready_verified', 20, { change, revision: 0, reportRevision: 0 }),
      );
      const core = screen.getByLabelText('当时账户估值转换');
      expect(core).toHaveTextContent(
        { first: '首次出现报告引用', changed: '报告引用已变化', unchanged: '沿用原报告引用' }[
          change
        ],
      );
      expect(core).toHaveTextContent('都不证明报告新增');
      expect(screen.getByText('报告水位 / 前缀修订').nextElementSibling).toHaveTextContent(
        '#1 / r0',
      );
      expect(screen.getByText('本次捕获修订').nextElementSibling).toHaveTextContent('r0');
    },
  );
  it('retains old report receipt times and original fault separately from the new check', () => {
    const fault = valuationTransition('fault').snapshot.valuation_transition!.fault!;
    const row = valuationTransition('ready_verified', 20, { change: 'unchanged', fault });
    rowView(row);
    expect(screen.getByLabelText('当时账户估值转换')).toHaveTextContent('原故障');
    expect(screen.getByText('报告原已知 / 封存时点').nextElementSibling).toHaveTextContent(
      '报告可早于原故障，未刷新原时点',
    );
    expect(document.querySelector('time[datetime="2026-10-16T07:01:10Z"]')).toBeInTheDocument();
    expect(document.querySelector('time[datetime="2026-10-16T07:02:00Z"]')).toBeInTheDocument();
  });
  it('preserves legacy_check without claiming it was the original fault', () => {
    const row = valuationLegacyTimeline('verified', true).items[0].record;
    rowView(row);
    const core = screen.getByLabelText('当时账户估值转换');
    expect(core).toHaveTextContent('保留原检查引用，不据此虚构原故障');
    expect(screen.getByText('原检查引用（不是原故障）')).toBeVisible();
    expect(screen.queryByText('原故障引用')).not.toBeInTheDocument();
  });
  it('withdraws report anchors on unverified results', () => {
    rowView(valuationTransition('ready_unverified', 20));
    expect(screen.getByLabelText('当时账户估值转换')).toHaveTextContent('报告依据尚未通过核验');
    expect(screen.queryByText('公开报告引用')).not.toBeInTheDocument();
    expect(screen.queryByText('报告水位 / 前缀修订')).not.toBeInTheDocument();
  });
  it('renders public OLD/NEW and ACK inline without report payload or task actions', async () => {
    const timeline = valuationTransitionTimeline('fault'),
      row = timeline.items[0].record;
    const view = history((url, init) =>
      init.method === 'POST'
        ? json(receipt(row, JSON.parse(init.body as string).request_id))
        : json(
            url.pathname.endsWith('/events')
              ? timeline
              : page([row], { watermark: timeline.watermark }),
          ),
    );
    const region = await open();
    fireEvent.click(within(region).getByText('查看当时快照与知悉依据'));
    expect(within(region).getByText('OLD 公开检查 · 当时状态')).toBeVisible();
    expect(within(region).getByText('NEW 公开检查 · 原报告引用')).toBeVisible();
    expect(
      within(region).queryByRole('button', { name: /重新估值|重试|恢复交易|打开报告/ }),
    ).not.toBeInTheDocument();
    fireEvent.click(within(region).getByRole('button', { name: '查看此记录的变化历史' }));
    const events = await within(region).findByRole('list', { name: '此记录已保留的事件' });
    await waitFor(() => expect(within(events).getAllByRole('listitem')).toHaveLength(8));
    expect(within(events).getByText('v4 · 人工知悉（不是恢复）')).toBeVisible();
    fireEvent.click(within(region).getByRole('button', { name: '确认已知悉' }));
    await waitFor(() =>
      expect(view.fetch.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(1),
    );
    const body = view.fetch.mock.calls.find(([, init]) => init?.method === 'POST')![1]!
      .body as string;
    expect(JSON.parse(body)).toEqual({
      scope: 'fixture',
      expected_event_id: row.event_id,
      request_id: expect.any(String),
    });
    expect(body).not.toContain(VALUATION_OWNER);
  });
  it.each(['html403', 'empty404', 'private200'] as const)(
    'withdraws cached valuation references on %s without reviving them on 503',
    async (refusal) => {
      const row = valuationTransition('ready_verified', 20);
      let phase = 0;
      history(() =>
        phase === 0
          ? json(page([row]))
          : phase === 2
            ? new Response(null, { status: 503 })
            : refusal === 'private200'
              ? json(
                  page([
                    {
                      ...row,
                      snapshot: {
                        ...row.snapshot,
                        payload: { account_id: 'PRIVATE_BENCHMARK', pair_id: 'PRIVATE_PAIR' },
                      },
                    } as never,
                  ]),
                )
              : new Response(refusal === 'html403' ? 'PRIVATE_REFUSAL' : '', {
                  status: refusal === 'html403' ? 403 : 404,
                }),
      );
      const region = await open();
      fireEvent.click(within(region).getByText('查看当时快照与知悉依据'));
      expect(within(region).getByText(VALUATION_OWNER)).toBeVisible();
      phase = 1;
      fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
      await within(region).findByRole('alert');
      phase = 2;
      fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
      await waitFor(() =>
        expect(within(region).getByRole('alert')).toHaveTextContent('暂时无法更新异常记录'),
      );
      expect(within(region).queryByText(VALUATION_OWNER)).not.toBeInTheDocument();
      expect(within(region).queryByLabelText('当时账户估值转换')).not.toBeInTheDocument();
      expect(region).not.toHaveTextContent('PRIVATE_BENCHMARK');
      expect(region).not.toHaveTextContent('PRIVATE_PAIR');
      expect(region).not.toHaveTextContent('PRIVATE_REFUSAL');
    },
  );
  it('drops fixture proof on scope switch and ignores its late response', async () => {
    const pending = deferred<Response>();
    let reads = 0;
    const view = history(() =>
      ++reads === 1 ? json(page([valuationTransition()])) : pending.promise,
    );
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
    view.scope('real');
    await act(async () => pending.resolve(json(page([valuationTransition('ready_verified', 20)]))));
    expect(screen.queryByLabelText('当时账户估值转换')).not.toBeInTheDocument();
    expect(screen.queryByText(VALUATION_OWNER)).not.toBeInTheDocument();
  });
});
