import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { IncidentHistory } from './IncidentHistory';
import { deferred, json, page } from './incident-api.test-support';
import { taskTransition, taskTransitionTimeline } from './task-transition.test-support';
import type { IncidentRow } from './incident-api';
import type { TaskTransitionAssessment } from './task-transition-api';

function setup(row: IncidentRow = taskTransition()) {
  const behavior = {
    response: json(page([row], { watermark: 1000 })),
    timeline: json(taskTransitionTimeline()),
  };
  const calls: { path: string; method: string }[] = [];
  const fetch = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = new URL(String(input), 'http://localhost');
    calls.push({ path: url.pathname, method: init.method ?? 'GET' });
    return (url.pathname.endsWith('/events') ? behavior.timeline : behavior.response).clone();
  });
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={client}>
      <IncidentHistory scope="fixture" />
    </QueryClientProvider>,
  );
  return { behavior, calls, fetch, client, ...view };
}
async function open() {
  fireEvent.click(screen.getByRole('button', { name: '异常记录与知悉' }));
  await screen.findByText(/已显示 1 \/ 1 条/);
  return screen.getByRole('region', { name: '异常记录与知悉' });
}
describe('received task changes remain same-page historical evidence', () => {
  it.each(['continuing', 'success_verified', 'success_unverified'] as const)(
    'does not invent a current failure or explanation for a null %s reason',
    async (assessment) => {
      setup(taskTransition(assessment));
      const region = await open(),
        core = within(region).getByLabelText('当时来源转换'),
        transition = core.querySelector('p')!;
      expect(transition).not.toHaveTextContent('处理失败');
      expect(transition).not.toHaveTextContent('未记录原因');
      expect(transition).not.toHaveTextContent('·');
      expect(core).toHaveTextContent('原故障 失败 · 处理失败 · 第 1 次尝试');
      fireEvent.click(within(region).getByText('查看当时快照与知悉依据'));
      expect(
        within(region).getByText('NEW 自己的行 · 原因代码').nextElementSibling,
      ).toHaveTextContent('未记录');
    },
  );
  it.each([
    ['MISSING_REFERENCE', '缺少本次成果引用'],
    ['IDENTITY_MISMATCH', '成果与捕获身份不一致'],
    ['HASH_MISMATCH', '成果指纹未通过核验'],
    ['INCOMPLETE_RESULT', '成果不完整或样本不足'],
    ['REUSED_RESULT', '复用旧成果，未证明本次恢复'],
    ['ATTEMPT_UNCONFIRMED', '尚未收到配对成功尝试'],
    ['SOURCE_UNRECOGNIZED', '来源类型未识别，成果未核验'],
  ] as const)(
    'shows the unverified result reason %s without expanding provenance',
    async (reason, text) => {
      const row = taskTransition('success_unverified');
      row.snapshot.task_transition!.result!.reason = reason;
      setup(row);
      const region = await open();
      expect(within(region).getByLabelText('当时来源转换')).toHaveTextContent(text);
      expect(within(region).getByText(text)).toBeVisible();
      expect(within(region).getByText('来源快照指纹')).not.toBeVisible();
    },
  );
  it.each([
    'fault',
    'continuing',
    'cancelled',
    'success_verified',
    'success_unverified',
    'source_unverified',
  ] as TaskTransitionAssessment[])(
    'shows the core %s transition, both clocks and original fault without opening details',
    async (assessment) => {
      const row = taskTransition(assessment);
      const { calls } = setup(row);
      const region = await open();
      const core = within(region).getByLabelText('当时来源转换');
      expect(core).toBeVisible();
      expect(core).toHaveTextContent('来源事件 #');
      expect(core).toHaveTextContent(`平台版本 v${row.version}`);
      expect(core).toHaveTextContent('来源发生');
      expect(core).toHaveTextContent('平台收取');
      expect(core).toHaveTextContent('原故障');
      expect(core).toHaveTextContent('不代表当前任务状态或积压已追平');
      expect(core.querySelector(`time[datetime="${row.source_occurred_at}"]`)).toBeVisible();
      expect(core.querySelector(`time[datetime="${row.recorded_at}"]`)).toBeVisible();
      expect(within(region).getByText('OLD 自己的行 · 原因代码')).not.toBeVisible();
      expect(calls.every((call) => call.method === 'GET')).toBe(true);
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    },
  );
  it('keeps cancellation separate from recovery and exposes own OLD NEW and capture-time context inline', async () => {
    const row = taskTransition('cancelled', 20, 'research_attempts');
    setup(row);
    const region = await open();
    expect(within(region).getByText('当时已取消；此前失败仍保留')).toBeVisible();
    fireEvent.click(within(region).getByText('查看当时快照与知悉依据'));
    expect(within(region).getByText('OLD 自己的行 · 原因代码')).toBeVisible();
    expect(within(region).getByText('NEW 自己的行 · 结束')).toBeVisible();
    expect(
      within(region).getByText('仅为本次 SQL 捕获时的父身份，不是 OLD 中过去的父状态。'),
    ).toBeVisible();
    expect(within(region).getByText('捕获时父身份 · 原发布')).toBeVisible();
    expect(
      within(region).queryByRole('button', { name: /重试任务|补做历史|恢复运行/ }),
    ).not.toBeInTheDocument();
  });
  it('reuses the original source event through ACK and displays mixed historical changes inline', async () => {
    const timeline = taskTransitionTimeline(),
      row = timeline.items[0].record;
    const { behavior, calls } = setup(row);
    behavior.timeline = json(timeline);
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '查看此记录的变化历史' }));
    const events = await within(region).findByRole('list', { name: '此记录已保留的事件' });
    const ack = within(events).getByText('v3 · 人工知悉（不是恢复）').closest('li')!;
    expect(ack).toHaveTextContent('来源事件 #10 · 平台版本 v3');
    expect(within(events).getAllByLabelText('当时来源转换')).toHaveLength(5);
    expect(within(events).getByText('v1 · 来源观测')).toBeVisible();
    fireEvent.click(within(ack).getByText('展开此事件的当时依据'));
    expect(within(ack).getByText('所据平台前序事件')).toBeVisible();
    expect(within(ack).queryByRole('button')).not.toBeInTheDocument();
    expect(calls.every((call) => call.method === 'GET')).toBe(true);
  });
  it.each(['html403', 'empty404', 'invalid200'] as const)(
    'withdraws source identities and evidence after %s and does not revive them on a later 503',
    async (failure) => {
      const { behavior, client } = setup();
      const region = await open();
      fireEvent.click(within(region).getByText('查看当时快照与知悉依据'));
      expect(within(region).getByText('NEW 自己的行 · 原因代码')).toBeVisible();
      behavior.response =
        failure === 'html403'
          ? new Response('<html>PRIVATE</html>', { status: 403 })
          : failure === 'empty404'
            ? new Response('', { status: 404 })
            : json({ ...page([taskTransition()]), history_complete: true });
      fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
      await within(region).findByRole('alert');
      expect(within(region).queryByLabelText('当时来源转换')).not.toBeInTheDocument();
      expect(within(region).queryByText('NEW 自己的行 · 原因代码')).not.toBeInTheDocument();
      expect(
        client.getQueryData(['service', 'incident-history', 'fixture', 'unacknowledged']),
      ).toBeUndefined();
      behavior.response = new Response('', { status: 503 });
      fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
      await waitFor(() =>
        expect(within(region).getByRole('button', { name: '刷新异常记录' })).not.toBeDisabled(),
      );
      expect(within(region).queryByLabelText('当时来源转换')).not.toBeInTheDocument();
      expect(region).not.toHaveTextContent('PRIVATE');
    },
  );
  it('does not let an aborted old transition refusal remove a freshly verified replacement', async () => {
    const { fetch } = setup(),
      pending = deferred<Response>();
    let reads = 0;
    let signal: AbortSignal | undefined;
    fetch.mockImplementation(async (_input, init = {}) => {
      reads++;
      if (reads === 2) {
        signal = init.signal as AbortSignal;
        return pending.promise;
      }
      return json(page([taskTransition(reads >= 3 ? 'cancelled' : 'fault')]));
    });
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '刷新异常记录' }));
    await waitFor(() => expect(signal).toBeDefined());
    fireEvent.click(within(region).getByRole('button', { name: '全部异常记录' }));
    expect(await within(region).findByText('当时已取消；此前失败仍保留')).toBeVisible();
    await act(async () => pending.resolve(new Response('', { status: 403 })));
    expect(signal!.aborted).toBe(true);
    expect(within(region).getByText('当时已取消；此前失败仍保留')).toBeVisible();
  });
});
