import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  ConfirmationTransitionFields,
  ConfirmationTransitionSummary,
} from './ConfirmationTransitionSnapshot';
import { IncidentHistory } from './IncidentHistory';
import {
  confirmationTimeline,
  confirmationTransition,
  VISIBLE_OWNER,
} from './confirmation-transition.test-support';
import { CHECKED, deferred, json, page, receipt } from './incident-api.test-support';
import type { IncidentRow } from './incident-api';

const originalFetch = globalThis.fetch;
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((c) => c.clear());
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
});
function renderRow(row: IncidentRow) {
  return render(
    <>
      <ConfirmationTransitionSummary row={row} />
      <dl>
        <ConfirmationTransitionFields evidence={row.snapshot.confirmation_transition!} />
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
  const content = (scope: 'real' | 'fixture') => (
    <QueryClientProvider client={client}>
      <IncidentHistory scope={scope} />
    </QueryClientProvider>
  );
  const view = render(content('fixture'));
  return { ...view, fetch, scope: (scope: 'real' | 'fixture') => view.rerender(content(scope)) };
}
async function open() {
  fireEvent.click(screen.getByRole('button', { name: '异常记录与知悉' }));
  await screen.findByText(/已显示 1 \/ 1 条/);
  return screen.getByRole('region', { name: '异常记录与知悉' });
}
describe('same-page original confirmation evidence', () => {
  it('shows a normal wait without inventing an original failure or attempt', () => {
    renderRow(confirmationTransition());
    const core = screen.getByLabelText('当时原订单确认转换');
    expect(core).toHaveTextContent('正常等待，未记为故障');
    expect(core).not.toHaveTextContent('原故障');
    expect(core).toHaveTextContent('不会补做另一个执行窗口');
    expect(screen.getByText(VISIBLE_OWNER)).toBeVisible();
    expect(screen.getByText(/独立基准侧（仅公开可见策略所有者）/)).toBeVisible();
    expect(screen.getByText(/后端不透明引用，不能从公开字段重算/)).toBeVisible();
  });
  it.each(['new_confirmation', 'existing_terminal'] as const)(
    'renders exact %s outcome without promising a fill or money release',
    (outcome) => {
      const row = confirmationTransition('success_verified', 20, { outcome });
      renderRow(row);
      const core = screen.getByLabelText('当时原订单确认转换');
      expect(core).toHaveTextContent(
        outcome === 'new_confirmation' ? '可能没有成交' : '本次未新增确认',
      );
      expect(core).toHaveTextContent('不代表当前健康、成交或资金已释放');
      expect(
        screen.getByText(row.snapshot.confirmation_transition!.result!.command_key!),
      ).toBeVisible();
      expect(screen.getByText('当时响应修订').nextElementSibling).toHaveTextContent('0');
    },
  );
  it('labels a sampled reference accurately when its attempt was never recorded', () => {
    const row = confirmationTransition('continuing');
    row.snapshot.confirmation_transition!.fault = {
      origin: 'sample',
      source_event_id: null,
      platform_event_id: '7'.repeat(64),
      status: 'sampled_notice',
      reason_code: null,
      attempt: null,
      occurred_at: '2026-10-16T07:00:00Z',
    };
    renderRow(row);
    expect(screen.getByLabelText('当时原订单确认转换')).toHaveTextContent('此前采样提醒');
    expect(screen.getByLabelText('当时原订单确认转换')).toHaveTextContent('未记录尝试编号');
    expect(screen.queryByText('第 0 次尝试')).not.toBeInTheDocument();
  });
  it('keeps unverified financial anchors absent rather than displaying empty trusted proof', () => {
    renderRow(confirmationTransition('success_unverified'));
    expect(screen.getByText('不公开未经核验的金融锚点。')).toBeVisible();
    expect(screen.queryByText('原命令公开引用')).not.toBeInTheDocument();
    expect(screen.queryByText('响应状态承诺')).not.toBeInTheDocument();
  });
  it('opens public OLD/NEW and ACK history in place, with no task mutation controls', async () => {
    const timeline = confirmationTimeline(true),
      row = timeline.items[0].record;
    const view = history((url, init) => {
      if (init.method === 'POST')
        return json(receipt(row, JSON.parse(init.body as string).request_id));
      return json(
        url.pathname.endsWith('/events')
          ? timeline
          : page([row], { watermark: timeline.watermark }),
      );
    });
    const region = await open();
    expect(within(region).getByLabelText('当时原订单确认转换')).toHaveTextContent('可能没有成交');
    fireEvent.click(within(region).getByText('查看当时快照与知悉依据'));
    expect(within(region).getByText('OLD 公开行 · 任务编号')).toBeVisible();
    expect(within(region).getByText('NEW 公开行 · 任务编号')).toBeVisible();
    expect(
      within(region).queryByRole('button', { name: /重试|确认订单|恢复交易/ }),
    ).not.toBeInTheDocument();
    fireEvent.click(within(region).getByRole('button', { name: '查看此记录的变化历史' }));
    const events = await within(region).findByRole('list', { name: '此记录已保留的事件' });
    await waitFor(() => expect(within(events).getAllByRole('listitem')).toHaveLength(8));
    expect(within(events).getByText('v4 · 人工知悉（不是恢复）')).toBeVisible();
    expect(within(events).getAllByText('等待原订单依据，未记为故障')).toHaveLength(1);
    fireEvent.click(within(region).getByRole('button', { name: '确认已知悉' }));
    await waitFor(() =>
      expect(view.fetch.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(1),
    );
    const post = view.fetch.mock.calls.find(([, init]) => init?.method === 'POST')!;
    expect(JSON.parse(post[1]!.body as string)).toEqual({
      scope: 'fixture',
      expected_event_id: row.event_id,
      request_id: expect.any(String),
    });
    expect(post[1]!.body).not.toContain(VISIBLE_OWNER);
  });
  it.each(['html403', 'empty404', 'bad200'] as const)(
    'withdraws public confirmation evidence and cached details on %s',
    async (refusal) => {
      const row = confirmationTransition('success_verified', 20);
      let denied = false;
      history(() =>
        !denied
          ? json(page([row]))
          : refusal === 'bad200'
            ? json({ ...page([row]), history_complete: true })
            : new Response(refusal === 'html403' ? 'PRIVATE_REFUSAL' : '', {
                status: refusal === 'html403' ? 403 : 404,
              }),
      );
      const region = await open();
      fireEvent.click(within(region).getByText('查看当时快照与知悉依据'));
      expect(within(region).getByText(VISIBLE_OWNER)).toBeVisible();
      denied = true;
      fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
      await within(region).findByRole('alert');
      expect(within(region).queryByLabelText('当时原订单确认转换')).not.toBeInTheDocument();
      expect(within(region).queryByText(VISIBLE_OWNER)).not.toBeInTheDocument();
      expect(region).not.toHaveTextContent('PRIVATE_REFUSAL');
    },
  );
  it('ignores a late withdrawn response after scope changes and never carries fixture proof into real', async () => {
    const pending = deferred<Response>();
    let reads = 0;
    const view = history(() =>
      ++reads === 1 ? json(page([confirmationTransition()])) : pending.promise,
    );
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
    view.scope('real');
    await act(async () =>
      pending.resolve(json(page([confirmationTransition('success_verified', 20)]))),
    );
    expect(screen.queryByLabelText('当时原订单确认转换')).not.toBeInTheDocument();
    expect(screen.queryByText(VISIBLE_OWNER)).not.toBeInTheDocument();
    expect(CHECKED).toContain('000100');
  });
});
