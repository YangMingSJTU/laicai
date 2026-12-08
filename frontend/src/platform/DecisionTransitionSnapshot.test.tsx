import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { IncidentHistory } from './IncidentHistory';
import { DecisionTransitionFields, DecisionTransitionSummary } from './DecisionTransitionSnapshot';
import {
  decisionTimeline,
  decisionTransition,
  decisionAt,
  DECISION_OWNER,
  DECISION_SUBJECT,
} from './decision-transition.test-support';
import { deferred, json, page, receipt } from './incident-api.test-support';
import type { IncidentRow } from './incident-api';
const originalFetch = globalThis.fetch,
  clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((c) => c.clear());
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
});
function rowView(row: IncidentRow) {
  return render(
    <>
      <DecisionTransitionSummary row={row} />
      <dl>
        <DecisionTransitionFields evidence={row.snapshot.decision_transition!} />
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
describe('same-page decision-window original evidence', () => {
  it('keeps P and all opportunity clocks visible without inventing fault or account H', () => {
    rowView(decisionTransition());
    const core = screen.getByLabelText('当时决策窗口转换');
    expect(core).toHaveTextContent('登记前缀 P6');
    expect(core).toHaveTextContent('不是当时账户投影 H');
    expect(core).toHaveTextContent('正常等待');
    expect(core).not.toHaveTextContent('原故障');
    expect(screen.getByText(DECISION_OWNER)).toBeVisible();
    expect(screen.getByText(DECISION_SUBJECT).parentElement).toHaveTextContent(
      '不由可见所有者反算',
    );
  });
  it('does not replace absent original check with capture time', () => {
    rowView(decisionTransition('waiting', 10, { initial: true }));
    expect(screen.getByLabelText('当时决策窗口转换')).toHaveTextContent('尚无检查记录');
  });
  it('preserves late check and earlier original no-trade receipt with explicit scope limits', () => {
    rowView(decisionTransition('terminal_verified'));
    const core = screen.getByLabelText('当时决策窗口转换');
    expect(core).toHaveTextContent('原无需下单收据与命令已核对');
    expect(core).toHaveTextContent('收据水位 #1');
    expect(document.querySelector('time[datetime="2026-10-16T07:03:00Z"]')).toBeInTheDocument();
    expect(document.querySelector('time[datetime="2026-10-16T07:05:50Z"]')).toBeInTheDocument();
    expect(screen.getByText('限定证明范围').nextElementSibling).toHaveTextContent(
      '不声称四源审批重演或交易许可',
    );
  });
  it('labels submitted only as original submitted, never filled', () => {
    rowView(decisionTransition('terminal_verified', 20, { outcome: 'submitted' }));
    expect(screen.getByLabelText('当时决策窗口转换')).toHaveTextContent('尚非成交');
    expect(screen.getByText('限定证明范围').nextElementSibling).toHaveTextContent(
      '提交不等于订单确认、成交或资金释放',
    );
  });
  it('retains original missed permanently, without a financial causal claim', () => {
    rowView(decisionTransition('terminal_verified', 20, { outcome: 'missed' }));
    const core = screen.getByLabelText('当时决策窗口转换');
    expect(core).toHaveTextContent('原已登记错过 · 历史保留');
    expect(core).toHaveTextContent('后续窗口不恢复本条 missed');
    expect(screen.getByText('限定证明范围').nextElementSibling).toHaveTextContent(
      '不证明金融成因或资金变化',
    );
  });
  it('does not label historical successor gap as missed', () => {
    rowView(decisionTransition('terminal_verified', 20, { gap: true }));
    const core = screen.getByLabelText('当时决策窗口转换');
    expect(core).toHaveTextContent('当次后继覆盖不足');
    expect(core).not.toHaveTextContent('原已登记错过 · 历史保留');
    expect(core).toHaveTextContent('不证明后来仍无后继');
  });
  it('withdraws financial anchors from an unverified terminal result', () => {
    rowView(decisionTransition('terminal_unverified'));
    expect(screen.getByLabelText('当时决策窗口转换')).toHaveTextContent('结果依据尚未通过核验');
    expect(screen.queryByText('原无需下单收据公开锚')).not.toBeInTheDocument();
    expect(screen.queryByText('原消费类型 / 引用')).not.toBeInTheDocument();
    expect(screen.queryByText('已核登记前缀 P / 完整前缀承诺')).not.toBeInTheDocument();
  });
  it('keeps overdue legacy notice separate from durable missed', () => {
    rowView(decisionTimeline('overdue').items[0].record);
    expect(screen.getByLabelText('当时决策窗口转换')).toHaveTextContent(
      '自然过截止提醒，不据此虚构已登记 missed',
    );
    expect(screen.queryByText('原 missed 引用')).not.toBeInTheDocument();
  });
  it('renders public OLD/NEW, timeline and expected-head ACK inline with no operational command', async () => {
    const timeline = decisionTimeline(),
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
    expect(within(region).getByText('OLD 公开登记 · 原状态')).toBeVisible();
    expect(within(region).getByText('NEW 公开登记 · 当次后继缺口')).toBeVisible();
    expect(
      within(region).queryByRole('button', { name: /补单|重新决策|重试|恢复交易/ }),
    ).not.toBeInTheDocument();
    fireEvent.click(within(region).getByRole('button', { name: '查看此记录的变化历史' }));
    const events = await within(region).findByRole('list', { name: '此记录已保留的事件' });
    await waitFor(() => expect(within(events).getAllByRole('listitem')).toHaveLength(8));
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
    expect(body).not.toContain(DECISION_OWNER);
  });
  it.each(['html403', 'empty404', 'private200'] as const)(
    'withdraws cached window on %s and does not revive on 503',
    async (refusal) => {
      const row = decisionTransition('terminal_verified');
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
                        payload: {
                          benchmark_account_id: 'PRIVATE_BENCHMARK',
                          pair_id: 'PRIVATE_PAIR',
                        },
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
      expect(within(region).getByText(DECISION_OWNER)).toBeVisible();
      phase = 1;
      fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
      await within(region).findByRole('alert');
      phase = 2;
      fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
      await waitFor(() =>
        expect(within(region).getByRole('alert')).toHaveTextContent('暂时无法更新异常记录'),
      );
      expect(within(region).queryByLabelText('当时决策窗口转换')).not.toBeInTheDocument();
      expect(region).not.toHaveTextContent('PRIVATE');
    },
  );
  it('drops fixture evidence on scope switch and ignores late responses', async () => {
    const pending = deferred<Response>();
    let reads = 0;
    const view = history(() =>
      ++reads === 1 ? json(page([decisionTransition()])) : pending.promise,
    );
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
    view.scope('real');
    await act(async () => pending.resolve(json(page([decisionTransition('terminal_verified')]))));
    expect(screen.queryByLabelText('当时决策窗口转换')).not.toBeInTheDocument();
    expect(screen.queryByText(DECISION_OWNER)).not.toBeInTheDocument();
  });
  it.each([false, true])(
    'loads complete three-page history with old-P tampering=%s',
    async (corrupt) => {
      const timeline = decisionTimeline('none', 45),
        row = timeline.items[0].record;
      if (corrupt)
        timeline.items.at(
          -1,
        )!.record.snapshot.decision_transition!.source_projection.prefix.state_fingerprint =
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
      if (corrupt) {
        await within(region).findByRole('alert');
        expect(
          within(region).queryByRole('list', { name: '此记录已保留的事件' }),
        ).not.toBeInTheDocument();
        expect(within(region).queryByLabelText('当时决策窗口转换')).not.toBeInTheDocument();
      } else {
        await waitFor(() => expect(within(events).getAllByRole('listitem')).toHaveLength(45));
        expect(within(events).getByText('v1 · 来源转换记录')).toBeVisible();
      }
    },
  );
  it('does not silently present a new-window result as the old missed subject', () => {
    const row = decisionTransition('terminal_verified', 20, { outcome: 'missed' });
    rowView(row);
    expect(screen.getByText('原窗口不透明主题').nextElementSibling).toHaveTextContent(
      DECISION_SUBJECT,
    );
    expect(screen.getByText('核验边界').nextElementSibling).toHaveTextContent(
      '后续窗口不能改写本条 missed',
    );
    expect(document.querySelector('time[datetime="' + decisionAt(350) + '"]')).toBeInTheDocument();
  });
});
