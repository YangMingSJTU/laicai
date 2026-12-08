import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '../market/api.test-support';
import { SimulationReadiness } from './SimulationReadiness';
import {
  createReadinessTestService,
  deferredResponse,
  OTHER_INSTRUMENT,
  READINESS_INSTRUMENT,
} from './readiness.test-support';
import {
  sourceInventoryFixture,
  withCalendarCollectionReceipt,
} from './source-inventory.test-support';

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
function setup(
  service = createReadinessTestService(),
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
) {
  vi.stubGlobal('fetch', vi.fn(service.fetch));
  render(
    <QueryClientProvider client={client}>
      <SimulationReadiness onBack={vi.fn()} />
    </QueryClientProvider>,
  );
  return service;
}
const inventory = () => within(screen.getByRole('region', { name: '已存来源与模拟缺项' }));

describe('same-page research source inventory', () => {
  it('keeps paired receipt status and receive time in the calendar card with exact clocks inline', async () => {
    const service = createReadinessTestService();
    const value = withCalendarCollectionReceipt(sourceInventoryFixture(READINESS_INSTRUMENT));
    const receipt = value.items[1].collection_receipt!;
    service.state.inventories.set(READINESS_INSTRUMENT.id, value);
    setup(service);
    await screen.findByRole('region', { name: '已存来源与模拟缺项' });
    expect(await inventory().findByText('日线行情 183 条 · 交易日历 242 条')).toBeVisible();
    await userEvent.click(inventory().getByText('展开来源库存明细'));
    const calendar = within(screen.getByRole('region', { name: '已存交易日历' }));
    expect(calendar.getByText('已配对 SDK 采集收据')).toBeVisible();
    expect(calendar.getByText('SDK 实际收取时间')).toBeVisible();
    expect(calendar.queryByText('无独立收取记录')).not.toBeInTheDocument();
    expect(calendar.getByText(receipt.id)).not.toBeVisible();
    const reads = service.calls.length;
    await userEvent.click(calendar.getByText('展开日历采集收据'));
    const receiptDetails = within(calendar.getByText('展开日历采集收据').closest('details')!);
    for (const original of [
      receipt.id,
      receipt.calendar_snapshot_id,
      receipt.request_started_at,
      receipt.received_at,
      receipt.registered_at,
      receipt.stdout_sha256,
      receipt.metadata_sha256,
    ])
      expect(receiptDetails.getByText(original, { exact: true })).toBeVisible();
    expect(receiptDetails.getByText('19,142 字节')).toBeVisible();
    expect(receiptDetails.getByText(/数据库登记时点不是提交完成时点/)).toBeVisible();
    expect(receiptDetails.getByText(/不是上游网络原文、行情原始响应或开盘成交证明/)).toBeVisible();
    expect(service.calls).toHaveLength(reads);
    expect(screen.getByText('0 / 4 项数据前置通过')).toBeVisible();
    expect(inventory().queryByRole('button', { name: /采集|创建|启用/ })).not.toBeInTheDocument();
    expect(service.calls.every((call) => (call.init?.method ?? 'GET') === 'GET')).toBe(true);
  });

  it('does not revive a v1 cache while waiting for the independent v2 read', async () => {
    const service = createReadinessTestService();
    const gate = deferredResponse();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const old = sourceInventoryFixture(READINESS_INSTRUMENT);
    old.items[0].record_count = 999;
    client.setQueryData(['service', 'v1', 'simulation-source-inventory', READINESS_INSTRUMENT.id], {
      ...old,
      contract: 'simulation-source-inventory/v1',
    });
    service.state.inventoryGates.set(READINESS_INSTRUMENT.id, gate.promise);
    setup(service, client);
    await screen.findByRole('region', { name: '已存来源与模拟缺项' });
    expect(await inventory().findByRole('status')).toHaveTextContent('正在读取已存来源');
    expect(inventory().queryByText(/999 条/)).not.toBeInTheDocument();
    await act(async () =>
      gate.resolve(
        jsonResponse(withCalendarCollectionReceipt(sourceInventoryFixture(READINESS_INSTRUMENT))),
      ),
    );
    expect(await inventory().findByText('日线行情 183 条 · 交易日历 242 条')).toBeVisible();
    expect(
      service.calls.filter((call) => call.path === '/api/v1/simulations/sources'),
    ).toHaveLength(1);
  });

  it('shows a bad latest receipt without dropping valid counts or reviving a previous receipt', async () => {
    const service = createReadinessTestService();
    const value = withCalendarCollectionReceipt(sourceInventoryFixture(READINESS_INSTRUMENT));
    service.state.inventories.set(READINESS_INSTRUMENT.id, value);
    setup(service);
    await screen.findByRole('region', { name: '已存来源与模拟缺项' });
    await inventory().findByText(/日线行情 183 条/);
    await userEvent.click(inventory().getByText('展开来源库存明细'));
    const calendar = within(screen.getByRole('region', { name: '已存交易日历' }));
    expect(calendar.getByText('已配对 SDK 采集收据')).toBeVisible();
    const invalid = sourceInventoryFixture(READINESS_INSTRUMENT);
    invalid.items[1].blockers = [
      'OPEN_TIMES_NOT_CAPTURED',
      'SIMULATION_USE_NOT_APPROVED',
      'CALENDAR_COLLECTION_RECEIPT_INVALID',
    ];
    service.state.inventories.set(READINESS_INSTRUMENT.id, invalid);
    await userEvent.click(inventory().getByRole('button', { name: '刷新来源库存' }));
    expect(await calendar.findByText('采集收据异常，日历记录仍保留')).toBeVisible();
    expect(calendar.getByText('242 条')).toBeVisible();
    expect(calendar.queryByText('展开日历采集收据')).not.toBeInTheDocument();
    expect(inventory().getByText('日线行情 183 条 · 交易日历 242 条')).toBeVisible();
    expect(screen.getByText('0 / 4 项数据前置通过')).toBeVisible();
  });

  it('shows stored counts without promoting them into simulation approval', async () => {
    const service = createReadinessTestService();
    service.state.inventories.set(
      READINESS_INSTRUMENT.id,
      sourceInventoryFixture(READINESS_INSTRUMENT),
    );
    setup(service);
    expect(await screen.findByText('日线行情 183 条 · 交易日历 242 条')).toBeVisible();
    expect(inventory().getByText(/不是模拟许可/)).toBeVisible();
    expect(inventory().getByText('仅研究库存')).toBeVisible();
    expect(await screen.findByText('0 / 4 项数据前置通过')).toBeVisible();
    expect(screen.getAllByRole('article')).toHaveLength(4);
    expect(
      screen.queryByRole('button', { name: /创建账户|启用模拟|开户/ }),
    ).not.toBeInTheDocument();
    await userEvent.click(inventory().getByText('展开来源库存明细'));
    const market = within(screen.getByRole('region', { name: '已存行情记录' }));
    expect(market.getByText('183 条')).toBeVisible();
    expect(market.getByText('成员最新实际收取')).toBeVisible();
    expect(market.getByText('封存截止')).toBeVisible();
    expect(market.getByText('未知或未统一提供')).toBeVisible();
    const calendar = within(screen.getByRole('region', { name: '已存交易日历' }));
    expect(calendar.getByText('无独立收取记录')).toBeVisible();
    for (const label of ['开盘确认依据', '公司行动覆盖', '当前交易规则']) {
      const row = within(screen.getByRole('region', { name: label }));
      expect(row.getByText('尚无可信记录')).toBeVisible();
      expect(row.queryByText('0 条')).not.toBeInTheDocument();
      expect(row.getByText('未知')).toBeVisible();
      expect(row.getByText(/记录数量 \/ 覆盖 \/ 来源/)).toBeVisible();
      expect(row.queryByText('封存记录标识')).not.toBeInTheDocument();
    }
    expect(service.calls.every((call) => (call.init?.method ?? 'GET') === 'GET')).toBe(true);
  });

  it('keeps inventory errors local and retries only that read', async () => {
    const service = createReadinessTestService();
    service.state.inventoryStatuses.set(READINESS_INSTRUMENT.id, 503);
    setup(service);
    expect(await screen.findByText('0 / 4 项数据前置通过')).toBeVisible();
    expect(await inventory().findByRole('alert')).toHaveTextContent('原有数据门槛检查不受影响');
    expect(screen.queryByText(/secret-diagnostics/)).not.toBeInTheDocument();
    const readinessCalls = service.calls.filter(
      (call) => call.path === '/api/v1/simulations/readiness',
    ).length;
    service.state.inventoryStatuses.clear();
    service.state.inventories.set(
      READINESS_INSTRUMENT.id,
      sourceInventoryFixture(READINESS_INSTRUMENT),
    );
    await userEvent.click(inventory().getByRole('button', { name: '刷新来源库存' }));
    expect(await inventory().findByText(/日线行情 183 条/)).toBeVisible();
    expect(
      service.calls.filter((call) => call.path === '/api/v1/simulations/readiness'),
    ).toHaveLength(readinessCalls);
  });

  it('retains independent inventory when the original data check is unavailable', async () => {
    const service = createReadinessTestService();
    service.state.statuses.set(READINESS_INSTRUMENT.id, 503);
    service.state.inventories.set(
      READINESS_INSTRUMENT.id,
      sourceInventoryFixture(READINESS_INSTRUMENT),
    );
    setup(service);
    await screen.findByRole('region', { name: '已存来源与模拟缺项' });
    expect(await inventory().findByText(/日线行情 183 条/)).toBeVisible();
    expect(await screen.findByRole('alert')).toHaveTextContent('数据门槛读取失败');
    expect(inventory().queryByRole('alert')).not.toBeInTheDocument();
  });

  it('aborts old inventory and does not display its late result after switching instruments', async () => {
    const service = createReadinessTestService([READINESS_INSTRUMENT, OTHER_INSTRUMENT]);
    const gate = deferredResponse();
    service.state.inventoryGates.set(READINESS_INSTRUMENT.id, gate.promise);
    const other = sourceInventoryFixture(OTHER_INSTRUMENT);
    other.items[0].record_count = 91;
    service.state.inventories.set(OTHER_INSTRUMENT.id, other);
    setup(service);
    await screen.findByRole('region', { name: '已存来源与模拟缺项' });
    expect(await inventory().findByRole('status')).toHaveTextContent('正在读取已存来源');
    const oldCall = service.calls.find(
      (call) =>
        call.path === '/api/v1/simulations/sources' &&
        call.instrumentId === READINESS_INSTRUMENT.id,
    );
    await userEvent.selectOptions(screen.getByRole('combobox'), OTHER_INSTRUMENT.id);
    expect(await inventory().findByText('日线行情 91 条 · 交易日历 242 条')).toBeVisible();
    expect(oldCall?.init?.signal?.aborted).toBe(true);
    await act(async () => gate.resolve(jsonResponse(sourceInventoryFixture(READINESS_INSTRUMENT))));
    expect(inventory().queryByText(/183 条/)).not.toBeInTheDocument();
    expect(inventory().getByText('日线行情 91 条 · 交易日历 242 条')).toBeVisible();
  });

  it('removes untrusted old inventory after a failed refresh while retaining the data check', async () => {
    const service = createReadinessTestService();
    service.state.inventories.set(
      READINESS_INSTRUMENT.id,
      sourceInventoryFixture(READINESS_INSTRUMENT),
    );
    setup(service);
    await screen.findByRole('region', { name: '已存来源与模拟缺项' });
    expect(await inventory().findByText('日线行情 183 条 · 交易日历 242 条')).toBeVisible();
    service.state.inventoryStatuses.set(READINESS_INSTRUMENT.id, 503);
    await userEvent.click(inventory().getByRole('button', { name: '刷新来源库存' }));
    expect(await inventory().findByRole('alert')).toHaveTextContent('暂时无法读取来源库存');
    expect(inventory().queryByText(/183 条/)).not.toBeInTheDocument();
    expect(screen.getByText('0 / 4 项数据前置通过')).toBeVisible();
  });

  it('does not count invalid records as stored or treat unknown blockers as approval', async () => {
    const service = createReadinessTestService();
    const value = sourceInventoryFixture(READINESS_INSTRUMENT);
    value.items[0].record_status = 'invalid';
    value.items[0].blockers = ['NEW_SAFE_CONDITION'];
    value.items[2].blockers = ['OPENING_EVIDENCE_MISSING'];
    value.items[3].blockers = ['ACTION_COVERAGE_MISSING'];
    value.items[4].blockers = ['RULE_EVIDENCE_MISSING'];
    service.state.inventories.set(READINESS_INSTRUMENT.id, value);
    setup(service);
    await screen.findByRole('region', { name: '已存来源与模拟缺项' });
    expect(await inventory().findByText('交易日历 242 条')).toBeVisible();
    expect(inventory().queryByText(/日线行情 183 条/)).not.toBeInTheDocument();
    await userEvent.click(inventory().getByText('展开来源库存明细'));
    const market = within(screen.getByRole('region', { name: '已存行情记录' }));
    expect(market.getByText('记录校验异常')).toBeVisible();
    expect(market.getByText('未知')).toBeVisible();
    expect(market.queryByText('183 条')).not.toBeInTheDocument();
    expect(market.queryByText('封存截止')).not.toBeInTheDocument();
    expect(market.queryByText('封存记录标识')).not.toBeInTheDocument();
    expect(market.getByText('NEW_SAFE_CONDITION')).toBeVisible();
    expect(market.getByText('本项仍有未满足条件，不能作为模拟许可。')).toBeVisible();
    expect(screen.getByText(/缺少开盘执行确认依据/)).toBeVisible();
    expect(screen.getByText(/缺失不等于没有分红或拆合股/)).toBeVisible();
    expect(screen.getByText(/尚无当前有效的费用/)).toBeVisible();
  });

  it('rejects a cross-identity response explicitly instead of displaying records or fallback zeros', async () => {
    const service = createReadinessTestService();
    service.state.inventories.set(
      READINESS_INSTRUMENT.id,
      sourceInventoryFixture(OTHER_INSTRUMENT),
    );
    setup(service);
    await waitFor(() =>
      expect(inventory().getByRole('alert')).toHaveTextContent('未显示不可信记录'),
    );
    expect(inventory().queryByText(/183 条|0 条/)).not.toBeInTheDocument();
    expect(await screen.findByText('0 / 4 项数据前置通过')).toBeVisible();
  });
});
