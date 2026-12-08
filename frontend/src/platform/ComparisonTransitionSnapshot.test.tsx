import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { IncidentHistory } from './IncidentHistory';
import {
  ComparisonTransitionFields,
  ComparisonTransitionSummary,
} from './ComparisonTransitionSnapshot';
import {
  comparisonLegacyTimeline,
  comparisonTransition,
  comparisonTransitionTimeline,
  COMPARISON_OWNER,
  COMPARISON_SUBJECT,
} from './comparison-transition.test-support';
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
      <ComparisonTransitionSummary row={row} />
      <dl>
        <ComparisonTransitionFields evidence={row.snapshot.comparison_transition!} />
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
describe('same-page comparison source evidence', () => {
  it('keeps both captured H/W visible without hidden pair identity or fake fault', () => {
    rowView(comparisonTransition());
    const core = screen.getByLabelText('当时双侧比较转换');
    expect(core).toHaveTextContent('策略侧 H9 / W17');
    expect(core).toHaveTextContent('独立基准侧 H11 / W29');
    expect(core).toHaveTextContent('正常等待比较依据，未记为故障');
    expect(core).not.toHaveTextContent('原故障');
    expect(screen.getByText(COMPARISON_OWNER)).toBeVisible();
    expect(screen.getByText(COMPARISON_SUBJECT).parentElement).toHaveTextContent(
      '不能由可见所有者反算',
    );
  });
  it('keeps initial check time absent rather than using capture time', () => {
    rowView(comparisonTransition('waiting', 10, { initial: true }));
    expect(screen.getByLabelText('当时双侧比较转换')).toHaveTextContent('尚未检查，未记录业务时点');
  });
  it('shows verified incomplete original quality without claiming recovery or filling gaps', () => {
    const fault = comparisonTransition('fault').snapshot.comparison_transition!.fault!;
    rowView(comparisonTransition('incomplete_verified', 20, { fault }));
    const core = screen.getByLabelText('当时双侧比较转换');
    expect(core).toHaveTextContent('原不完整结果已复现，缺项仍在；未证明恢复');
    expect(core).toHaveTextContent('原故障');
    expect(core).toHaveTextContent('可比较 1 / 3（含起始点）');
    expect(core).toHaveTextContent('价格不匹配 1');
    expect(core).toHaveTextContent('策略：完整 2 · 缺失 1');
    expect(core).toHaveTextContent('基准：完整 1 · 缺失 1 · 不完整 1');
    expect(screen.getByText('核验边界').nextElementSibling).toHaveTextContent('缺点没有补齐');
  });
  it('shows complete quality and preserves original report clock even before fault', () => {
    const fault = comparisonTransition('fault').snapshot.comparison_transition!.fault!;
    rowView(comparisonTransition('ready_verified', 20, { fault }));
    expect(screen.getByLabelText('当时双侧比较转换')).toHaveTextContent('原完整结果已复现');
    expect(screen.getByLabelText('当时双侧比较转换')).toHaveTextContent('可比较 3 / 3');
    expect(document.querySelector('time[datetime="2026-10-16T07:01:10Z"]')).toBeInTheDocument();
    expect(document.querySelector('time[datetime="2026-10-16T07:02:00Z"]')).toBeInTheDocument();
  });
  it.each(['first', 'changed', 'unchanged'] as const)(
    'labels %s only as reference behavior and permits returning to old report',
    (change) => {
      rowView(comparisonTransition('ready_verified', 20, { change }));
      expect(screen.getByLabelText('当时双侧比较转换')).toHaveTextContent(
        { first: '首次出现报告引用', changed: '报告引用已变化', unchanged: '沿用原报告引用' }[
          change
        ],
      );
      expect(screen.getByLabelText('当时双侧比较转换')).toHaveTextContent(
        '引用变化可回到旧报告，不证明新建',
      );
    },
  );
  it.each(['incomplete_unverified', 'ready_unverified'] as const)(
    'withdraws report quality and prefix anchors for %s',
    (a) => {
      rowView(comparisonTransition(a, 20));
      expect(screen.getByLabelText('当时双侧比较转换')).toHaveTextContent('未展示报告或质量锚点');
      expect(screen.queryByText('原报告引用 / 分配水位')).not.toBeInTheDocument();
      expect(screen.queryByText('完整前缀')).not.toBeInTheDocument();
    },
  );
  it('retains exact old check without fictional fault', () => {
    rowView(comparisonLegacyTimeline().items[0].record);
    expect(screen.getByLabelText('当时双侧比较转换')).toHaveTextContent(
      '保留原检查引用，不据此虚构原故障',
    );
    expect(screen.queryByText('原故障引用')).not.toBeInTheDocument();
  });
  it('renders public OLD/NEW and ACK inline without report payload or task actions', async () => {
    const timeline = comparisonTransitionTimeline('fault'),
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
    await waitFor(() => expect(within(events).getAllByRole('listitem')).toHaveLength(9));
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
    expect(body).not.toContain(COMPARISON_OWNER);
  });
  it.each(['html403', 'empty404', 'private200'] as const)(
    'withdraws cached comparison references on %s without reviving them on 503',
    async (refusal) => {
      const row = comparisonTransition('ready_verified', 20);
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
      expect(within(region).getByText(COMPARISON_OWNER)).toBeVisible();
      phase = 1;
      fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
      await within(region).findByRole('alert');
      phase = 2;
      fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
      await waitFor(() =>
        expect(within(region).getByRole('alert')).toHaveTextContent('暂时无法更新异常记录'),
      );
      expect(within(region).queryByText(COMPARISON_OWNER)).not.toBeInTheDocument();
      expect(within(region).queryByLabelText('当时双侧比较转换')).not.toBeInTheDocument();
      expect(region).not.toHaveTextContent('PRIVATE_BENCHMARK');
      expect(region).not.toHaveTextContent('PRIVATE_PAIR');
      expect(region).not.toHaveTextContent('PRIVATE_REFUSAL');
    },
  );
  it('drops fixture proof on scope switch and ignores its late response', async () => {
    const pending = deferred<Response>();
    let reads = 0;
    const view = history(() =>
      ++reads === 1 ? json(page([comparisonTransition()])) : pending.promise,
    );
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
    view.scope('real');
    await act(async () =>
      pending.resolve(json(page([comparisonTransition('ready_verified', 20)]))),
    );
    expect(screen.queryByLabelText('当时双侧比较转换')).not.toBeInTheDocument();
    expect(screen.queryByText(COMPARISON_OWNER)).not.toBeInTheDocument();
  });
  it('loads all three fixed pages while retaining a verified anchor across faults unknowns and ACK', async () => {
    const timeline = comparisonTransitionTimeline('none', 45),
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
    const timeline = comparisonTransitionTimeline('none', 45),
      row = timeline.items[0].record;
    timeline.items.at(
      -1,
    )!.record.snapshot.comparison_transition!.result!.benchmark!.prefix_fingerprint = 'f'.repeat(
      64,
    );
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
    expect(within(region).queryByLabelText('当时双侧比较转换')).not.toBeInTheDocument();
  });
});
