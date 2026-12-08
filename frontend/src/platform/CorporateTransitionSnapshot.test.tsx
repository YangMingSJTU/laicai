import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { IncidentHistory } from './IncidentHistory';
import {
  CorporateTransitionFields,
  CorporateTransitionSummary,
} from './CorporateTransitionSnapshot';
import {
  corporateLegacyTimeline,
  corporateTransition,
  corporateTransitionTimeline,
  corporateProofGapTimeline,
  CORPORATE_OWNER,
  CORPORATE_SUBJECT,
} from './corporate-transition.test-support';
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
      <CorporateTransitionSummary row={row} />
      <dl>
        <CorporateTransitionFields evidence={row.snapshot.corporate_transition!} />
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
describe('same-page corporate source evidence', () => {
  it('shows waiting without fake failure, cash or phase anchors', () => {
    rowView(corporateTransition());
    const core = screen.getByLabelText('当时公司行动转换');
    expect(core).toHaveTextContent('行动覆盖不足');
    expect(core).toHaveTextContent('未记为故障');
    expect(core).not.toHaveTextContent('原故障');
    expect(screen.queryByText('原行动证据收据')).not.toBeInTheDocument();
    expect(screen.getByText(CORPORATE_OWNER)).toBeVisible();
    expect(screen.getByText(/独立基准侧（不公开隐藏账户编号）/)).toBeVisible();
    expect(screen.getByText(CORPORATE_SUBJECT).parentElement).toHaveTextContent('不能由所有者反算');
  });
  it('never invents a check time for initial wait', () => {
    rowView(corporateTransition('waiting', 10, { initial: true }));
    expect(screen.getByLabelText('当时公司行动转换')).toHaveTextContent('尚未检查，未记录业务时点');
  });
  it.each(['first', 'changed', 'unchanged'] as const)(
    'labels %s only as original input reference behavior',
    (change) => {
      rowView(corporateTransition('ready_verified', 20, { change }));
      expect(screen.getByLabelText('当时公司行动转换')).toHaveTextContent(
        { first: '首次出现输入引用', changed: '输入引用已变化', unchanged: '沿用原输入引用' }[
          change
        ],
      );
      expect(screen.getByLabelText('当时公司行动转换')).toHaveTextContent(
        '不表示本次检查新增或真实资金到账',
      );
      expect(screen.getByText('输入引用变化').nextElementSibling).toHaveTextContent(
        '不判断阶段是否新增',
      );
    },
  );
  it('shows proven historical phases distinctly from new-check creation or payment permission', () => {
    rowView(corporateTransition('ready_verified', 20));
    const core = screen.getByLabelText('当时公司行动转换');
    expect(core).toHaveTextContent('当时账本已记阶段');
    expect(core).toHaveTextContent('登记 1 · 应收 1 · 支付 1 · 份额调整 1');
    expect(core).toHaveTextContent('最近阶段：份额调整');
    expect(core).toHaveTextContent('检查就绪不保证未来支付');
    expect(screen.getByText('完整重演前缀承诺')).toBeVisible();
    expect(screen.getByText('原证据可用 / 记录时点').nextElementSibling).toHaveTextContent(
      '不是平台入库或本次封存时刻',
    );
    expect(document.querySelector('time[datetime="2026-10-16T07:01:10Z"]')).toBeInTheDocument();
  });
  it('keeps verified progress waiting with original fault and remaining phases', () => {
    const fault = corporateTransition('fault').snapshot.corporate_transition!.fault!;
    rowView(corporateTransition('progress_verified', 20, { fault }));
    const core = screen.getByLabelText('当时公司行动转换');
    expect(core).toHaveTextContent('原故障');
    expect(core).toHaveTextContent('当时仍有 2 个阶段');
    expect(core).toHaveTextContent('登记 1 · 应收 1 · 支付 0 · 份额调整 0');
  });
  it('shows a zero-phase prefix honestly rather than omitting it or inventing a latest phase', () => {
    rowView(corporateTransition('ready_verified', 20, { revision: 0, phaseCount: 0 }));
    expect(screen.getByLabelText('当时公司行动转换')).toHaveTextContent('该前缀尚无已记行动阶段');
    expect(screen.queryByText('最近已记阶段 / 金融修订')).not.toBeInTheDocument();
  });
  it('preserves legacy check reference without fictional fault', () => {
    rowView(corporateLegacyTimeline('verified', true).items[0].record);
    expect(screen.getByLabelText('当时公司行动转换')).toHaveTextContent(
      '保留原检查引用，不据此虚构原故障',
    );
    expect(screen.queryByText('原故障引用')).not.toBeInTheDocument();
  });
  it.each(['progress_unverified', 'ready_unverified'] as const)(
    'withdraws every phase and receipt anchor for %s',
    (assessment) => {
      rowView(corporateTransition(assessment, 20));
      expect(screen.getByLabelText('当时公司行动转换')).toHaveTextContent('阶段依据尚未通过核验');
      for (const label of ['原行动证据收据', '最近已记阶段 / 金融修订', '完整重演前缀承诺'])
        expect(screen.queryByText(label)).not.toBeInTheDocument();
    },
  );
  it('renders public OLD/NEW and ACK inline without report payload or task actions', async () => {
    const timeline = corporateTransitionTimeline('fault'),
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
    expect(within(region).getByText('NEW 公开检查 · 原输入引用')).toBeVisible();
    expect(
      within(region).queryByRole('button', { name: /重新公司行动|重试|恢复交易|打开报告/ }),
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
    expect(body).not.toContain(CORPORATE_OWNER);
  });
  it.each(['html403', 'empty404', 'private200'] as const)(
    'withdraws cached corporate references on %s without reviving them on 503',
    async (refusal) => {
      const row = corporateTransition('ready_verified', 20);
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
      expect(within(region).getByText(CORPORATE_OWNER)).toBeVisible();
      phase = 1;
      fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
      await within(region).findByRole('alert');
      phase = 2;
      fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
      await waitFor(() =>
        expect(within(region).getByRole('alert')).toHaveTextContent('暂时无法更新异常记录'),
      );
      expect(within(region).queryByText(CORPORATE_OWNER)).not.toBeInTheDocument();
      expect(within(region).queryByLabelText('当时公司行动转换')).not.toBeInTheDocument();
      expect(region).not.toHaveTextContent('PRIVATE_BENCHMARK');
      expect(region).not.toHaveTextContent('PRIVATE_PAIR');
      expect(region).not.toHaveTextContent('PRIVATE_REFUSAL');
    },
  );
  it('drops fixture proof on scope switch and ignores its late response', async () => {
    const pending = deferred<Response>();
    let reads = 0;
    const view = history(() =>
      ++reads === 1 ? json(page([corporateTransition()])) : pending.promise,
    );
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
    view.scope('real');
    await act(async () => pending.resolve(json(page([corporateTransition('ready_verified', 20)]))));
    expect(screen.queryByLabelText('当时公司行动转换')).not.toBeInTheDocument();
    expect(screen.queryByText(CORPORATE_OWNER)).not.toBeInTheDocument();
  });
  it('loads all three fixed pages while retaining a verified anchor across faults unknowns and ACK', async () => {
    const timeline = corporateProofGapTimeline(45, true),
      row = timeline.items[0].record;
    history((url) => {
      if (!url.pathname.endsWith('/events'))
        return json(page([row], { watermark: timeline.watermark }));
      const cursor = url.searchParams.get('cursor'),
        offset = cursor === 'cGFnZQAA' ? 20 : cursor === 'cGFnZQAB' ? 40 : 0;
      return json({
        ...timeline,
        items: timeline.items.slice(offset, offset + 20),
        next_cursor: offset === 0 ? 'cGFnZQAA' : offset === 20 ? 'cGFnZQAB' : null,
      });
    });
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '查看此记录的变化历史' }));
    const events = await within(region).findByRole('list', { name: '此记录已保留的事件' });
    await waitFor(() => expect(within(events).getAllByRole('listitem')).toHaveLength(20));
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 个更早事件' }));
    await waitFor(() => expect(within(events).getAllByRole('listitem')).toHaveLength(40));
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 个更早事件' }));
    await waitFor(() => expect(within(events).getAllByRole('listitem')).toHaveLength(45));
    expect(within(events).getByText('v1 · 来源转换记录')).toBeVisible();
    expect(within(region).queryByRole('alert')).not.toBeInTheDocument();
    expect(within(region).getAllByText(/原故障/).length).toBeGreaterThan(1);
  });
  it('withdraws the loaded timeline when only page three reveals a same-H prefix replacement', async () => {
    const timeline = corporateProofGapTimeline(45, false),
      row = timeline.items[0].record;
    timeline.items.at(-1)!.record.snapshot.corporate_transition!.result!.prefix_fingerprint =
      'f'.repeat(64);
    history((url) => {
      if (!url.pathname.endsWith('/events'))
        return json(page([row], { watermark: timeline.watermark }));
      const cursor = url.searchParams.get('cursor'),
        offset = cursor === 'cGFnZQAA' ? 20 : cursor === 'cGFnZQAB' ? 40 : 0;
      return json({
        ...timeline,
        items: timeline.items.slice(offset, offset + 20),
        next_cursor: offset === 0 ? 'cGFnZQAA' : offset === 20 ? 'cGFnZQAB' : null,
      });
    });
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '查看此记录的变化历史' }));
    const events = await within(region).findByRole('list', { name: '此记录已保留的事件' });
    await waitFor(() => expect(within(events).getAllByRole('listitem')).toHaveLength(20));
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 个更早事件' }));
    await waitFor(() => expect(within(events).getAllByRole('listitem')).toHaveLength(40));
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 个更早事件' }));
    await within(region).findByRole('alert');
    expect(
      within(region).queryByRole('list', { name: '此记录已保留的事件' }),
    ).not.toBeInTheDocument();
    expect(within(region).queryByLabelText('当时公司行动转换')).not.toBeInTheDocument();
  });
});
