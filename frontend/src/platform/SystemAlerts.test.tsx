import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { App } from '../App';
import { createTestService, jsonResponse } from '../market/api.test-support';
import { SystemAlerts } from './SystemAlerts';
import { testAttention } from './alerts.test-support';
import { monitorFixture } from './incident-monitor.test-support';
import { ALERT_COVERAGE, type AlertsPage, type AlertScope, type SystemAlert } from './alerts-api';
import { SCAN_COVERAGE, SCAN_SCOPES, type ScansResponse } from './scans-api';

const clients: QueryClient[] = [];
const originalFetch = globalThis.fetch;
const checked = '2026-10-11T16:00:00Z';
function alertItem(index = 0, overrides: Partial<SystemAlert> = {}): SystemAlert {
  return {
    id: (1000 - index).toString(16).padStart(64, '0'),
    object_id: 'a1234567-1234-1234-1234-123456789abc',
    instrument_id: 'TEST:abc123',
    kind: 'market_research',
    occurred_at: new Date(Date.UTC(2026, 9, 11, 15) - index * 1000).toISOString(),
    severity: 'warning',
    state: 'active',
    reason_code: 'SOURCE_TEMPORARILY_UNAVAILABLE',
    message: `行情来源暂不可用 ${index}`,
    suggested_action: '检查来源状态并等待下一次重试。',
    source_status: 'retry_wait',
    attempt: 1,
    recovery: null,
    confirmation: null,
    account_job: null,
    comparison_job: null,
    prediction: null,
    decision_window: null,
    ...overrides,
  };
}
function jobItem(
  kind: 'corporate_action' | 'account_valuation',
  overrides: Partial<SystemAlert> = {},
): SystemAlert {
  const owner = 'b1234567-1234-1234-1234-123456789abc';
  return alertItem(kind === 'corporate_action' ? 0 : 1, {
    kind,
    object_id: owner,
    state: 'active',
    severity: 'error',
    reason_code: 'ACCOUNT_JOB_BLOCKED',
    source_status: 'blocked',
    attempt: null,
    message: kind === 'corporate_action' ? '公司行动最近检查受阻' : '账户估值最近检查受阻',
    account_job: {
      account_id: owner,
      account_role: 'strategy',
      currency: 'CNY',
      current_revision: 7,
      last_seen_revision: 5,
      next_check_at: '2026-10-11T17:00:00Z',
    },
    ...overrides,
  });
}
function alertPage(items: SystemAlert[] = [], overrides: Partial<AlertsPage> = {}): AlertsPage {
  return {
    scope: 'fixture',
    checked_at: checked,
    coverage: [...ALERT_COVERAGE],
    counts: {
      active: items.filter((item) => item.state === 'active').length,
      recovered: items.filter((item) => item.state === 'recovered').length,
      closed: items.filter((item) => item.state === 'closed').length,
      waiting: items.filter((item) => item.state === 'waiting').length,
    },
    attention: testAttention(items, overrides.counts),
    filtered_count: items.length,
    items,
    next_cursor: null,
    ...overrides,
  };
}
function comparisonItem(): SystemAlert {
  const owner = 'b1234567-1234-1234-1234-123456789abc';
  const head = {
    current_revision: 9,
    last_seen_revision: 7,
    current_valuation_sequence: 14,
    last_seen_valuation_sequence: 12,
    valuation_checked_at: '2026-10-11T15:00:00.000001Z',
  };
  return alertItem(0, {
    kind: 'account_comparison',
    object_id: owner,
    state: 'waiting',
    severity: 'info',
    reason_code: 'COMPARISON_WAITING_INPUT',
    source_status: 'blocked',
    attempt: null,
    message: '比较最近检查等待输入',
    comparison_job: {
      account_id: owner,
      currency: 'CNY',
      next_check_at: '2026-10-11T17:00:00Z',
      strategy: { ...head },
      benchmark: {
        ...head,
        current_revision: 11,
        last_seen_revision: 10,
        current_valuation_sequence: 8,
        last_seen_valuation_sequence: 8,
        valuation_checked_at: null,
      },
    },
  });
}
function maturityItem(): SystemAlert {
  return alertItem(1, {
    kind: 'prediction_maturity',
    state: 'waiting',
    severity: 'info',
    reason_code: 'PREDICTION_EVALUATION_PENDING',
    source_status: 'awaiting_evaluation',
    attempt: null,
    message: '预测已到期待评估',
    prediction: {
      prediction_id: 'c'.repeat(64),
      release_id: 'a1234567-1234-1234-1234-123456789abc',
      prediction_kind: 'formal',
      matures_at: '2026-10-11T14:00:00Z',
      evaluation: null,
      issue: null,
      revision_recovery: null,
    },
  });
}
function revisedItem(status: 'missing' | 'anomalous'): SystemAlert {
  const item = maturityItem();
  item.state = 'recovered';
  item.source_status = 'evaluated';
  item.severity = status === 'missing' ? 'info' : 'error';
  item.reason_code =
    status === 'missing' ? 'PREDICTION_EVIDENCE_MISSING' : 'PREDICTION_EVALUATION_ANOMALOUS';
  item.message = '预测评估后续修订';
  item.prediction!.prediction_kind = 'backfill';
  item.prediction!.issue = {
    evaluation_id: 'd'.repeat(64),
    version: 2,
    status,
    recorded_at: item.occurred_at,
  };
  const reference = { evaluation_id: 'e'.repeat(64), version: 3, recorded_at: item.occurred_at };
  item.prediction!.evaluation = {
    ...reference,
    status: 'evaluated',
    evaluated_at: item.occurred_at,
  };
  item.prediction!.revision_recovery = reference;
  return item;
}
function decisionItem(
  reason_code: SystemAlert['reason_code'] = 'DECISION_WAITING_INPUT',
  index = 0,
): SystemAlert {
  const overdue = reason_code === 'DECISION_WINDOW_OVERDUE',
    missed = reason_code === 'DECISION_WINDOW_MISSED',
    successor = reason_code === 'DECISION_NEXT_COVERAGE_MISSING';
  const item = alertItem(index, {
    kind: 'decision_window',
    reason_code,
    attempt: null,
    state: reason_code === 'DECISION_WAITING_INPUT' ? 'waiting' : 'active',
    severity:
      reason_code === 'DECISION_WAITING_INPUT'
        ? 'info'
        : overdue || successor
          ? 'warning'
          : 'error',
    source_status: missed ? 'missed' : successor ? 'no_trade' : 'waiting_input',
    message: `TEST 决策窗口 · ${reason_code} · ${index}`,
    suggested_action: '仅核对原窗口和账户记录，不执行补单。',
  });
  if (overdue) item.occurred_at = '2026-10-11T15:30:00Z';
  item.decision_window = {
    account_id: item.object_id,
    window_id: (2000 - index).toString(16).padStart(64, '0'),
    resume_fact_id: 'a'.repeat(64),
    release_id: 'b1234567-1234-1234-1234-123456789abc',
    decision_close: '2026-10-11T14:00:00Z',
    window_start: '2026-10-11T14:30:00Z',
    window_end: '2026-10-11T15:30:00Z',
    opens_at: '2026-10-11T16:00:00Z',
    execution_closes_at: '2026-10-11T20:00:00Z',
    last_checked_at: overdue ? '2026-10-11T15:00:00Z' : item.occurred_at,
    next_check_at: missed || successor ? null : '2026-10-11T15:15:00Z',
    successor_missing: successor,
  };
  return item;
}
function pagedFirst() {
  return alertPage(
    Array.from({ length: 20 }, (_, index) => alertItem(index)),
    {
      counts: { active: 21, recovered: 0, closed: 0, waiting: 0 },
      filtered_count: 21,
      next_cursor: 'cGFnZS0y',
    },
  );
}

describe('current attention and original window outcomes stay separate', () => {
  it.each(['paused', 'stopped', 'archived'] as const)(
    'uses zero current badge for %s but preserves the original active diagnostic in all records',
    async (state) => {
      const item = decisionItem('DECISION_CHECK_BLOCKED');
      item.source_status = 'blocked';
      const all = alertPage([item]);
      const entry = all.attention.items[0];
      entry.state = null;
      entry.reason_code = 'ACCOUNT_INACTIVE';
      entry.evidence!.desired_state = state === 'archived' ? 'paused' : state;
      entry.evidence!.archived = state === 'archived';
      all.attention.counts.active = 0;
      const current = alertPage([], { counts: all.counts });
      current.attention.counts = all.attention.counts;
      component((url) => jsonResponse(url.searchParams.get('status') === 'all' ? all : current));
      const trigger = await screen.findByRole('button', { name: '运行提醒 0 · 测试范围' });
      expect(trigger).toHaveAttribute('data-attention', 'false');
      const region = await open();
      expect(await within(region).findByText(/本次读取未发现当前关注/)).toBeVisible();
      fireEvent.click(within(region).getByRole('button', { name: '全部记录' }));
      const row = (await within(region).findByRole('heading', { name: item.message })).closest(
        'li',
      )!;
      expect(row).toHaveAttribute('data-current', 'false');
      expect(within(row).getByText('非当前关注', { exact: true })).toBeVisible();
      expect(row).toHaveTextContent('原始诊断保留，不表示故障已恢复');
      expect(row).toHaveTextContent('原始登记');
      expect(within(region).getByLabelText('本次读取的提醒数量')).toHaveTextContent(
        '待处理1已恢复0已关闭0待证据0',
      );
      fireEvent.click(within(row).getByText('查看当前关注核验依据'));
      expect(within(row).getByText(/知悉也不扣减数量/)).toBeVisible();
    },
  );
  it('prioritizes a current gap while keeping the same historical missed record and independent dimensions', async () => {
    const item = decisionItem('DECISION_WINDOW_MISSED');
    item.decision_window!.successor_missing = true;
    component(() => jsonResponse(alertPage([item])));
    const trigger = await screen.findByRole('button', { name: '运行提醒 1 · 测试范围' });
    expect(trigger).toHaveAttribute('data-attention', 'true');
    const region = await open();
    const row = (
      await within(region).findByRole('heading', { name: '当前后继窗口仍有登记缺口' })
    ).closest('li')!;
    expect(row).toHaveAttribute('data-current', 'true');
    expect(row).toHaveTextContent('历史错过 · 不能补做');
    expect(row).toHaveTextContent(item.message);
    expect(within(region).getByLabelText('当前关注数量')).toHaveTextContent(
      '当前需核对1当前待证据0历史错过1',
    );
    expect(within(region).getByText(/三项不可相加/)).toBeVisible();
    expect(within(row).queryByRole('button', { name: /补单|重试|恢复/ })).not.toBeInTheDocument();
  });
  it('withdraws both raw and current account evidence on a malformed attention refresh', async () => {
    const item = decisionItem('DECISION_CHECK_BLOCKED');
    item.source_status = 'blocked';
    const value = alertPage([item]);
    let bad = false;
    component(() =>
      jsonResponse(bad ? { ...value, attention: { ...value.attention, items: [] } } : value),
    );
    const region = await open();
    await within(region).findByRole('heading', { name: item.message });
    bad = true;
    fireEvent.click(within(region).getByRole('button', { name: '刷新提醒列表' }));
    expect(await within(region).findByRole('alert')).toHaveTextContent('未通过核验');
    expect(region.querySelectorAll('.sys-alert-record')).toHaveLength(0);
    expect(within(region).queryByText(item.decision_window!.window_id)).not.toBeInTheDocument();
    expect(within(region).queryByRole('link', { name: '查看账户' })).not.toBeInTheDocument();
  });
});
function pagedLast() {
  return alertPage([alertItem(20)], {
    counts: { active: 21, recovered: 0, closed: 0, waiting: 0 },
    filtered_count: 21,
  });
}
type Handler = (url: URL, init?: RequestInit) => Response | Promise<Response>;
function scanPage(scope: AlertScope): ScansResponse {
  return {
    scope,
    checked_at: '2026-10-13T08:00:00Z',
    expires_at: '2026-10-13T08:01:00Z',
    threshold_seconds: 180,
    worker_mode: 'full',
    configuration_match: 'matched',
    cycle_started_at: '2026-10-13T07:50:00Z',
    coverage: [...SCAN_COVERAGE],
    items: SCAN_COVERAGE.map((key) => {
      const execution_scope = SCAN_SCOPES[key];
      const skip =
        scope === 'fixture' && execution_scope === 'real' ? 'COMPONENT_OTHER_SCOPE' : null;
      return {
        key,
        execution_scope,
        state: skip ? 'not_scheduled' : 'fresh',
        reason_code: skip ?? 'RECENT_SCAN',
        started_at: skip ? null : '2026-10-13T07:59:00Z',
        last_scan: skip ? null : '2026-10-13T07:59:30Z',
        outcome: skip ? null : 'returned',
      };
    }),
  };
}
function component(handler: Handler, scope: AlertScope = 'fixture', scans?: Handler) {
  const fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    return Promise.resolve(
      url.pathname === '/api/v1/system/scans'
        ? scans
          ? scans(url, init)
          : jsonResponse(scanPage(url.searchParams.get('scope') as AlertScope))
        : url.pathname === '/api/v1/system/incident-monitor'
          ? jsonResponse(monitorFixture(url.searchParams.get('scope') as AlertScope, checked))
          : handler(url, init),
    );
  });
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const tree = (current: AlertScope) => (
    <QueryClientProvider client={client}>
      <SystemAlerts scope={current} />
      <main>
        <h1>当前行情核心内容</h1>
        <button>继续使用当前页面</button>
      </main>
      <div id="system-alerts-host" />
    </QueryClientProvider>
  );
  const view = render(tree(scope));
  return {
    fetch,
    client,
    ...view,
    switchScope: (current: AlertScope) => view.rerender(tree(current)),
  };
}
async function open() {
  fireEvent.click(await screen.findByRole('button', { name: /运行提醒/ }));
  return screen.findByRole('region', { name: '后台任务提醒' });
}
function failure(code = 'ALERTS_UNAVAILABLE', status = 503) {
  return jsonResponse({ detail: { code, message: 'private-token-do-not-render' } }, status);
}
function deferred() {
  let resolve!: (response: Response) => void;
  const promise = new Promise<Response>((accept) => {
    resolve = accept;
  });
  return { promise, resolve };
}
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
  vi.useRealTimers();
});

function app(scope: 'real' | 'fixture') {
  sessionStorage.setItem('laicai.mode', JSON.stringify(scope === 'fixture' ? 'demo' : 'real'));
  const service = createTestService();
  const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).includes('/system/scans')) return jsonResponse(scanPage(scope));
    if (String(input).includes('/system/alerts'))
      return jsonResponse({
        scope,
        checked_at: '2026-10-11T16:00:00Z',
        coverage: [...ALERT_COVERAGE],
        counts: { active: 0, recovered: 0, closed: 0, waiting: 0 },
        attention: testAttention([]),
        filtered_count: 0,
        items: [],
        next_cursor: null,
      });
    return service.fetch(input, init);
  });
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  );
  return fetch;
}

describe('comparison and prediction subjects remain same-page and factual', () => {
  it('shows both independent heads, a later microsecond check and only the visible account link', async () => {
    const item = comparisonItem();
    const { fetch } = component(() => jsonResponse(alertPage([item])));
    const region = await open();
    expect(region).toHaveTextContent(`${ALERT_COVERAGE.length} 项任务提醒来源，后台扫描另列`);
    const table = await within(region).findByRole('table', {
      name: '比较检查双侧水位 · 已检查 / 当前',
    });
    expect(within(table).getByRole('columnheader', { name: '策略账户' })).toBeVisible();
    expect(within(table).getByRole('columnheader', { name: '独立基准' })).toBeVisible();
    expect(table).toHaveTextContent('r7 / r9');
    expect(table).toHaveTextContent('r10 / r11');
    expect(table).toHaveTextContent('12 / 14');
    expect(table).toHaveTextContent('8 / 8');
    expect(table).toHaveTextContent('未记录');
    expect(within(region).getByText(/至少一侧账户或估值已变化/)).toBeVisible();
    expect(within(region).getByText(/存在晚于本次比较检查的估值检查/)).toBeVisible();
    expect(within(region).getByText(/水位一致也不证明比较报告有效/)).toBeVisible();
    expect(within(region).getByText(/下次计划/)).toHaveTextContent('计划不等于已经执行');
    expect(within(region).getByRole('link', { name: '查看账户' })).toHaveAttribute(
      'href',
      '/?page=simulation&simulation_scope=fixture&account=b1234567-1234-1234-1234-123456789abc',
    );
    fireEvent.click(within(region).getByText('查看最近检查依据'));
    expect(within(region).getByText(item.object_id)).toBeVisible();
    expect(within(region).queryByText('原始任务编号')).not.toBeInTheDocument();
    expect(within(region).queryByText('故障尝试')).not.toBeInTheDocument();
    expect(within(region).queryByText('恢复尝试')).not.toBeInTheDocument();
    expect(fetch.mock.calls.every(([, init]) => init?.method === 'GET')).toBe(true);
  });
  it('does not invent inclusion or report validity when both checked heads match', async () => {
    const item = comparisonItem();
    for (const head of [item.comparison_job!.strategy, item.comparison_job!.benchmark]) {
      head.last_seen_revision = head.current_revision;
      head.last_seen_valuation_sequence = head.current_valuation_sequence;
      head.valuation_checked_at = item.occurred_at;
    }
    item.state = 'active';
    item.severity = 'error';
    item.source_status = 'incomplete';
    item.reason_code = 'COMPARISON_CHECK_BLOCKED';
    component(() => jsonResponse(alertPage([item])));
    const region = await open();
    await within(region).findByRole('table');
    expect(within(region).queryByText(/至少一侧账户或估值已变化/)).not.toBeInTheDocument();
    expect(within(region).queryByText(/存在晚于本次比较检查/)).not.toBeInTheDocument();
    expect(within(region).getByText(/水位一致也不证明比较报告有效/)).toBeVisible();
    fireEvent.click(within(region).getByText('查看最近检查依据'));
    expect(within(region).getByText('比较输入不完整')).toBeVisible();
  });
  it('shows due and complete prediction IDs with a controlled exact records link and no invented task attempts', async () => {
    const item = maturityItem();
    component(() => jsonResponse(alertPage([item])));
    const region = await open();
    const row = (await within(region).findByRole('heading', { name: item.message })).closest('li')!;
    expect(within(row).getByText('正式预测')).toBeVisible();
    expect(within(row).getByText('待评估', { exact: true })).toBeVisible();
    expect(
      within(row)
        .getByText(/原到期时点/)
        .querySelector('time'),
    ).toHaveAttribute('dateTime', item.prediction!.matures_at);
    expect(within(row).getByText(/当前评估/)).toHaveTextContent('尚无评估记录');
    expect(within(row).getByText(/这不是预测失败，也不是零命中率/)).toBeVisible();
    fireEvent.click(within(row).getByText('查看到期与评估修订依据'));
    expect(within(row).getByText(item.prediction!.prediction_id)).toBeVisible();
    expect(within(row).getByText(item.prediction!.release_id)).toBeVisible();
    expect(within(row).getByText('原始策略版本')).toBeVisible();
    expect(within(row).queryByText('故障尝试')).not.toBeInTheDocument();
    expect(within(row).queryByText('检查尝试')).not.toBeInTheDocument();
    expect(within(row).queryByText('恢复尝试')).not.toBeInTheDocument();
    expect(within(row).getByRole('link', { name: '查看策略预测记录' })).toHaveAttribute(
      'href',
      '/?page=strategies&prediction_release=a1234567-1234-1234-1234-123456789abc&prediction_scope=formal&prediction_mode=fixture',
    );
  });
  it.each(['missing', 'anomalous'] as const)(
    'shows a %s issue and same-timestamp ordinal repair without a success or hit claim',
    async (status) => {
      const item = revisedItem(status);
      component((url) =>
        jsonResponse(
          url.searchParams.get('status') === 'all'
            ? alertPage([item])
            : alertPage([], { counts: { active: 0, waiting: 0, recovered: 1, closed: 0 } }),
        ),
      );
      const region = await open();
      fireEvent.click(within(region).getByRole('button', { name: '全部记录' }));
      const row = (await within(region).findByRole('heading', { name: item.message })).closest(
        'li',
      )!;
      expect(within(row).getByText('回补预测')).toBeVisible();
      expect(
        within(row).getByText(status === 'missing' ? '已补齐' : '已修订', { exact: true }),
      ).toBeVisible();
      expect(within(row).getByText(/当前评估/, { selector: 'p' })).toHaveTextContent('v3 · 已评估');
      expect(
        within(row).getByText(/后续修订已补齐评估依据，不代表预测命中、盈利或任何订单成交/),
      ).toBeVisible();
      fireEvent.click(within(row).getByText('查看到期与评估修订依据'));
      expect(within(row).getByText(/v2 ·/)).toHaveTextContent(
        status === 'missing' ? '依据缺失' : '数据异常',
      );
      expect(within(row).getByText(item.prediction!.issue!.evaluation_id)).toBeVisible();
      expect(within(row).getAllByText(item.prediction!.evaluation!.evaluation_id)).toHaveLength(2);
      expect(within(row).queryByText('恢复尝试')).not.toBeInTheDocument();
      expect(within(row).queryByText('原始任务编号')).not.toBeInTheDocument();
      expect(within(row).getByText(/不是成功尝试或命中结论/)).toBeVisible();
    },
  );
  it('keeps both new kinds in the existing open/waiting counts without mixing the all-records context', async () => {
    const comparison = comparisonItem();
    const prediction = maturityItem();
    const repaired = revisedItem('missing');
    repaired.id = 'f'.repeat(64);
    repaired.occurred_at = '2026-10-11T14:59:00Z';
    repaired.prediction!.issue!.recorded_at = repaired.occurred_at;
    const counts = { active: 0, waiting: 2, recovered: 1, closed: 0 };
    component((url) =>
      jsonResponse(
        alertPage(
          url.searchParams.get('status') === 'all'
            ? [comparison, prediction, repaired]
            : [comparison, prediction],
          { counts },
        ),
      ),
    );
    await screen.findByRole('button', { name: /运行提醒 2 · 测试范围/ });
    const region = await open();
    await within(region).findByRole('table');
    expect(within(region).getByLabelText('本次读取的提醒数量')).toHaveTextContent(
      '待处理0已恢复1已关闭0待证据2',
    );
    expect(
      within(region).queryByRole('heading', { name: repaired.message }),
    ).not.toBeInTheDocument();
    fireEvent.click(within(region).getByRole('button', { name: '全部记录' }));
    expect(await within(region).findByRole('heading', { name: repaired.message })).toBeVisible();
    expect(within(region).getByText('已显示 3 / 3 条 · 固定读取上下文')).toBeVisible();
    expect(screen.getByRole('button', { name: /运行提醒 2 · 测试范围/ })).toBeVisible();
  });
  it('hides both new subjects, their full IDs and account links on malformed 403 withdrawal', async () => {
    let denied = false;
    component(() =>
      denied
        ? new Response('<html>PRIVATE_CONFIRMATION</html>', { status: 403 })
        : jsonResponse(alertPage([comparisonItem(), maturityItem()])),
    );
    const region = await open();
    await within(region).findByRole('table');
    fireEvent.click(within(region).getByText('查看到期与评估修订依据'));
    expect(within(region).getByText('c'.repeat(64))).toBeVisible();
    denied = true;
    fireEvent.click(within(region).getByRole('button', { name: '刷新提醒列表' }));
    await within(region).findByRole('alert');
    expect(within(region).queryByRole('table')).not.toBeInTheDocument();
    expect(within(region).queryByRole('link')).not.toBeInTheDocument();
    expect(within(region).queryByText('c'.repeat(64))).not.toBeInTheDocument();
    expect(region).not.toHaveTextContent('PRIVATE_CONFIRMATION');
  });
});

describe('decision window notices preserve registration and historical meaning', () => {
  it.each(['waiting_input', 'blocked'])(
    'shows controlled %s evidence wait with readonly account navigation and full same-page references',
    async (source_status) => {
      const item = decisionItem();
      item.source_status = source_status;
      const { fetch } = component(() => jsonResponse(alertPage([item])));
      const region = await open();
      const row = (await within(region).findByRole('heading', { name: item.message })).closest(
        'li',
      )!;
      expect(within(row).getByText('等待输入', { exact: true })).toBeVisible();
      expect(row).toHaveAttribute('data-severity', 'info');
      for (const value of [
        item.decision_window!.decision_close,
        item.decision_window!.window_start,
        item.decision_window!.window_end,
        item.decision_window!.last_checked_at!,
        item.decision_window!.next_check_at!,
      ])
        expect(row.querySelector(`time[datetime="${value}"]`)).toBeVisible();
      expect(within(row).getByText(/原计划不等于已经执行/)).toBeVisible();
      expect(within(row).getByRole('link', { name: '查看账户' })).toHaveAttribute(
        'href',
        `/?page=simulation&simulation_scope=fixture&account=${item.object_id}`,
      );
      fireEvent.click(within(row).getByText('查看窗口登记与检查依据'));
      for (const value of [
        item.object_id,
        item.decision_window!.window_id,
        item.decision_window!.resume_fact_id,
        item.decision_window!.release_id,
      ])
        expect(
          within(row)
            .getAllByText(value, { exact: true })
            .some((node) => node.closest('details')?.open),
        ).toBe(true);
      expect(within(row).getByText('执行开盘 / 收盘')).toBeVisible();
      expect(within(row).queryByText('原始任务编号')).not.toBeInTheDocument();
      expect(within(row).queryByText('故障尝试', { exact: true })).not.toBeInTheDocument();
      expect(within(row).queryByText('检查尝试', { exact: true })).not.toBeInTheDocument();
      expect(within(row).queryByText('恢复尝试', { exact: true })).not.toBeInTheDocument();
      expect(fetch.mock.calls.every(([, init]) => init?.method === 'GET')).toBe(true);
    },
  );
  it('marks the expired unupdated registration as derived overdue, not persisted missed or no-trade', async () => {
    const item = decisionItem('DECISION_WINDOW_OVERDUE');
    item.source_status = 'waiting';
    item.decision_window!.last_checked_at = null;
    item.decision_window!.next_check_at = item.decision_window!.window_start;
    component(() => jsonResponse(alertPage([item])));
    const region = await open();
    const row = (await within(region).findByRole('heading', { name: item.message })).closest('li')!;
    expect(within(row).getByText('登记待更新', { exact: true })).toBeVisible();
    expect(row).toHaveAttribute('data-severity', 'warning');
    expect(
      within(row).getByText(/原窗口已结束，登记尚未更新；不是已经持久化的错过或未交易证明/),
    ).toBeVisible();
    expect(within(row).getByText(/最近检查 尚无检查记录/)).toBeVisible();
    expect(within(row).getByText(/原窗口结束参考/)).toBeVisible();
    expect(within(row).queryByText('历史错过', { exact: true })).not.toBeInTheDocument();
    expect(within(row).queryByText('本次无需下单', { exact: true })).not.toBeInTheDocument();
  });
  it('does not call a blocked registration an execution failure or offer a retry mutation', async () => {
    const item = decisionItem('DECISION_CHECK_BLOCKED');
    item.source_status = 'blocked';
    component(() => jsonResponse(alertPage([item])));
    const region = await open();
    const row = (await within(region).findByRole('heading', { name: item.message })).closest('li')!;
    expect(row).toHaveTextContent('检查阻断');
    expect(row).toHaveAttribute('data-severity', 'error');
    expect(row).toHaveTextContent('本提醒不补单、不重新执行');
    expect(within(row).queryByRole('button', { name: /重试|恢复|补单/ })).not.toBeInTheDocument();
    expect(within(row).queryByText('任务失败', { exact: true })).not.toBeInTheDocument();
  });
  it('keeps historical missed in all records but excludes it from current attention', async () => {
    const fresh = decisionItem();
    const missed = decisionItem('DECISION_WINDOW_MISSED', 1);
    component((url) =>
      jsonResponse(
        url.searchParams.get('status') === 'all'
          ? alertPage([fresh, missed])
          : alertPage([fresh], {
              counts: { active: 1, waiting: 1, recovered: 0, closed: 0 },
              attention: {
                ...testAttention([fresh]),
                counts: { active: 0, waiting: 1, historical_missed: 1 },
              },
            }),
      ),
    );
    await screen.findByRole('button', { name: /运行提醒 1 · 测试范围/ });
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '全部记录' }));
    const row = (await within(region).findByRole('heading', { name: missed.message })).closest(
      'li',
    )!;
    expect(within(row).getByText('非当前关注', { exact: true })).toBeVisible();
    expect(row).toHaveAttribute('data-current', 'false');
    expect(within(row).getByText(/历史错过 · 仍需核对；不能补做/)).toBeVisible();
    expect(within(row).getByText('暂无计划检查', { exact: true })).toBeVisible();
    expect(within(region).getByLabelText('本次读取的提醒数量')).toHaveTextContent(
      '待处理1已恢复0已关闭0待证据1',
    );
    expect(within(region).getByText(/顶部仅统计当前关注；历史错过独立保留/)).toBeVisible();
    fireEvent.click(within(row).getByText('查看窗口登记与检查依据'));
    expect(within(row).getByText(/已登记的历史错过不会因为新窗口成功而变成恢复/)).toBeVisible();
    expect(within(row).queryByText('恢复尝试', { exact: true })).not.toBeInTheDocument();
  });
  it.each(['submitted', 'no_trade'])(
    'preserves %s as the original registration and separately explains successor coverage',
    async (source_status) => {
      const item = decisionItem('DECISION_NEXT_COVERAGE_MISSING');
      item.source_status = source_status;
      component(() => jsonResponse(alertPage([item])));
      const region = await open();
      const row = (
        await within(region).findByRole('heading', { name: '当前后继窗口仍有登记缺口' })
      ).closest('li')!;
      expect(row).toHaveTextContent(
        source_status === 'submitted' ? '原窗口登记：已提交订单' : '原窗口登记：无需下单',
      );
      expect(
        within(row).getByText(/原窗口后续日历覆盖不足，该次推进未登记新窗口；不表示后来没有新窗口/),
      ).toBeVisible();
      expect(row).toHaveTextContent('不证明订单成交、资金释放，也不把后续缺口算作原结果失败');
      expect(within(row).getByText(/原检查参考时点不是缺口发现时间/)).toBeVisible();
      expect(within(row).getByText('暂无计划检查', { exact: true })).toBeVisible();
      fireEvent.click(within(row).getByText('查看窗口登记与检查依据'));
      expect(within(row).getByText(/后续覆盖提示的参考时间不是缺口发现时间/)).toBeVisible();
      expect(within(row).queryByText('原始订单编号', { exact: true })).not.toBeInTheDocument();
    },
  );
  it.each([403, 404])(
    'withdraws window IDs, plans and owner links on malformed refresh refusal %s',
    async (status) => {
      let denied = false;
      const item = decisionItem();
      component(() =>
        denied
          ? new Response('<html>PRIVATE_WINDOW</html>', { status })
          : jsonResponse(alertPage([item])),
      );
      const region = await open();
      await within(region).findByRole('heading', { name: item.message });
      fireEvent.click(within(region).getByText('查看窗口登记与检查依据'));
      expect(
        within(region).getAllByText(item.decision_window!.window_id, { exact: true }).at(-1),
      ).toBeVisible();
      denied = true;
      fireEvent.click(within(region).getByRole('button', { name: '刷新提醒列表' }));
      await within(region).findByRole('alert');
      expect(
        within(region).queryByText(item.decision_window!.window_id, { exact: true }),
      ).not.toBeInTheDocument();
      expect(within(region).queryByRole('link', { name: '查看账户' })).not.toBeInTheDocument();
      expect(region).not.toHaveTextContent('PRIVATE_WINDOW');
    },
  );
  it.each([403, 404])(
    'withdraws the complete pinned window list on malformed continuation refusal %s',
    async (status) => {
      const first = alertPage(
        Array.from({ length: 20 }, (_, index) => decisionItem('DECISION_WAITING_INPUT', index)),
        {
          counts: { active: 0, waiting: 21, recovered: 0, closed: 0 },
          filtered_count: 21,
          next_cursor: 'cGFnZS0y',
        },
      );
      component((url) =>
        url.searchParams.has('cursor') ? new Response('', { status }) : jsonResponse(first),
      );
      const region = await open();
      await within(region).findByText('已显示 20 / 21 条 · 固定读取上下文');
      fireEvent.click(within(region).getByRole('button', { name: '再加载 20 条提醒' }));
      await within(region).findByRole('alert');
      expect(region.querySelectorAll('.sys-alert-record')).toHaveLength(0);
      expect(within(region).queryByRole('link', { name: '查看账户' })).not.toBeInTheDocument();
    },
  );
  it('never appends changed window plans after 409; explicit refresh replaces the pinned context', async () => {
    let changed = false;
    const items = Array.from({ length: 20 }, (_, index) =>
      decisionItem('DECISION_WAITING_INPUT', index),
    );
    const first = alertPage(items, {
      counts: { active: 0, waiting: 21, recovered: 0, closed: 0 },
      filtered_count: 21,
      next_cursor: 'cGFnZS0y',
    });
    const revised = decisionItem('DECISION_CHECK_BLOCKED');
    revised.decision_window!.next_check_at = '2026-10-11T15:25:00Z';
    component((url) =>
      url.searchParams.has('cursor')
        ? failure('ALERTS_CONTEXT_CHANGED', 409)
        : jsonResponse(
            changed ? alertPage([revised], { checked_at: '2026-10-11T16:01:00Z' }) : first,
          ),
    );
    const region = await open();
    await within(region).findByText('已显示 20 / 21 条 · 固定读取上下文');
    fireEvent.click(within(region).getAllByText('查看窗口登记与检查依据')[0]);
    changed = true;
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 条提醒' }));
    await within(region).findByRole('alert');
    expect(region.querySelectorAll('.sys-alert-record')).toHaveLength(20);
    expect(within(region).getByRole('button', { name: '再加载 20 条提醒' })).toBeDisabled();
    expect(
      within(region).getAllByText(items[0].decision_window!.window_id, { exact: true }).at(-1),
    ).toBeVisible();
    fireEvent.click(within(region).getByRole('button', { name: '刷新提醒列表' }));
    await within(region).findByRole('heading', { name: revised.message });
    expect(region.querySelectorAll('.sys-alert-record')).toHaveLength(1);
    expect(within(region).getByText('已显示 1 / 1 条 · 固定读取上下文')).toBeVisible();
    expect(region.querySelector('time[datetime="2026-10-11T15:25:00Z"]')).toBeVisible();
  });
});

describe('system alerts app entry', () => {
  it('provides a compact real-scope reminder without adding primary navigation', async () => {
    app('real');
    expect(await screen.findByRole('button', { name: /运行提醒 0.*真实范围/ })).toBeVisible();
    expect(
      screen.getByRole('navigation', { name: '主导航' }).querySelectorAll('button'),
    ).toHaveLength(4);
    expect(screen.queryByRole('region', { name: '后台任务提醒' })).not.toBeInTheDocument();
  });

  it('never requests real alerts while the app is in demo mode', async () => {
    const fetch = app('fixture');
    expect(await screen.findByRole('button', { name: /运行提醒 0.*测试范围/ })).toBeVisible();
    const calls = fetch.mock.calls.filter(([url]) => String(url).includes('/system/alerts'));
    expect(calls.length).toBeGreaterThan(0);
    expect(
      calls.every(
        ([url]) => new URL(String(url), 'http://localhost').searchParams.get('scope') === 'fixture',
      ),
    ).toBe(true);
  });

  it('does not derive alert scope from the independent simulation scope query', async () => {
    window.history.replaceState(null, '', '/?page=market&simulation_scope=fixture');
    const fetch = app('real');
    await screen.findByRole('button', { name: /运行提醒 0.*真实范围/ });
    expect(
      fetch.mock.calls
        .filter(([url]) => String(url).includes('/system/alerts'))
        .every(
          ([url]) => new URL(String(url), 'http://localhost').searchParams.get('scope') === 'real',
        ),
    ).toBe(true);
  });

  it('keeps the app navigation usable when the alerts request is unresolved', async () => {
    const service = createTestService();
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
        String(input).includes('/system/alerts')
          ? new Promise<Response>(() => {})
          : service.fetch(input, init),
      ),
    );
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    clients.push(client);
    sessionStorage.setItem('laicai.mode', JSON.stringify('demo'));
    render(
      <QueryClientProvider client={client}>
        <App />
      </QueryClientProvider>,
    );
    expect(screen.getByRole('button', { name: /运行提醒 读取中/ })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: '策略' }));
    expect(await screen.findByRole('heading', { name: '让每一次判断，都有依据。' })).toBeVisible();
  });
});

describe('same-page scoped task alerts', () => {
  it.each([
    { status: 403, body: '', format: 'empty' },
    { status: 403, body: '<html>PRIVATE_DENIAL_TOKEN</html>', format: 'html' },
    { status: 404, body: '', format: 'empty' },
    { status: 404, body: '<html>PRIVATE_DENIAL_TOKEN</html>', format: 'html' },
  ])(
    'withdraws cached account diagnostics on refresh malformed access $status $format',
    async ({ status, body }) => {
      let denied = false;
      const item = jobItem('account_valuation');
      component(() => (denied ? new Response(body, { status }) : jsonResponse(alertPage([item]))));
      const region = await open();
      await within(region).findByRole('heading', { name: item.message });
      fireEvent.click(within(region).getByText('查看最近检查依据'));
      expect(within(region).getByText(item.object_id, { exact: true })).toBeVisible();
      denied = true;
      fireEvent.click(within(region).getByRole('button', { name: '刷新提醒列表' }));
      expect(await within(region).findByRole('alert')).toHaveTextContent('不允许读取此范围');
      expect(region.querySelectorAll('.sys-alert-record')).toHaveLength(0);
      expect(region.querySelector('.sys-alert-account-job')).toBeNull();
      expect(within(region).queryByText(item.object_id, { exact: true })).not.toBeInTheDocument();
      expect(within(region).queryByRole('link', { name: '查看账户' })).not.toBeInTheDocument();
      expect(within(region).queryByText('检查版本 r5 / 当前版本 r7')).not.toBeInTheDocument();
      expect(region).not.toHaveTextContent('PRIVATE_DENIAL_TOKEN');
    },
  );
  it.each([
    { status: 403, body: '', format: 'empty' },
    { status: 403, body: '<html>PRIVATE_DENIAL_TOKEN</html>', format: 'html' },
    { status: 404, body: '', format: 'empty' },
    { status: 404, body: '<html>PRIVATE_DENIAL_TOKEN</html>', format: 'html' },
  ])(
    'withdraws cached account diagnostics on append malformed access $status $format',
    async ({ status, body }) => {
      const item = jobItem('corporate_action');
      const first = alertPage(
        [item, ...Array.from({ length: 19 }, (_, index) => alertItem(index + 1))],
        {
          counts: { active: 21, recovered: 0, closed: 0, waiting: 0 },
          filtered_count: 21,
          next_cursor: 'cGFnZS0y',
        },
      );
      component((url) =>
        url.searchParams.has('cursor') ? new Response(body, { status }) : jsonResponse(first),
      );
      const region = await open();
      await within(region).findByRole('heading', { name: item.message });
      fireEvent.click(within(region).getByText('查看最近检查依据'));
      expect(within(region).getByText(item.object_id, { exact: true })).toBeVisible();
      fireEvent.click(within(region).getByRole('button', { name: '再加载 20 条提醒' }));
      expect(await within(region).findByRole('alert')).toHaveTextContent('不允许读取此范围');
      expect(region.querySelectorAll('.sys-alert-record')).toHaveLength(0);
      expect(within(region).queryByText(item.object_id, { exact: true })).not.toBeInTheDocument();
      expect(within(region).queryByRole('link', { name: '查看账户' })).not.toBeInTheDocument();
      expect(region.querySelector('.sys-alert-account-job')).toBeNull();
      expect(
        within(region).queryByRole('button', { name: '再加载 20 条提醒' }),
      ).not.toBeInTheDocument();
      expect(region).not.toHaveTextContent('PRIVATE_DENIAL_TOKEN');
    },
  );
  it.each(['corporate_action', 'account_valuation'] as const)(
    'shows %s as a current diagnostic, not a failure attempt or recovery history',
    async (kind) => {
      const item = jobItem(kind);
      component(() => jsonResponse(alertPage([item])));
      const region = await open();
      await within(region).findByRole('heading', { name: item.message });
      const row = region.querySelector('.sys-alert-record')! as HTMLElement;
      expect(row).toHaveTextContent('最近检查');
      expect(row).toHaveTextContent('检查版本 r5 / 当前版本 r7');
      expect(
        within(row).getByText('当前账户已变化，最近检查结果不代表当前版本已核验。'),
      ).toBeVisible();
      expect(row.querySelector('.sys-alert-account-job')).toHaveAttribute(
        'data-revision-stale',
        'true',
      );
      expect(row).toHaveTextContent('计划不等于已经执行');
      expect(row).toHaveTextContent('不证明公司行动已入账或估值已经完成');
      expect(within(row).getByRole('link', { name: '查看账户' })).toHaveAttribute(
        'href',
        `/?page=simulation&simulation_scope=fixture&account=${item.object_id}`,
      );
      fireEvent.click(within(row).getByText('查看最近检查依据'));
      expect(within(row).getByText(item.object_id, { exact: true })).toBeVisible();
      expect(within(row).getByText('可见策略账户')).toBeVisible();
      expect(within(row).queryByText('原始任务编号')).not.toBeInTheDocument();
      expect(within(row).queryByText('故障尝试')).not.toBeInTheDocument();
      expect(within(row).queryByText('检查尝试')).not.toBeInTheDocument();
      expect(within(row).queryByText('恢复依据')).not.toBeInTheDocument();
    },
  );
  it('labels benchmark revisions as the actual independent side rather than the visible owner revision', async () => {
    const item = jobItem('account_valuation');
    item.account_job!.account_role = 'benchmark';
    component(() => jsonResponse(alertPage([item])));
    const region = await open();
    expect(await within(region).findByText('独立基准账户诊断')).toBeVisible();
    expect(
      within(region).getByText('上述版本属于独立基准侧，不是可见策略账户版本。'),
    ).toBeVisible();
    expect(within(region).getByRole('link', { name: '查看账户' })).toHaveAttribute(
      'href',
      expect.stringContaining(`account=${item.object_id}`),
    );
  });
  it('keeps equal revisions neutral rather than claiming successful valuation or whole-system health', async () => {
    const item = jobItem('corporate_action');
    item.account_job!.last_seen_revision = 7;
    component(() => jsonResponse(alertPage([item])));
    const region = await open();
    expect(
      await within(region).findByText('检查版本与当前版本一致；诊断仍以最近检查时点为准。'),
    ).toBeVisible();
    expect(region.querySelector('.sys-alert-account-job')).toHaveAttribute(
      'data-revision-stale',
      'false',
    );
    expect(within(region).queryByText('已完成估值', { exact: true })).not.toBeInTheDocument();
  });
  it('counts account input waiting independently from active errors without changing the open filter', async () => {
    const waiting = jobItem('account_valuation', {
      state: 'waiting',
      severity: 'info',
      reason_code: 'ACCOUNT_JOB_WAITING_INPUT',
      source_status: 'incomplete',
    });
    component(() => jsonResponse(alertPage([jobItem('corporate_action'), waiting])));
    await screen.findByRole('button', { name: '运行提醒 2 · 测试范围' });
    const region = await open();
    await within(region).findByRole('heading', { name: waiting.message });
    expect(within(region).getByLabelText('本次读取的提醒数量')).toHaveTextContent(
      '待处理1已恢复0已关闭0待证据1',
    );
    expect(
      region.querySelectorAll('.sys-alert-record[data-state="waiting"][data-severity="info"]'),
    ).toHaveLength(1);
    expect(within(region).getByText('估值输入不完整')).not.toBeVisible();
    fireEvent.click(within(region).getAllByText('查看最近检查依据')[1]);
    expect(within(region).getByText('估值输入不完整')).toBeVisible();
  });
  it('retains old diagnostics with an explicit old-reading warning on 503, then hides them on isolation refusal', async () => {
    let status = 200;
    const item = jobItem('account_valuation');
    component(() =>
      status === 200
        ? jsonResponse(alertPage([item]))
        : failure(
            status === 403 ? 'ALERTS_FIXTURE_ISOLATION_REQUIRED' : 'ALERTS_UNAVAILABLE',
            status,
          ),
    );
    const region = await open();
    await within(region).findByRole('heading', { name: item.message });
    status = 503;
    fireEvent.click(within(region).getByRole('button', { name: '刷新提醒列表' }));
    expect(await within(region).findByRole('alert')).toHaveTextContent('旧记录，不代表当前状态');
    expect(within(region).getByRole('heading', { name: item.message })).toBeVisible();
    status = 403;
    fireEvent.click(within(region).getByRole('button', { name: '刷新提醒列表' }));
    await waitFor(() =>
      expect(within(region).getByRole('alert')).toHaveTextContent('独立测试数据库'),
    );
    expect(within(region).queryByRole('heading', { name: item.message })).not.toBeInTheDocument();
    expect(within(region).queryByRole('link', { name: '查看账户' })).not.toBeInTheDocument();
    expect(screen.queryByText('private-token-do-not-render')).not.toBeInTheDocument();
  });
  it('distinguishes evidence waiting from failure and includes it in the open top count', async () => {
    const item = alertItem(0, {
      kind: 'order_confirmation',
      state: 'waiting',
      severity: 'info',
      reason_code: 'CONFIRMATION_WAITING_EVIDENCE',
      source_status: 'waiting_evidence',
      confirmation: {
        account_id: 'b1234567-1234-1234-1234-123456789abc',
        account_role: 'strategy',
        order_id: 'a'.repeat(64),
        due_at: '2026-10-11T14:59:00Z',
        next_attempt_at: '2026-10-11T17:00:00Z',
      },
    });
    const { fetch } = component(() => jsonResponse(alertPage([item])));
    await screen.findByRole('button', { name: '运行提醒 1 · 测试范围' });
    const region = await open();
    await within(region).findByRole('heading', { name: item.message });
    const row = region.querySelector('.sys-alert-record')! as HTMLElement;
    expect(row).toHaveAttribute('data-state', 'waiting');
    expect(within(row).getByText('待证据', { exact: true })).toBeVisible();
    expect(within(row).getByText('信息', { exact: true })).toBeVisible();
    expect(within(row).queryByText('错误', { exact: true })).not.toBeInTheDocument();
    expect(within(row).getByText(/计划不等于已经执行/)).toBeVisible();
    expect(within(row).getByText(/不证明订单成交或资金已释放/)).toBeVisible();
    expect(within(region).getByLabelText('本次读取的提醒数量')).toHaveTextContent(
      '待处理0已恢复0已关闭0待证据1',
    );
    const link = within(row).getByRole('link', { name: '查看账户' });
    expect(link).toHaveAttribute(
      'href',
      '/?page=simulation&simulation_scope=fixture&account=b1234567-1234-1234-1234-123456789abc',
    );
    expect(link).not.toHaveAttribute('target');
    fireEvent.click(within(row).getByText('查看任务依据'));
    expect(within(row).getByText('检查尝试')).toBeVisible();
    expect(within(row).queryByText('故障尝试')).not.toBeInTheDocument();
    expect(within(row).getByText(item.confirmation!.account_id, { exact: true })).toBeVisible();
    expect(within(row).getByText(item.confirmation!.order_id, { exact: true })).toBeVisible();
    expect(fetch.mock.calls.every(([, init]) => init?.method === 'GET')).toBe(true);
  });
  it('links a benchmark confirmation only to the visible strategy account and qualifies recovery', async () => {
    const item = alertItem(0, {
      kind: 'order_confirmation',
      state: 'recovered',
      source_status: 'succeeded',
      confirmation: {
        account_id: 'b1234567-1234-1234-1234-123456789abc',
        account_role: 'benchmark',
        order_id: 'a'.repeat(64),
        due_at: '2026-10-11T14:59:00Z',
        next_attempt_at: null,
      },
      recovery: {
        occurred_at: '2026-10-11T15:30:00Z',
        attempt: 2,
        message: '同一确认任务后续尝试已结束。',
      },
    });
    component((url) =>
      jsonResponse(url.searchParams.get('status') === 'all' ? alertPage([item]) : alertPage()),
    );
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '全部记录' }));
    expect(await within(region).findByText('独立基准确认')).toBeVisible();
    expect(within(region).getByRole('link', { name: '查看账户' })).toHaveAttribute(
      'href',
      expect.stringContaining('account=b1234567'),
    );
    fireEvent.click(within(region).getByText('查看任务依据与恢复记录'));
    expect(within(region).getByText(/仅表示任务尝试结束，不证明成交或资金释放/)).toBeVisible();
  });
  it('hides old confirmation links and bindings when exact fixture isolation is refused', async () => {
    let denied = false;
    const item = alertItem(0, {
      kind: 'order_confirmation',
      confirmation: {
        account_id: 'b1234567-1234-1234-1234-123456789abc',
        account_role: 'strategy',
        order_id: 'a'.repeat(64),
        due_at: '2026-10-11T14:59:00Z',
        next_attempt_at: '2026-10-11T17:00:00Z',
      },
    });
    component(() =>
      denied ? failure('ALERTS_FIXTURE_ISOLATION_REQUIRED', 403) : jsonResponse(alertPage([item])),
    );
    const region = await open();
    await within(region).findByRole('link', { name: '查看账户' });
    denied = true;
    fireEvent.click(within(region).getByRole('button', { name: '刷新提醒列表' }));
    expect(await within(region).findByRole('alert')).toHaveTextContent('独立测试数据库');
    expect(within(region).queryByRole('link', { name: '查看账户' })).not.toBeInTheDocument();
    expect(within(region).queryByText(item.confirmation!.account_id)).not.toBeInTheDocument();
    expect(within(region).queryByText(/本次读取未发现/)).not.toBeInTheDocument();
  });
  it('shows scan attention even with zero task incidents without changing task counts', async () => {
    const scans = scanPage('real');
    scans.items[0] = {
      key: 'market_collection',
      state: 'late',
      last_scan: '2026-10-13T07:56:00Z',
      reason_code: 'SCAN_OVERDUE',
      execution_scope: 'real',
      started_at: '2026-10-13T07:55:59Z',
      outcome: 'returned',
    };
    component(
      () => jsonResponse(alertPage([], { scope: 'real' })),
      'real',
      () => jsonResponse(scans),
    );
    const trigger = await screen.findByRole('button', {
      name: '运行提醒 0 · 真实范围 · 扫描待核对',
    });
    expect(trigger).toHaveAttribute('data-attention', 'true');
    expect(trigger).toHaveTextContent('扫描待核对');
    expect(trigger.querySelector('.sys-alerts-trigger-count')).toHaveTextContent('0!');
    const region = await open();
    fireEvent.click(within(region).getByText('查看全部 15 项扫描与判定依据'));
    expect(await within(region).findByText('扫描已超时')).toBeVisible();
    expect(within(region).getByLabelText('本次读取的提醒数量')).toHaveTextContent(
      '待处理0已恢复0已关闭0待证据0',
    );
    expect(within(region).queryByText('已恢复扫描')).not.toBeInTheDocument();
  });

  it('does not silently show a quiet zero while the initial scans request hangs', async () => {
    const pendingScans = deferred();
    component(
      () => jsonResponse(alertPage([], { scope: 'real' })),
      'real',
      () => pendingScans.promise,
    );
    const trigger = await screen.findByRole('button', {
      name: '运行提醒 0 · 真实范围 · 扫描读取中',
    });
    expect(trigger).toHaveAttribute('data-attention', 'true');
    expect(trigger).toHaveTextContent('扫描读取中');
    expect(screen.getByRole('button', { name: '继续使用当前页面' })).toBeEnabled();
  });

  it.each(['dispatch_errors', 'raised', 'configuration_mismatch'] as const)(
    'shows %s scan attention with task count still zero and no invented recovery',
    async (cause) => {
      const scans = scanPage('real');
      if (cause === 'configuration_mismatch') {
        scans.configuration_match = 'mismatch';
        Object.assign(scans.items[0], {
          state: 'invalid',
          reason_code: 'SCAN_CONFIGURATION_MISMATCH',
          started_at: null,
          last_scan: null,
          outcome: null,
        });
      } else {
        Object.assign(
          scans.items[2],
          cause === 'raised'
            ? { state: 'failed', reason_code: 'SCAN_RAISED', outcome: 'raised' }
            : { outcome: 'dispatch_errors' },
        );
      }
      component(
        () => jsonResponse(alertPage([], { scope: 'real' })),
        'real',
        () => jsonResponse(scans),
      );
      const trigger = await screen.findByRole('button', {
        name: '运行提醒 0 · 真实范围 · 扫描待核对',
      });
      expect(trigger).toHaveAttribute('data-attention', 'true');
      expect(trigger.querySelector('.sys-alerts-trigger-count')).toHaveTextContent('0!');
      const region = await open();
      expect(await within(region).findByLabelText('本次读取的提醒数量')).toHaveTextContent(
        '待处理0已恢复0已关闭0待证据0',
      );
      expect(within(region).getByLabelText('后台扫描汇总')).toHaveTextContent('待核对1');
      expect(within(region).queryByText('已恢复扫描')).not.toBeInTheDocument();
    },
  );

  it('keeps only pending/running scans neutral without calling them completed or changing task zero', async () => {
    const scans = scanPage('real');
    scans.cycle_started_at = '2026-10-13T07:59:00Z';
    Object.assign(scans.items[0], {
      state: 'pending',
      reason_code: 'SCAN_PENDING',
      started_at: null,
      last_scan: null,
      outcome: null,
    });
    Object.assign(scans.items[1], {
      state: 'running',
      reason_code: 'SCAN_RUNNING',
      last_scan: null,
      outcome: null,
    });
    component(
      () => jsonResponse(alertPage([], { scope: 'real' })),
      'real',
      () => jsonResponse(scans),
    );
    const trigger = await screen.findByRole('button', {
      name: '运行提醒 0 · 真实范围',
    });
    expect(trigger).toHaveAttribute('data-attention', 'false');
    const region = await open();
    expect(within(region).getByLabelText('后台扫描汇总')).toHaveTextContent(
      '近期完成13待扫/进行中2待核对0未安排0',
    );
    expect(await within(region).findByLabelText('本次读取的提醒数量')).toHaveTextContent(
      '待处理0已恢复0已关闭0待证据0',
    );
  });

  it('keeps scan refresh independent from an expanded fixed task pagination context', async () => {
    let scanCalls = 0;
    const { fetch } = component(
      (url) => jsonResponse(url.searchParams.has('cursor') ? pagedLast() : pagedFirst()),
      'fixture',
      () => {
        scanCalls += 1;
        return jsonResponse(scanPage('fixture'));
      },
    );
    const region = await open();
    await within(region).findByText('已显示 20 / 21 条 · 固定读取上下文');
    const evidence = within(region).getAllByText('查看任务依据')[0].closest('details')!;
    fireEvent.click(evidence.querySelector('summary')!);
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 条提醒' }));
    await within(region).findByText('已显示 21 / 21 条 · 固定读取上下文');
    const taskCalls = fetch.mock.calls.filter(([url]) =>
      String(url).includes('/system/alerts'),
    ).length;
    fireEvent.click(within(region).getByRole('button', { name: '刷新扫描状态' }));
    await waitFor(() => expect(scanCalls).toBe(2));
    expect(fetch.mock.calls.filter(([url]) => String(url).includes('/system/alerts'))).toHaveLength(
      taskCalls,
    );
    expect(evidence).toHaveAttribute('open');
    expect(within(region).getByText('已显示 21 / 21 条 · 固定读取上下文')).toBeVisible();
  });

  it('keeps scan 404 local while task records and page navigation remain usable', async () => {
    component(
      () => jsonResponse(alertPage([alertItem()])),
      'fixture',
      () => failure('PRIVATE_TOKEN', 404),
    );
    const region = await open();
    expect(await within(region).findByText(/尚未提供扫描状态/)).toBeVisible();
    expect(
      await within(region).findByRole('heading', { name: '行情来源暂不可用 0' }),
    ).toBeVisible();
    expect(screen.getByRole('button', { name: '继续使用当前页面' })).toBeEnabled();
    expect(screen.queryByText('private-token-do-not-render')).not.toBeInTheDocument();
  });

  it('revokes top-level recent scan status on expiration without altering zero task counts', async () => {
    vi.useFakeTimers();
    let now = 0;
    vi.spyOn(performance, 'now').mockImplementation(() => now);
    const scans = scanPage('real');
    scans.items[0].last_scan = '2026-10-13T07:57:30Z';
    scans.items[0].started_at = '2026-10-13T07:57:00Z';
    scans.expires_at = '2026-10-13T08:00:30Z';
    component(
      () => jsonResponse(alertPage([], { scope: 'real' })),
      'real',
      () => jsonResponse(scans),
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(screen.getByRole('button', { name: '运行提醒 0 · 真实范围' })).toHaveAttribute(
      'data-attention',
      'false',
    );
    now = 30_000;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    expect(
      screen.getByRole('button', { name: '运行提醒 0 · 真实范围 · 扫描待核对' }),
    ).toHaveAttribute('data-attention', 'true');
    fireEvent.click(screen.getByRole('button', { name: /运行提醒 0/ }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    const region = screen.getByRole('region', { name: '后台任务提醒' });
    expect(within(region).getByText(/扫描读取已过期/)).toBeVisible();
    expect(within(region).queryByText('近期扫描')).not.toBeInTheDocument();
  });

  it('opens below core content with explicit coverage and focuses the heading, then restores trigger focus', async () => {
    const scroll = vi.fn();
    Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', {
      configurable: true,
      value: scroll,
    });
    component(() => jsonResponse(alertPage()));
    const trigger = await screen.findByRole('button', { name: /运行提醒 0/ });
    expect(screen.queryByRole('region')).not.toBeInTheDocument();
    fireEvent.click(trigger);
    const region = await screen.findByRole('region', { name: '后台任务提醒' });
    const heading = within(region).getByRole('heading', { name: '后台任务提醒' });
    expect(heading).toHaveFocus();
    expect(scroll).toHaveBeenCalled();
    expect(document.getElementById('system-alerts-host')).toContainElement(region);
    expect(
      document.querySelector('main')!.compareDocumentPosition(region) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(
      within(region).getByText(
        /双侧比较的当前诊断，以及预测到期与评估修订、决策窗口登记；决策关注核验当前账户控制与登记/,
      ),
    ).toBeVisible();
    expect(within(region).getByText(/TEST 合成任务范围/)).toBeVisible();
    expect(await within(region).findByText(/这不代表整个系统正常/)).toBeVisible();
    screen.getByRole('button', { name: '继续使用当前页面' }).focus();
    fireEvent.click(trigger);
    expect(heading).toHaveFocus();
    expect(scroll).toHaveBeenCalledTimes(2);
    fireEvent.click(within(region).getByRole('button', { name: '收起提醒' }));
    expect(screen.queryByRole('region')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('shows core incident facts and expands original task evidence only inline', async () => {
    const { fetch } = component(() => jsonResponse(alertPage([alertItem()])));
    const region = await open();
    const title = await within(region).findByRole('heading', { name: '行情来源暂不可用 0' });
    expect(title).toBeVisible();
    expect(within(region).getByText('TEST:abc123')).toBeVisible();
    expect(within(region).getByText('检查来源状态并等待下一次重试。')).toBeVisible();
    const summary = within(region).getByText('查看任务依据');
    const details = summary.closest('details')!;
    expect(details).not.toHaveAttribute('open');
    fireEvent.click(summary);
    expect(details).toHaveAttribute('open');
    expect(within(region).getByText('a1234567-1234-1234-1234-123456789abc')).toBeVisible();
    expect(within(region).getByText('SOURCE_TEMPORARILY_UNAVAILABLE')).toBeVisible();
    expect(
      fetch.mock.calls.every(([, init]) => init?.method === 'GET' && init.body === undefined),
    ).toBe(true);
    expect(region.querySelector('a')).toBeNull();
  });

  it('switches to all states, retaining recovery evidence and not calling cancelled tasks recovered', async () => {
    const recovery = alertItem(0, {
      state: 'recovered',
      source_status: 'succeeded',
      recovery: {
        occurred_at: '2026-10-11T15:30:00Z',
        attempt: 2,
        message: '同一任务后续尝试成功。',
      },
    });
    const closed = alertItem(1, { state: 'closed', source_status: 'cancelled' });
    const { fetch } = component((url) =>
      jsonResponse(
        url.searchParams.get('status') === 'all' ? alertPage([recovery, closed]) : alertPage(),
      ),
    );
    const region = await open();
    fireEvent.click(within(region).getByRole('button', { name: '全部记录' }));
    const all = within(region).getByRole('button', { name: '全部记录' });
    expect(all).toHaveAttribute('aria-pressed', 'true');
    await within(region).findByText('已显示 2 / 2 条 · 固定读取上下文');
    fireEvent.click(within(region).getByText('查看任务依据与恢复记录'));
    expect(within(region).getByText('同一任务第 2 次成功尝试')).toBeVisible();
    expect(within(region).getByText('同一任务后续尝试成功。')).toBeVisible();
    fireEvent.click(within(region).getByText('查看任务依据'));
    expect(within(region).getByText('任务在故障后被取消；关闭不等于成功恢复。')).toBeVisible();
    expect(
      fetch.mock.calls.every(
        ([url]) => new URL(String(url), 'http://localhost').searchParams.get('scope') === 'fixture',
      ),
    ).toBe(true);
  });

  it('appends exactly one fixed-context page without closing expanded evidence', async () => {
    const { fetch } = component((url) =>
      jsonResponse(url.searchParams.has('cursor') ? pagedLast() : pagedFirst()),
    );
    const region = await open();
    await within(region).findByText('已显示 20 / 21 条 · 固定读取上下文');
    const detail = within(region).getAllByText('查看任务依据')[0].closest('details')!;
    fireEvent.click(detail.querySelector('summary')!);
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 条提醒' }));
    expect(await within(region).findByText('已显示 21 / 21 条 · 固定读取上下文')).toBeVisible();
    expect(detail).toHaveAttribute('open');
    expect(
      within(region).queryByRole('button', { name: '再加载 20 条提醒' }),
    ).not.toBeInTheDocument();
    expect(
      fetch.mock.calls.filter(([url]) => String(url).includes('cursor=cGFnZS0y')),
    ).toHaveLength(1);
    expect(
      within(region)
        .getByText(/以下固定读取截至/)
        .querySelectorAll('time[datetime="2026-10-11T16:00:00Z"]'),
    ).toHaveLength(1);
  });

  it('keeps old records on 409, blocks mixing pages, and refreshes to a new context', async () => {
    let refreshed = false;
    const { fetch } = component((url) =>
      url.searchParams.has('cursor')
        ? failure('ALERTS_CONTEXT_CHANGED', 409)
        : jsonResponse(
            refreshed
              ? alertPage([alertItem(30)], { checked_at: '2026-10-11T17:00:00Z' })
              : pagedFirst(),
          ),
    );
    const region = await open();
    await within(region).findByText('已显示 20 / 21 条 · 固定读取上下文');
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 条提醒' }));
    expect(await within(region).findByRole('alert')).toHaveTextContent('后台任务状态已变化');
    expect(within(region).getByRole('alert')).toHaveTextContent('旧记录，不代表当前状态');
    expect(within(region).getByRole('heading', { name: '行情来源暂不可用 0' })).toBeVisible();
    expect(within(region).getByRole('button', { name: '再加载 20 条提醒' })).toBeDisabled();
    expect(screen.queryByText('private-token-do-not-render')).not.toBeInTheDocument();
    refreshed = true;
    fireEvent.click(within(region).getByRole('button', { name: '刷新提醒列表' }));
    expect(
      await within(region).findByRole('heading', { name: '行情来源暂不可用 30' }),
    ).toBeVisible();
    expect(
      within(region).queryByRole('heading', { name: '行情来源暂不可用 0' }),
    ).not.toBeInTheDocument();
    expect(within(region).queryByRole('alert')).not.toBeInTheDocument();
    expect(fetch.mock.calls.filter(([url]) => String(url).includes('cursor='))).toHaveLength(1);
  });

  it.each(['duplicate', 'changed-time'] as const)(
    'rejects %s pagination without merging any untrusted row',
    async (kind) => {
      const next = pagedLast();
      if (kind === 'duplicate') next.items[0] = alertItem(0);
      else next.checked_at = '2026-10-11T17:00:00Z';
      component((url) => jsonResponse(url.searchParams.has('cursor') ? next : pagedFirst()));
      const region = await open();
      await within(region).findByText('已显示 20 / 21 条 · 固定读取上下文');
      fireEvent.click(within(region).getByRole('button', { name: '再加载 20 条提醒' }));
      expect(await within(region).findByRole('alert')).toHaveTextContent('提醒响应未通过核验');
      expect(within(region).queryByText(/固定读取上下文/)).not.toBeInTheDocument();
      expect(
        within(region).queryByRole('heading', { name: '行情来源暂不可用 0' }),
      ).not.toBeInTheDocument();
      expect(
        within(region).queryByRole('heading', { name: '行情来源暂不可用 20' }),
      ).not.toBeInTheDocument();
    },
  );

  it('retains old rows on refresh failure and marks the top status as unverified rather than zero', async () => {
    let failed = false;
    component(() => (failed ? failure() : jsonResponse(alertPage([alertItem()]))));
    const region = await open();
    await within(region).findByRole('heading', { name: '行情来源暂不可用 0' });
    failed = true;
    fireEvent.click(within(region).getByRole('button', { name: '刷新提醒列表' }));
    expect(await within(region).findByRole('alert')).toHaveTextContent('旧记录，不代表当前状态');
    expect(within(region).getByRole('heading', { name: '行情来源暂不可用 0' })).toBeVisible();
    expect(await screen.findByRole('button', { name: /运行提醒 待核对.*更新失败/ })).toBeVisible();
    expect(screen.queryByText(/整个系统正常$/, { exact: true })).not.toBeInTheDocument();
  });

  it.each([403, 404])(
    'hides previously loaded records when access is withdrawn with %i',
    async (status) => {
      let failed = false;
      component(() =>
        failed ? failure('SCOPE_UNAVAILABLE', status) : jsonResponse(alertPage([alertItem()])),
      );
      const region = await open();
      await within(region).findByRole('heading', { name: '行情来源暂不可用 0' });
      fireEvent.click(within(region).getByText('查看任务依据'));
      failed = true;
      fireEvent.click(within(region).getByRole('button', { name: '刷新提醒列表' }));
      expect(await within(region).findByRole('alert')).toHaveTextContent('不允许读取此范围');
      expect(
        within(region).queryByRole('heading', { name: '行情来源暂不可用 0' }),
      ).not.toBeInTheDocument();
      expect(
        within(region).queryByText('a1234567-1234-1234-1234-123456789abc'),
      ).not.toBeInTheDocument();
      expect(region.querySelector('.sys-alert-record dd')).toBeNull();
    },
  );

  it('does not resurrect withdrawn page records while a replacement refresh is still pending', async () => {
    const pending = deferred();
    let refreshing = false;
    component((url) => {
      if (url.searchParams.has('cursor')) return failure('SCOPE_UNAVAILABLE', 403);
      // List and compact-summary GETs have independent response bodies.
      return refreshing
        ? pending.promise.then((response) => response.clone())
        : jsonResponse(pagedFirst());
    });
    const region = await open();
    await within(region).findByRole('heading', { name: '行情来源暂不可用 0' });
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 条提醒' }));
    await within(region).findByRole('alert');
    expect(
      within(region).queryByRole('heading', { name: '行情来源暂不可用 0' }),
    ).not.toBeInTheDocument();
    refreshing = true;
    fireEvent.click(within(region).getByRole('button', { name: '刷新提醒列表' }));
    expect(
      within(region).queryByRole('heading', { name: '行情来源暂不可用 0' }),
    ).not.toBeInTheDocument();
    await act(async () => {
      pending.resolve(jsonResponse(alertPage()));
    });
    expect(await within(region).findByText(/本次读取未发现当前关注/)).toBeVisible();
  });

  it('keeps existing fixed pages on a network pagination failure and permits a safe retry', async () => {
    let failed = true;
    component((url) => {
      if (!url.searchParams.has('cursor')) return jsonResponse(pagedFirst());
      return failed
        ? Promise.reject(new TypeError('private network error'))
        : jsonResponse(pagedLast());
    });
    const region = await open();
    await within(region).findByText('已显示 20 / 21 条 · 固定读取上下文');
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 条提醒' }));
    expect(await within(region).findByRole('alert')).toHaveTextContent('这不代表后台没有异常');
    expect(within(region).getByRole('button', { name: '再加载 20 条提醒' })).toBeEnabled();
    failed = false;
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 条提醒' }));
    expect(await within(region).findByText('已显示 21 / 21 条 · 固定读取上下文')).toBeVisible();
    expect(within(region).queryByRole('alert')).not.toBeInTheDocument();
  });

  it('aborts continuation on scope change and never displays the late previous scope response', async () => {
    const pending = deferred();
    let signal: AbortSignal | undefined;
    const view = component((url, init) => {
      if (url.searchParams.has('cursor')) {
        signal = init?.signal as AbortSignal;
        return pending.promise;
      }
      return jsonResponse(
        url.searchParams.get('scope') === 'real'
          ? alertPage([alertItem(30, { instrument_id: 'SH:510300' })], { scope: 'real' })
          : pagedFirst(),
      );
    });
    const region = await open();
    await within(region).findByText('已显示 20 / 21 条 · 固定读取上下文');
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 条提醒' }));
    await waitFor(() => expect(signal).toBeDefined());
    view.switchScope('real');
    expect(signal!.aborted).toBe(true);
    expect(screen.queryByRole('region')).not.toBeInTheDocument();
    await act(async () => {
      pending.resolve(jsonResponse(pagedLast()));
    });
    const nextRegion = await open();
    expect(await within(nextRegion).findByText('SH:510300')).toBeVisible();
    expect(within(nextRegion).queryByText('TEST:abc123')).not.toBeInTheDocument();
    expect(
      within(nextRegion).queryByRole('heading', { name: '行情来源暂不可用 20' }),
    ).not.toBeInTheDocument();
  });

  it('aborts pending first-page reads on filter change and ignores their late result', async () => {
    const pending = deferred();
    let calls = 0;
    let signal: AbortSignal | undefined;
    component((url, init) => {
      if (url.searchParams.get('status') === 'all') return jsonResponse(alertPage());
      calls += 1;
      if (calls === 1) return jsonResponse(alertPage());
      signal = init?.signal as AbortSignal;
      return pending.promise;
    });
    const region = await open();
    await waitFor(() => expect(signal).toBeDefined());
    expect(within(region).getByRole('status', { name: '' })).toHaveTextContent(
      '其他页面功能仍可使用',
    );
    fireEvent.click(within(region).getByRole('button', { name: '全部记录' }));
    expect(signal!.aborted).toBe(true);
    await act(async () => {
      pending.resolve(jsonResponse(alertPage([alertItem()])));
    });
    expect(await within(region).findByText(/本次读取没有后台任务提醒记录/)).toBeVisible();
    expect(
      within(region).queryByRole('heading', { name: '行情来源暂不可用 0' }),
    ).not.toBeInTheDocument();
  });

  it('cancels pending pagination before refreshing and keeps the new context only', async () => {
    const pending = deferred();
    let refreshed = false;
    let signal: AbortSignal | undefined;
    component((url, init) => {
      if (url.searchParams.has('cursor')) {
        signal = init?.signal as AbortSignal;
        return pending.promise;
      }
      return jsonResponse(
        refreshed
          ? alertPage([alertItem(30)], { checked_at: '2026-10-11T17:00:00Z' })
          : pagedFirst(),
      );
    });
    const region = await open();
    await within(region).findByText('已显示 20 / 21 条 · 固定读取上下文');
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 条提醒' }));
    await waitFor(() => expect(signal).toBeDefined());
    refreshed = true;
    fireEvent.click(within(region).getByRole('button', { name: '刷新提醒列表' }));
    expect(signal!.aborted).toBe(true);
    await act(async () => {
      pending.resolve(jsonResponse(pagedLast()));
    });
    expect(
      await within(region).findByRole('heading', { name: '行情来源暂不可用 30' }),
    ).toBeVisible();
    expect(within(region).getByText('已显示 1 / 1 条 · 固定读取上下文')).toBeVisible();
    expect(
      within(region).queryByRole('heading', { name: '行情来源暂不可用 20' }),
    ).not.toBeInTheDocument();
  });

  it('refreshes the compact summary every 60 seconds without automatically opening a list', async () => {
    vi.useFakeTimers();
    const { fetch } = component(() => jsonResponse(alertPage()));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(fetch.mock.calls.filter(([url]) => String(url).includes('/system/alerts'))).toHaveLength(
      1,
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    expect(fetch.mock.calls.filter(([url]) => String(url).includes('/system/alerts'))).toHaveLength(
      2,
    );
    expect(fetch.mock.calls.filter(([url]) => String(url).includes('/system/scans'))).toHaveLength(
      2,
    );
    expect(screen.queryByRole('region')).not.toBeInTheDocument();
    expect(fetch.mock.calls.every(([, init]) => init?.method === 'GET')).toBe(true);
  });

  it('renders server text as plain content rather than executing or embedding links', async () => {
    component(() =>
      jsonResponse(
        alertPage([
          alertItem(0, {
            message: '<img src=x onerror=alert(1)>',
            suggested_action: 'https://example.invalid 不应变为链接',
          }),
        ]),
      ),
    );
    const region = await open();
    expect(
      await within(region).findByRole('heading', { name: '<img src=x onerror=alert(1)>' }),
    ).toBeVisible();
    expect(region.querySelectorAll('img,iframe,a')).toHaveLength(0);
  });
});

describe('withdrawn system-alert scope uses the real default query cache', () => {
  function refusal(kind: number | 'invalid200') {
    return kind === 'invalid200'
      ? jsonResponse(alertPage([], { scope: 'real' }))
      : failure('SCOPE_UNAVAILABLE', kind);
  }

  function privateSubjectsAbsent(region: HTMLElement) {
    expect(within(region).queryByRole('heading', { name: '公司行动最近检查受阻' })).toBeNull();
    expect(within(region).queryByRole('link', { name: '查看账户' })).toBeNull();
    expect(within(region).queryByText(/检查版本 r5 \/ 当前版本 r7/)).toBeNull();
    expect(within(region).queryByText('b1234567-1234-1234-1234-123456789abc')).toBeNull();
  }

  it.each([403, 404, 'invalid200'] as const)(
    'erases every scope summary/filter cache after %s, including across 503, reopen and remount',
    async (kind) => {
      let phase: 'allowed' | 'withdrawn' | 'unavailable' = 'allowed';
      const view = component(() =>
        phase === 'allowed'
          ? jsonResponse(alertPage([jobItem('corporate_action')]))
          : phase === 'withdrawn'
            ? refusal(kind)
            : failure(),
      );
      const otherScope = alertPage([], { scope: 'real' });
      view.client.setQueryData(['service', 'system-alerts', 'list', 'real', 'all'], otherScope);
      let region = await open();
      await within(region).findByRole('heading', { name: '公司行动最近检查受阻' });
      fireEvent.click(within(region).getByRole('button', { name: '全部记录' }));
      await waitFor(() =>
        expect(view.client.isFetching({ queryKey: ['service', 'system-alerts'] })).toBe(0),
      );
      fireEvent.click(within(region).getByRole('button', { name: '当前关注' }));
      await waitFor(() =>
        expect(view.client.isFetching({ queryKey: ['service', 'system-alerts'] })).toBe(0),
      );
      phase = 'withdrawn';
      fireEvent.click(within(region).getByRole('button', { name: '刷新提醒列表' }));
      await within(region).findByRole('alert');
      await waitFor(() =>
        expect(view.client.isFetching({ queryKey: ['service', 'system-alerts'] })).toBe(0),
      );
      privateSubjectsAbsent(region);
      for (const query of view.client.getQueryCache().findAll({
        predicate: ({ queryKey }) => queryKey[1] === 'system-alerts' && queryKey[3] === 'fixture',
      })) {
        expect(query.state.data).toBeUndefined();
        expect(query.state.dataUpdatedAt).toBe(0);
      }
      expect(view.client.getQueryData(['service', 'system-alerts', 'list', 'real', 'all'])).toBe(
        otherScope,
      );
      phase = 'unavailable';
      fireEvent.click(within(region).getByRole('button', { name: '刷新提醒列表' }));
      await waitFor(() =>
        expect(view.client.isFetching({ queryKey: ['service', 'system-alerts'] })).toBe(0),
      );
      privateSubjectsAbsent(region);
      fireEvent.click(within(region).getByRole('button', { name: '全部记录' }));
      await within(region).findByRole('alert');
      privateSubjectsAbsent(region);
      fireEvent.click(within(region).getByRole('button', { name: '收起提醒' }));
      region = await open();
      await within(region).findByRole('alert');
      privateSubjectsAbsent(region);
      view.switchScope('real');
      view.switchScope('fixture');
      region = await open();
      await within(region).findByRole('alert');
      privateSubjectsAbsent(region);
      expect(screen.getByRole('button', { name: /运行提醒 待核对/ })).toBeVisible();
    },
  );

  it.each([403, 404, 'invalid200'] as const)(
    'a %s compact-summary refusal withdraws a still-mounted private list too',
    async (kind) => {
      let refused = false;
      const { client } = component(() =>
        refused ? refusal(kind) : jsonResponse(alertPage([jobItem('corporate_action')])),
      );
      const region = await open();
      await within(region).findByRole('heading', { name: '公司行动最近检查受阻' });
      refused = true;
      await act(async () => {
        await client.refetchQueries({
          queryKey: ['service', 'system-alerts', 'summary', 'fixture'],
          exact: true,
        });
      });
      await waitFor(() => privateSubjectsAbsent(region));
      expect(
        client.getQueryData(['service', 'system-alerts', 'list', 'fixture', 'active']),
      ).toBeUndefined();
    },
  );

  it.each([403, 404, 'invalid200'] as const)(
    'a %s continuation refusal cannot restore its old first page on a later 503',
    async (kind) => {
      let unavailable = false;
      const first = pagedFirst();
      first.items[0] = jobItem('corporate_action');
      const { client } = component((url) =>
        url.searchParams.has('cursor')
          ? refusal(kind)
          : unavailable
            ? failure()
            : jsonResponse(first),
      );
      const region = await open();
      await within(region).findByRole('heading', { name: '公司行动最近检查受阻' });
      fireEvent.click(within(region).getByRole('button', { name: '再加载 20 条提醒' }));
      await within(region).findByRole('alert');
      privateSubjectsAbsent(region);
      expect(
        client.getQueryData(['service', 'system-alerts', 'summary', 'fixture']),
      ).toBeUndefined();
      unavailable = true;
      fireEvent.click(within(region).getByRole('button', { name: '刷新提醒列表' }));
      await waitFor(() =>
        expect(client.isFetching({ queryKey: ['service', 'system-alerts'] })).toBe(0),
      );
      privateSubjectsAbsent(region);
    },
  );

  it('only a newly verified 200 restores subjects after scope withdrawal', async () => {
    let phase: 'old' | 'withdrawn' | 'new' = 'old';
    const updated = jobItem('account_valuation', {
      account_job: { ...jobItem('account_valuation').account_job!, current_revision: 11 },
    });
    const { client } = component(() =>
      phase === 'withdrawn'
        ? refusal(403)
        : jsonResponse(alertPage([phase === 'new' ? updated : jobItem('corporate_action')])),
    );
    const region = await open();
    await within(region).findByRole('heading', { name: '公司行动最近检查受阻' });
    phase = 'withdrawn';
    fireEvent.click(within(region).getByRole('button', { name: '刷新提醒列表' }));
    await within(region).findByRole('alert');
    await waitFor(() => expect(client.isFetching()).toBe(0));
    privateSubjectsAbsent(region);
    phase = 'new';
    fireEvent.click(within(region).getByRole('button', { name: '刷新提醒列表' }));
    await within(region).findByRole('heading', { name: '账户估值最近检查受阻' });
    expect(within(region).getByText(/检查版本 r5 \/ 当前版本 r11/)).toBeVisible();
    expect(within(region).queryByRole('heading', { name: '公司行动最近检查受阻' })).toBeNull();
    expect(within(region).queryByRole('alert')).toBeNull();
  });

  it('cancels a pre-withdrawal first-page GET without reverting its private cache', async () => {
    const pending = deferred();
    let phase: 'allowed' | 'pending' | 'withdrawn' = 'allowed';
    let signal: AbortSignal | undefined;
    const { client } = component((_url, init) => {
      if (phase === 'pending') {
        signal = init?.signal as AbortSignal;
        return pending.promise;
      }
      return phase === 'withdrawn'
        ? refusal(403)
        : jsonResponse(alertPage([jobItem('corporate_action')]));
    });
    const region = await open();
    await within(region).findByRole('heading', { name: '公司行动最近检查受阻' });
    phase = 'pending';
    let priorRead!: Promise<void>;
    act(() => {
      priorRead = client.refetchQueries({
        queryKey: ['service', 'system-alerts', 'list', 'fixture', 'active'],
        exact: true,
      });
    });
    await waitFor(() => expect(signal).toBeDefined());
    phase = 'withdrawn';
    await act(async () => {
      await client.refetchQueries({
        queryKey: ['service', 'system-alerts', 'summary', 'fixture'],
        exact: true,
      });
    });
    expect(signal!.aborted).toBe(true);
    await waitFor(() => privateSubjectsAbsent(region));
    await act(async () => {
      pending.resolve(jsonResponse(alertPage([jobItem('corporate_action')])));
      await priorRead;
    });
    privateSubjectsAbsent(region);
    expect(
      client.getQueryData(['service', 'system-alerts', 'list', 'fixture', 'active']),
    ).toBeUndefined();
  });

  it('aborts a pending continuation when a compact-summary refusal revokes its scope', async () => {
    const pending = deferred();
    let refused = false;
    let signal: AbortSignal | undefined;
    const first = pagedFirst();
    first.items[0] = jobItem('corporate_action');
    const { client } = component((url, init) => {
      if (url.searchParams.has('cursor')) {
        signal = init?.signal as AbortSignal;
        return pending.promise;
      }
      return refused ? refusal(404) : jsonResponse(first);
    });
    const region = await open();
    await within(region).findByRole('heading', { name: '公司行动最近检查受阻' });
    fireEvent.click(within(region).getByRole('button', { name: '再加载 20 条提醒' }));
    await waitFor(() => expect(signal).toBeDefined());
    refused = true;
    await act(async () => {
      await client.refetchQueries({
        queryKey: ['service', 'system-alerts', 'summary', 'fixture'],
        exact: true,
      });
    });
    await waitFor(() => expect(signal!.aborted).toBe(true));
    await act(async () => pending.resolve(jsonResponse(pagedLast())));
    privateSubjectsAbsent(region);
    expect(within(region).queryByRole('heading', { name: '行情来源暂不可用 20' })).toBeNull();
    expect(
      client.getQueryData(['service', 'system-alerts', 'list', 'fixture', 'active']),
    ).toBeUndefined();
  });
});
