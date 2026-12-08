import { useCallback, useContext, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { HostJournalExportNotice } from '../platform/HostJournalExportNotice';
import {
  getHostJournalRegistration,
  type HostJournalRegistration,
} from '../platform/host-journal-export-registration';
import { useExportReader } from '../platform/use-export-reader';
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowUpRight,
  ArrowLeft,
  BookOpen,
  CirclePause,
  Download,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';
import { Button } from '../components/ui/button';
import { SimulationReadiness } from './SimulationReadiness';
import { ResumeControl } from './ResumeControl';
import { AccountValuation } from './AccountValuation';
import { CorporateActions } from './CorporateActions';
import { BenchmarkAccount } from './BenchmarkAccount';
import { AccountComparison } from './AccountComparison';
import { useAccountBenchmarkRead } from './account-benchmark-read';
import { DecisionActivity } from './DecisionActivity';
import { CreateExperiment } from './CreateExperiment';
import type {
  DraftLeaveController,
  RegisterDraftLeaveGuard,
} from '../strategies/draft-leave-guard';
import { ResumeOperationContext, useResumeOperation } from './use-resume-operation';
import { ResumeOperationNotice } from './ResumeOperationNotice';
import { money, quantity, stamp } from './account-format';
import { strategyTargetUrl } from '../strategies/strategy-links';
import {
  ACCOUNT_LOCATION_EVENT,
  clearAccountFocus,
  parseAccountTarget,
  type AccountTarget,
} from './account-links';
import { marketExperimentKey, withdrawMarketExperiments } from '../market/market-experiment-cache';
import { MarketExperimentApiError } from '../market/market-experiment-api';
import {
  AccountApiError,
  accountError,
  changeAccount,
  exportLedger,
  getAccount,
  getAccounts,
  ledgerError,
  type AccountAction,
  type AccountDetail,
  type AccountScope,
  type Order,
} from './accounts-api';
import './accounts.css';

const stateLabels = {
  created: '已创建 · 尚未启用',
  running: '期望运行',
  paused: '已暂停',
  stopped: '已永久停止',
};
const algorithmLabels = { 'dual-ma': '双均线趋势', 'price-momentum': '价格动量' };
type ConfirmedAction = Exclude<AccountAction, { kind: 'resume' }>;
const ruleLabels: Record<string, string> = {
  currency: '账户币种',
  lot_size: '最小交易单位',
  tick_size: '价格刻度',
  buy_fee_rate: '买入费率',
  sell_fee_rate: '卖出费率',
  minimum_fee: '最低手续费',
  buy_tax_rate: '买入税率',
  sell_tax_rate: '卖出税率',
  slippage_bps: '滑点（基点）',
  money_quantum: '金额精度',
  participation: '历史成交量参与上限',
  cash_buffer: '最低现金缓冲',
  cutoff_minutes: '开盘前截止（分钟）',
  max_order_quantity: '单笔申报上限',
};
const orderLabels = {
  accepted: '已提交',
  pending: '待证据确认',
  filled: '已全部成交',
  partial_cancelled: '部分成交 · 余量取消',
  cancelled: '已取消',
};
const keyFor = (scope: AccountScope, id: string) => ['service', 'simulation-account', scope, id];
function Notice({ children, error = false }: { children: React.ReactNode; error?: boolean }) {
  return (
    <div className={`sa-notice ${error ? 'sa-error' : ''}`} role={error ? 'alert' : 'status'}>
      {children}
    </div>
  );
}
function OrderCard({
  order,
  busy,
  ask,
}: {
  order: Order;
  busy: boolean;
  ask: (action: ConfirmedAction) => void;
}) {
  return (
    <article className="sa-order" aria-label={`订单 ${order.id}`}>
      <div className="sa-row">
        <div className="sa-order-title">
          <span className={`sa-side sa-${order.side}`}>
            {order.side === 'buy' ? '买入' : '卖出'}
          </span>
          <strong>{quantity(order.quantity)} 份</strong>
          <span className={`sa-status sa-status-${order.status}`}>{orderLabels[order.status]}</span>
        </div>
        {order.can_cancel && (
          <Button
            variant="outline"
            size="small"
            disabled={busy}
            onClick={() => ask({ kind: 'cancel', orderId: order.id })}
          >
            撤销此订单
          </Button>
        )}
      </div>
      {order.status === 'pending' && (
        <p className="sa-warning">
          开盘证据尚未确认，资金仍占用，暂不接受新订单；缺失不等于零成交。
        </p>
      )}
      {['accepted', 'pending'].includes(order.status) &&
        order.confirmation?.status === 'failed' &&
        order.confirmation.next_attempt_at === null && (
          <p className="sa-warning" role="alert">
            自动确认已停止，需要排查后台确认任务。此订单尚未成交或取消，资金仍占用；请勿据此重复下单。
          </p>
        )}
      <dl className="sa-order-metrics">
        <div>
          <dt>已成交 / 已取消</dt>
          <dd>
            {quantity(order.filled_quantity)} / {quantity(order.cancelled_quantity)} 份
          </dd>
        </div>
        <div>
          <dt>提交时现金预算</dt>
          <dd>{money(order.cash_budget)}</dd>
        </div>
        <div>
          <dt>成交价格</dt>
          <dd>{order.execution_price === null ? '—' : quantity(order.execution_price)}</dd>
        </div>
        <div>
          <dt>手续费 / 税</dt>
          <dd>
            {money(order.commission)} / {money(order.tax)}
          </dd>
        </div>
      </dl>
      <p className="sa-muted">
        预定开盘 {stamp(order.opens_at)} · {order.can_cancel ? '截止前可撤销' : '当前不可撤销'}
      </p>
      <details>
        <summary>时间与执行依据</summary>
        <dl className="sa-details">
          <div>
            <dt>实际决策生成</dt>
            <dd>{stamp(order.decision_at)}</dd>
          </div>
          <div>
            <dt>实际提交</dt>
            <dd>{stamp(order.submitted_at)}</dd>
          </div>
          <div>
            <dt>提交 / 撤销截止</dt>
            <dd>{stamp(order.cutoff_at)}</dd>
          </div>
          <div>
            <dt>日终确认机会</dt>
            <dd>{stamp(order.confirmation_due_at)}</dd>
          </div>
          <div>
            <dt>实际确认</dt>
            <dd>{stamp(order.confirmed_at)}</dd>
          </div>
          <div>
            <dt>历史流动性上限</dt>
            <dd>{quantity(order.liquidity_cap)} 份</dd>
          </div>
          <div>
            <dt>订单标识</dt>
            <dd>{order.id}</dd>
          </div>
          {order.reason && (
            <div>
              <dt>处理原因</dt>
              <dd>{order.reason}</dd>
            </div>
          )}
          {order.confirmation && (
            <div>
              <dt>后台确认</dt>
              <dd>
                {order.confirmation.status} · 尝试 {order.confirmation.attempt} 次
                {order.confirmation.reason_code && ` · ${order.confirmation.reason_code}`}
                <br />
                下次检查：{stamp(order.confirmation.next_attempt_at)}
              </dd>
            </div>
          )}
        </dl>
      </details>
    </article>
  );
}
function LedgerExport({
  account,
  scope,
  busy,
}: {
  account: AccountDetail;
  scope: AccountScope;
  busy: boolean;
}) {
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [registration, setRegistration] = useState<HostJournalRegistration | null>(null);
  const allowed = !busy && scope === 'fixture' && account.data_mode === scope;
  const reader = useExportReader(
    JSON.stringify([
      scope,
      account.id,
      account.revision,
      account.state_hash,
      account.binding_hash,
      account.currency,
    ]),
    allowed,
    () => {
      setExporting(false);
      setError(null);
      setRegistration(null);
    },
  );
  const download = async (format: 'json' | 'csv') => {
    const lease = reader.begin();
    if (lease === null) return;
    setExporting(true);
    setError(null);
    setRegistration(null);
    let url: string | undefined;
    try {
      const blob = await exportLedger(account, scope, format, lease.controller.signal);
      if (!reader.current(lease)) return;
      setRegistration(getHostJournalRegistration(blob));
      url = URL.createObjectURL(blob);
      reader.retain(url);
      const link = document.createElement('a');
      link.href = url;
      link.download = `account-ledger-${scope}-${account.currency}-r${account.revision}.${format}`;
      document.body.append(link);
      try {
        if (reader.current(lease)) link.click();
      } finally {
        link.remove();
      }
      reader.retire(url);
    } catch (reason) {
      if (url !== undefined) reader.revoke(url);
      if (reader.current(lease)) setError(reason);
    } finally {
      if (reader.finish(lease)) setExporting(false);
    }
  };
  return (
    <div className="sa-export" role="group" aria-label="导出账本">
      <div>
        <strong>账本对账文件</strong>
        <p className="sa-muted">
          {scope === 'fixture' ? 'TEST 合成验收' : '真实数据'} · {account.currency} · 版本{' '}
          {account.revision}。仅导出当前账户事实，不含原始行情；不是可恢复备份。
        </p>
      </div>
      <div className="sa-actions">
        {(['json', 'csv'] as const).map((format) => (
          <Button
            key={format}
            variant="outline"
            size="small"
            disabled={busy || exporting || scope !== 'fixture'}
            title={scope === 'real' ? '真实账户账本导出尚未开放' : undefined}
            onClick={() => void download(format)}
          >
            <Download size={13} />
            导出 {format.toUpperCase()}
          </Button>
        ))}
      </div>
      {exporting && (
        <p className="sa-export-status" role="status">
          正在核验当前版本并导出…
        </p>
      )}
      {error !== null && (
        <p className="sa-export-status sa-export-error" role="alert">
          {ledgerError(error)}
        </p>
      )}
      <HostJournalExportNotice registration={allowed ? registration : null} />
    </div>
  );
}
function AccountView({
  id,
  scope,
  onChanged,
  target,
}: {
  id: string;
  scope: AccountScope;
  onChanged: (account?: AccountDetail) => void;
  target?: AccountTarget;
}) {
  const client = useQueryClient();
  const resumeOperation = useContext(ResumeOperationContext);
  const readEpoch = useRef(0);
  const accountReadSequence = useRef(0);
  useEffect(
    () => () => {
      readEpoch.current += 1;
    },
    [],
  );
  const accountKey = target
    ? [...keyFor(scope, id), 'market-focus', target.instrumentId, target.releaseId]
    : keyFor(scope, id);
  const verifyTarget = (data: AccountDetail) => {
    if (
      target &&
      (data.id !== target.accountId ||
        data.data_mode !== target.scope ||
        data.instrument_id !== target.instrumentId ||
        data.release_id !== target.releaseId ||
        data.strategy_release.id !== target.releaseId)
    )
      throw new AccountApiError('ACCOUNT_FOCUS_MISMATCH');
    return data;
  };
  const query = useQuery({
    queryKey: accountKey,
    queryFn: async ({ signal }) => {
      try {
        const data = verifyTarget(await getAccount(id, scope, signal));
        if (signal.aborted) throw new DOMException('Request aborted', 'AbortError');
        // Publish one admission object: a receipt must never be rendered with
        // the old account while TanStack's data notification is still queued.
        accountReadSequence.current += 1;
        return { account: data, readEpoch: accountReadSequence.current };
      } catch (error) {
        if (target && !signal.aborted) readEpoch.current += 1;
        if (
          target &&
          !signal.aborted &&
          error instanceof AccountApiError &&
          (error.status === 403 ||
            error.status === 404 ||
            error.code === 'ACCOUNT_FOCUS_MISMATCH' ||
            error.code === 'ACCOUNT_RESPONSE_INVALID')
        ) {
          await client.cancelQueries({ queryKey: keyFor(scope, id), exact: true });
          if (signal.aborted) throw error;
          client.removeQueries({ queryKey: keyFor(scope, id), exact: true });
          client.getQueryCache().find({ queryKey: accountKey, exact: true })?.setState({
            data: undefined,
            error,
            status: 'error',
          });
          withdrawMarketExperiments(
            client,
            marketExperimentKey(scope, target.instrumentId),
            [],
            new MarketExperimentApiError('MARKET_EXPERIMENT_ACCOUNT_UNAVAILABLE'),
          );
        }
        throw error;
      }
    },
    retry: false,
    staleTime: 0,
  });
  const [confirmation, setConfirmation] = useState<ConfirmedAction | null>(null);
  const [resumeEpoch, setResumeEpoch] = useState(0);
  const mutation = useMutation({
    onMutate: () => ({ readEpoch: readEpoch.current }),
    mutationFn: ({
      data,
      action,
      key,
    }: {
      data: AccountDetail;
      action: AccountAction;
      key: string;
    }) => {
      const started = readEpoch.current;
      return changeAccount(data, scope, action, key).then((result) => {
        if (target && started !== readEpoch.current)
          throw new AccountApiError('ACCOUNT_READ_RECHECK_REQUIRED');
        return verifyTarget(result);
      });
    },
    onSuccess: async (data, _variables, context) => {
      if (target && context?.readEpoch !== readEpoch.current) return;
      // A focus refresh started before the write may resolve after its response.
      // Cancel that exact account read before publishing the accepted revision.
      await client.cancelQueries({ queryKey: accountKey, exact: true });
      await client.cancelQueries({ queryKey: ['service', 'account-decisions', scope, id] });
      if (target && context?.readEpoch !== readEpoch.current) return;
      accountReadSequence.current += 1;
      const admitted = { account: data, readEpoch: accountReadSequence.current };
      client.setQueryData<typeof admitted>(accountKey, (current) =>
        current && (current.account.revision ?? -1) > (data.revision ?? -1) ? current : admitted,
      );
      onChanged(data);
      void client.invalidateQueries({ queryKey: ['service', 'account-decisions', scope, id] });
    },
    retry: false,
  });
  const benchmarkRead = useAccountBenchmarkRead(
    query.data?.account,
    scope,
    query.dataUpdatedAt,
    query.isSuccess &&
      !query.isFetching &&
      !mutation.isPending &&
      !resumeOperation?.holds(scope, id),
    query.data?.readEpoch ?? 0,
  );
  if (query.isPending || (target && query.isFetching))
    return <Notice>正在读取账户、订单与不可变账本…</Notice>;
  if (query.isError)
    return (
      <Notice error>
        <strong>账户读取失败</strong>
        <p>{accountError(query.error)}</p>
        <Button variant="outline" onClick={() => void query.refetch()}>
          重试账户
        </Button>
      </Notice>
    );
  const data = query.data.account;
  if (
    target &&
    (data.instrument_id !== target.instrumentId || data.release_id !== target.releaseId)
  )
    return <Notice error>账户与来源品种或发布版本不一致，未显示其他账户。</Notice>;
  const busy = mutation.isPending || query.isFetching || !!resumeOperation?.holds(scope, id);
  const refresh = () => {
    setConfirmation(null);
    setResumeEpoch((epoch) => epoch + 1);
    mutation.reset();
    void query.refetch();
  };
  return (
    <div className="sa-account">
      <section className="panel sa-summary" aria-labelledby="sa-account-title">
        <div className="sa-row">
          <div>
            <p className="sa-eyebrow">账户 / {data.instrument_id}</p>
            <h2 id="sa-account-title">{data.name}</h2>
          </div>
          <span className="sa-status">
            {data.desired_state ? stateLabels[data.desired_state] : '状态不可用'}
            {data.archived ? ' · 已归档' : ''}
          </span>
        </div>
        <p className="sa-frozen-release">
          冻结策略：{algorithmLabels[data.strategy_release.algorithm_id]} · 发布 v
          {data.strategy_release.version}
        </p>
        {data.orders.some((order) => order.status === 'pending') && (
          <p className="sa-warning">
            {data.orders.filter((order) => order.status === 'pending').length}{' '}
            笔订单待证据确认；冻结资金保留，暂不接受新订单。
          </p>
        )}
        <dl className="sa-metrics">
          <div>
            <dt>
              账户现金 <span>{data.currency}</span>
            </dt>
            <dd>{money(data.cash)}</dd>
            <p>包含冻结资金</p>
          </div>
          <div>
            <dt>可用现金</dt>
            <dd>{money(data.available_cash)}</dd>
            <p>不含已冻结预算</p>
          </div>
          <div>
            <dt>冻结资金</dt>
            <dd>{money(data.frozen_cash)}</dd>
            <p>待执行订单占用</p>
          </div>
          <div>
            <dt>累计交易费用</dt>
            <dd>{money(data.fees)}</dd>
            <p>手续费与交易税</p>
          </div>
        </dl>
        <div className="sa-row sa-summary-foot">
          <p>现金不等于账户权益；收益与基准以固定报告和所选区间为准。</p>
          <Button
            className="sa-read-refresh"
            variant="outline"
            size="small"
            disabled={busy}
            onClick={refresh}
          >
            <RefreshCw size={14} />
            刷新账户
          </Button>
        </div>
      </section>
      {busy ? (
        <section className="panel sa-section" aria-label="收益与基准">
          <h2>收益与基准</h2>
          <Notice>账户更新后重新读取对应版本的收益报告…</Notice>
        </section>
      ) : (
        <AccountComparison
          key={`comparison:${scope}:${id}:${data.revision}:${query.dataUpdatedAt}`}
          account={data}
          scope={scope}
          readVersion={query.dataUpdatedAt}
          benchmarkRead={benchmarkRead}
        />
      )}
      <section className="panel sa-controls" aria-label="账户操作">
        <div className="sa-row">
          <div>
            <strong>运行控制</strong>
            <p className="sa-muted">暂停不清仓，停止不可恢复；锁定订单继续确认。</p>
          </div>
          <div className="sa-actions">
            {data.desired_state === 'running' && (
              <Button
                variant="outline"
                disabled={busy}
                onClick={() => setConfirmation({ kind: 'state', state: 'paused' })}
              >
                <CirclePause size={14} />
                暂停账户
              </Button>
            )}
            {data.desired_state !== 'stopped' && (
              <Button
                variant="outline"
                disabled={busy}
                onClick={() => setConfirmation({ kind: 'state', state: 'stopped' })}
              >
                永久停止
              </Button>
            )}
            <Button
              variant="outline"
              disabled={busy || (!data.archived && data.desired_state === 'running')}
              title={
                !data.archived && data.desired_state === 'running'
                  ? '请先暂停或永久停止账户，再归档'
                  : undefined
              }
              onClick={() => setConfirmation({ kind: 'visibility', archived: !data.archived })}
            >
              {data.archived ? '取消归档' : '归档账户'}
            </Button>
          </div>
        </div>
        {!data.archived && data.desired_state === 'running' && (
          <p className="sa-muted">请先暂停或永久停止账户，再归档。</p>
        )}
        {(data.desired_state === 'created' || data.desired_state === 'paused') && data.archived && (
          <p className="sa-muted">
            请先取消归档，再检查{data.desired_state === 'created' ? '启用' : '恢复'}条件。
          </p>
        )}
        {(data.desired_state === 'created' || data.desired_state === 'paused') &&
          !data.archived &&
          !busy &&
          !resumeOperation?.busy &&
          !confirmation && (
            <ResumeControl
              key={`${scope}:${id}:${data.revision}:${query.dataUpdatedAt}:${resumeEpoch}`}
              account={data}
              scope={scope}
              onResume={(checkId) => {
                setResumeEpoch((epoch) => epoch + 1);
                const ownerEpoch = readEpoch.current;
                resumeOperation?.submit(data, scope, checkId, () => {
                  if (ownerEpoch === readEpoch.current) onChanged();
                });
              }}
            />
          )}
        {confirmation && (
          <div className="sa-confirm" role="group" aria-label="确认账户操作">
            <strong>
              {confirmation.kind === 'cancel'
                ? '确认撤销此订单？'
                : confirmation.kind === 'visibility'
                  ? confirmation.archived
                    ? '确认归档账户？'
                    : '确认取消归档？'
                  : confirmation.state === 'stopped'
                    ? '确认永久停止账户？'
                    : '确认暂停账户？'}
            </strong>
            <p>
              {confirmation.kind === 'visibility'
                ? confirmation.archived
                  ? '尚未启用、已暂停或已停止的账户可以归档。归档只改变列表可见性，不撤单，也不改变持仓。'
                  : '取消归档只恢复列表可见性，不恢复运行，也不改变持仓。'
                : confirmation.kind === 'cancel'
                  ? '只允许在原截止前撤销并释放剩余冻结预算；服务端将重新核验时点。'
                  : `${confirmation.state === 'stopped' ? '停止后不能恢复运行。' : ''}撤销截止前尚未成交的订单；已锁定或待证据确认的订单保留。持仓不卖出，后续估值不因暂停或停止而清空。`}
            </p>
            <div className="sa-actions">
              <Button
                disabled={busy}
                onClick={() => {
                  const action = confirmation;
                  setConfirmation(null);
                  mutation.mutate({ data, action, key: crypto.randomUUID() });
                }}
              >
                确认操作
              </Button>
              <Button variant="outline" onClick={() => setConfirmation(null)}>
                暂不操作
              </Button>
            </div>
          </div>
        )}
        {mutation.isPending && <Notice>正在提交操作，其他账户与页面仍可浏览…</Notice>}
        {mutation.isError && (
          <Notice error>
            {accountError(mutation.error)}
            <Button variant="outline" size="small" onClick={refresh}>
              刷新后再试
            </Button>
          </Notice>
        )}
        {mutation.isSuccess && (
          <p className="sa-success" role="status">
            操作已保存，账户与订单已同步更新。
          </p>
        )}
      </section>
      <DecisionActivity account={data} scope={scope} />
      <section className="panel sa-section" aria-labelledby="sa-orders-title">
        <div className="sa-row">
          <div>
            <h2 id="sa-orders-title">订单与执行</h2>
            <p className="sa-muted">提交、假设成交与实际确认时点分别保留。</p>
          </div>
          <span className="sa-count">{data.orders.length} 笔</span>
        </div>
        {data.orders.length === 0 ? (
          <Notice>尚无订单。账户创建不等于已经提交交易。</Notice>
        ) : (
          <div className="sa-orders">
            {data.orders.map((order) => (
              <OrderCard key={order.id} order={order} busy={busy} ask={setConfirmation} />
            ))}
          </div>
        )}
      </section>
      {busy ? (
        <section className="panel sa-section" aria-label="独立基准账户">
          <h2>独立基准账户</h2>
          <Notice>账户更新后重新读取对应版本的独立基准…</Notice>
        </section>
      ) : (
        <BenchmarkAccount
          key={`benchmark:${scope}:${id}:${data.revision}:${query.dataUpdatedAt}`}
          account={data}
          scope={scope}
          readVersion={query.dataUpdatedAt}
          benchmarkRead={benchmarkRead}
        />
      )}
      {busy ? (
        <section className="panel sa-section" aria-label="资产估值">
          <h2>资产估值</h2>
          <Notice>账户更新后重新读取对应版本的固定估值报告…</Notice>
        </section>
      ) : (
        <AccountValuation
          key={`${scope}:${id}:${data.revision}:${query.dataUpdatedAt}`}
          account={data}
          scope={scope}
          readVersion={query.dataUpdatedAt}
        />
      )}
      {busy ? (
        <section className="panel sa-section" aria-label="公司行动">
          <h2>公司行动</h2>
          <Notice>账户更新后重新读取对应版本的公司行动…</Notice>
        </section>
      ) : (
        <CorporateActions
          key={`corporate:${scope}:${id}:${data.revision}:${query.dataUpdatedAt}`}
          account={data}
          scope={scope}
          readVersion={query.dataUpdatedAt}
        />
      )}
      <section className="panel sa-section">
        <h2>持仓与账本</h2>
        <p className="sa-muted">现金与持仓由追加事件重建，不用行情补造历史成交。</p>
        <LedgerExport
          key={`${scope}:${id}:${data.revision}:${data.state_hash}`}
          account={data}
          scope={scope}
          busy={busy}
        />
        {data.positions.length ? (
          <div className="sa-positions">
            {data.positions.map((position) => (
              <div key={position.instrument_id}>
                <strong>{position.instrument_id}</strong>
                <span>{quantity(position.quantity)} 份</span>
                <span>
                  累计成本 {money(position.cost)} {data.currency}
                </span>
              </div>
            ))}
          </div>
        ) : (
          <p className="sa-empty-line">当前无持仓。</p>
        )}
        <details>
          <summary>展开 {data.events.length} 条账本事实</summary>
          <div className="sa-ledger">
            {data.events.map((event) => (
              <article key={event.event_id}>
                <div className="sa-row">
                  <strong>{event.kind}</strong>
                  <span>{stamp(event.booked_at)}</span>
                </div>
                <p>
                  现金 {money(event.cash)} · 冻结 {money(event.frozen)} · 数量{' '}
                  {quantity(event.quantity)}
                </p>
                <p className="sa-muted">
                  生效 {stamp(event.effective_at)}
                  {event.reason && ` · ${event.reason}`}
                </p>
                <details>
                  <summary>完整账本字段</summary>
                  <dl className="sa-details">
                    {Object.entries(event).map(([field, value]) => (
                      <div key={field}>
                        <dt>{field}</dt>
                        <dd>
                          {typeof value === 'string' || typeof value === 'number'
                            ? value
                            : JSON.stringify(value)}
                        </dd>
                      </div>
                    ))}
                  </dl>
                </details>
              </article>
            ))}
          </div>
        </details>
      </section>
      <section className="panel sa-section">
        <div className="sa-row">
          <h2>冻结规则与来源</h2>
          <a
            className="sa-link"
            href={strategyTargetUrl({
              kind: 'release',
              releaseId: data.release_id,
              instrumentId: data.instrument_id,
              scope: data.data_mode,
            })}
          >
            <ArrowUpRight size={14} />
            查看策略
          </a>
        </div>
        <p className="sa-muted">
          初始资金 {money(data.initial_cash)} {data.currency} · 创建于 {stamp(data.created_at)}
        </p>
        <p className="sa-muted">
          最近处理 {stamp(data.processed_at)} · 本次检查 {stamp(data.checked_at)}
        </p>
        <details>
          <summary>查看费用、执行约束与版本标识</summary>
          <dl className="sa-details">
            <div>
              <dt>策略发布时间</dt>
              <dd>{stamp(data.strategy_release.published_at)}</dd>
            </div>
            <div>
              <dt>策略配置指纹</dt>
              <dd>{data.strategy_release.config_hash}</dd>
            </div>
            <div>
              <dt>算法代码指纹</dt>
              <dd>{data.strategy_release.code_hash}</dd>
            </div>
            {Object.entries({
              ...data.rules,
              max_order_quantity: data.rules.max_order_quantity ?? null,
            }).map(([key, value]) => (
              <div key={key}>
                <dt>{ruleLabels[key] ?? key}</dt>
                <dd>{value ?? '未指定'}</dd>
              </div>
            ))}
            <div>
              <dt>冻结环境</dt>
              <dd>{data.binding_hash}</dd>
            </div>
            <div>
              <dt>账户状态哈希</dt>
              <dd>{data.state_hash}</dd>
            </div>
            <div>
              <dt>账户对象修订号</dt>
              <dd>{data.revision}</dd>
            </div>
          </dl>
          <p className="sa-muted">
            策略发布版本固定不变；账户对象修订号用于操作并发校验，两者不是同一版本。
          </p>
          <p className="sa-muted">单笔申报上限是冻结申报约束，不是流动性上限，也不代表成交保证。</p>
        </details>
        <details>
          <summary>展开输入快照与策略决策依据</summary>
          <p className="sa-muted">
            以下来源固定于各订单提交时，不代表当前最新观察；研究实例修订号与账户对象修订号分别记录。
          </p>
          {data.source_context.some((source) => source.registered_observation !== null) && (
            <p className="sa-muted">
              观察有效期用于校验提交时的证据，不是订单截止或执行日期，也不会延长下单窗口。冻结消费证据指纹包含账户上下文和发布回执，不是纯观察输出指纹。
            </p>
          )}
          {data.source_context.map((source) => (
            <dl className="sa-details" key={source.order_id}>
              <div>
                <dt>订单</dt>
                <dd>{source.order_id}</dd>
              </div>
              <div>
                <dt>市场来源观察</dt>
                <dd>{source.observation_id}</dd>
              </div>
              <div>
                <dt>来源观察时间</dt>
                <dd>{stamp(source.source_observed_at)}</dd>
              </div>
              <div>
                <dt>订单决策处理时间</dt>
                <dd>{stamp(source.decision_generated_at)}</dd>
              </div>
              <div>
                <dt>输入截止</dt>
                <dd>{stamp(source.input_cutoff)}</dd>
              </div>
              <div>
                <dt>快照 / 日历</dt>
                <dd>
                  {source.snapshot_id}
                  <br />
                  {source.calendar_id}
                </dd>
              </div>
              <div>
                <dt>目标权重（比例）</dt>
                <dd>{source.target_weight}</dd>
              </div>
              {source.registered_observation ? (
                <>
                  <div>
                    <dt>本订单冻结的注册观察</dt>
                    <dd>{source.registered_observation.id}</dd>
                  </div>
                  <div>
                    <dt>观察生成 / 登记时间</dt>
                    <dd>
                      {stamp(source.registered_observation.generated_at)}
                      <br />
                      {stamp(source.registered_observation.recorded_at)}
                    </dd>
                  </div>
                  <div>
                    <dt>提交时观察有效至</dt>
                    <dd>{stamp(source.registered_observation.valid_until)}</dd>
                  </div>
                  <div>
                    <dt>观察运行 / 尝试次数</dt>
                    <dd>
                      {source.registered_observation.run_id} · 第{' '}
                      {source.registered_observation.attempt} 次
                    </dd>
                  </div>
                  <div>
                    <dt>研究实例修订号（非账户修订号）</dt>
                    <dd>{source.registered_observation.instance_revision}</dd>
                  </div>
                  <div>
                    <dt>观察输入指纹</dt>
                    <dd>{source.registered_observation.input_hash}</dd>
                  </div>
                  <div>
                    <dt>冻结消费证据指纹</dt>
                    <dd>{source.registered_observation.result_hash}</dd>
                  </div>
                  <div>
                    <dt>观察合同指纹</dt>
                    <dd>{source.registered_observation.contract_hash}</dd>
                  </div>
                </>
              ) : (
                <div>
                  <dt>本订单冻结的注册观察</dt>
                  <dd>未记录注册观察；仅显示已保存的输入快照来源。</dd>
                </div>
              )}
            </dl>
          ))}
        </details>
        <details>
          <summary>能力限制与核算说明</summary>
          <ul>
            {data.limitations.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </details>
      </section>
    </div>
  );
}
const subscribeScope = (listener: () => void) => {
  window.addEventListener('popstate', listener);
  window.addEventListener(ACCOUNT_LOCATION_EVENT, listener);
  return () => {
    window.removeEventListener('popstate', listener);
    window.removeEventListener(ACCOUNT_LOCATION_EVENT, listener);
  };
};
const readScope = (): AccountScope =>
  new URLSearchParams(window.location.search).get('simulation_scope') === 'fixture'
    ? 'fixture'
    : 'real';
export function SimulationWorkspace({
  onBack,
  onLeaveGuard,
}: {
  onBack: () => void;
  onLeaveGuard?: RegisterDraftLeaveGuard;
}) {
  const search = useSyncExternalStore(subscribeScope, () => window.location.search);
  const client = useQueryClient();
  const resumeOperation = useResumeOperation();
  const [guardOwner] = useState(() => crypto.randomUUID());
  const [creationGuard, setCreationGuard] = useState<DraftLeaveController | null>(null);
  const registerCreationGuard: RegisterDraftLeaveGuard = useCallback((controller) => {
    setCreationGuard(controller);
    return () => setCreationGuard((current) => (current === controller ? null : current));
  }, []);
  useEffect(
    () =>
      onLeaveGuard?.({
        owner: guardOwner,
        name: resumeOperation.busy ? '账户启用／恢复登记' : (creationGuard?.name ?? '模拟实验'),
        dirty: false,
        busy: resumeOperation.busy || !!creationGuard?.busy,
        canSave: false,
        save: async () => false,
      }),
    [onLeaveGuard, guardOwner, creationGuard, resumeOperation.busy],
  );
  const destination = parseAccountTarget(search);
  const scope = readScope();
  const target = destination.kind === 'account' ? destination : undefined;
  return (
    <ResumeOperationContext.Provider value={resumeOperation}>
      <div className={`sa-workspace${target ? ' sa-focused-workspace' : ''}`}>
        <header className="sa-heading">
          <div>
            <p className="sa-eyebrow">SIMULATION / ACCOUNT LEDGER</p>
            <h1>账户与订单</h1>
            <p>看清资金占用，保留每一次决策与执行事实。</p>
          </div>
          <ShieldCheck size={27} />
        </header>
        <ResumeOperationNotice operation={resumeOperation} />
        <div hidden={destination.kind === 'invalid'} inert={destination.kind === 'invalid'}>
          <CreateExperiment
            scope={scope}
            onLeaveGuard={registerCreationGuard}
            onCreated={(created) => {
              void client.invalidateQueries({
                queryKey: ['service', 'simulation-accounts', created.data_mode],
                refetchType: 'none',
              });
            }}
          />
        </div>
        {destination.kind === 'invalid' ? (
          <>
            <Notice error>
              <strong>账户上下文链接无效</strong>
              <p>
                账户、品种、发布版本和数据范围必须完整且唯一。未读取其他账户，也未回退到列表首项。
              </p>
            </Notice>
            <Button variant="link" onClick={onBack}>
              <ArrowLeft size={16} />
              返回市场
            </Button>
          </>
        ) : (
          <WorkspaceScope
            key={`${scope}:${target ? `${target.accountId}:${target.releaseId}:${target.instrumentId}` : 'workspace'}`}
            scope={scope}
            onBack={onBack}
            target={target}
          />
        )}
      </div>
    </ResumeOperationContext.Provider>
  );
}
function WorkspaceScope({
  scope,
  onBack,
  target,
}: {
  scope: AccountScope;
  onBack: () => void;
  target?: AccountTarget;
}) {
  const client = useQueryClient();
  const readLocation = () => {
    const params = new URLSearchParams(window.location.search);
    return {
      includeArchived: params.get('include_archived') === '1',
      selected: params.get('account'),
      context: params.get('accounts_context') ?? undefined,
    };
  };
  const [location, setLocation] = useState(readLocation);
  const [listEpoch, setListEpoch] = useState(0);
  const listGeneration = useRef(0);
  const { includeArchived, selected, context } = location;
  useEffect(() => {
    const restore = () => {
      listGeneration.current += 1;
      setLocation(readLocation());
    };
    window.addEventListener('popstate', restore);
    window.addEventListener(ACCOUNT_LOCATION_EVENT, restore);
    return () => {
      window.removeEventListener('popstate', restore);
      window.removeEventListener(ACCOUNT_LOCATION_EVENT, restore);
    };
  }, []);
  const query = useInfiniteQuery({
    queryKey: ['service', 'simulation-accounts', scope, includeArchived, context, listEpoch],
    initialPageParam: { context } as { context?: string; cursor?: string },
    queryFn: ({ signal, pageParam }) => getAccounts(scope, includeArchived, signal, pageParam),
    getNextPageParam: (lastPage) =>
      lastPage.next_cursor
        ? { context: lastPage.context, cursor: lastPage.next_cursor }
        : undefined,
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  const pages = query.data?.pages;
  const appendFailure =
    query.isFetchNextPageError &&
    !!pages?.length &&
    !(
      query.error instanceof AccountApiError &&
      (query.error.code === 'ACCOUNT_RESPONSE_INVALID' ||
        (query.error.status >= 400 && query.error.status < 500))
    );
  const listUnavailable = query.isError && !appendFailure;
  const items = pages?.flatMap((page) => page.items) ?? [];
  const pageMismatch =
    !!pages &&
    (pages.some(
      (page) => page.context_id !== pages[0].context_id || page.context !== pages[0].context,
    ) ||
      new Set(items.map((item) => item.id)).size !== items.length);
  const selectedId = selected ?? items[0]?.id;
  const invalidSelected =
    selected !== null &&
    (selected.length === 0 ||
      selected.length > 128 ||
      Array.from(selected).some((character) => character.charCodeAt(0) < 32));
  const writeLocation = (
    next: typeof location,
    currentContext = next.context,
    clearFocus = false,
  ) => {
    const url = new URL(window.location.href);
    if (clearFocus) clearAccountFocus(url.searchParams);
    if (next.selected) url.searchParams.set('account', next.selected);
    else url.searchParams.delete('account');
    if (next.includeArchived) url.searchParams.set('include_archived', '1');
    else url.searchParams.delete('include_archived');
    if (currentContext) url.searchParams.set('accounts_context', currentContext);
    else url.searchParams.delete('accounts_context');
    window.history.replaceState(
      window.history.state,
      '',
      `${url.pathname}${url.search}${url.hash}`,
    );
    if (clearFocus && target) window.dispatchEvent(new Event(ACCOUNT_LOCATION_EVENT));
  };
  const restartList = (account?: AccountDetail) => {
    if (readScope() !== scope) return;
    listGeneration.current += 1;
    void client.cancelQueries({ queryKey: ['service', 'simulation-accounts', scope] });
    // A mutation can finish after the user has selected a different account.
    // Read the current URL instead of restoring the submitting render's choice.
    const current = readLocation();
    const focus = parseAccountTarget(window.location.search);
    if (
      target &&
      (focus.kind !== 'account' ||
        focus.accountId !== target.accountId ||
        focus.releaseId !== target.releaseId ||
        focus.instrumentId !== target.instrumentId ||
        focus.scope !== target.scope)
    )
      return;
    const next = {
      ...current,
      context: undefined,
      includeArchived: target && account?.archived ? true : current.includeArchived,
      selected:
        !target && account?.archived && !current.includeArchived && current.selected === account.id
          ? null
          : current.selected,
    };
    setLocation(next);
    setListEpoch((epoch) => epoch + 1);
    writeLocation(next);
  };
  const loadMore = async () => {
    const generation = listGeneration.current;
    const result = await query.fetchNextPage();
    if (!result.isError && generation === listGeneration.current && readScope() === scope) {
      const current = readLocation();
      writeLocation(
        { ...current, selected: current.selected ?? selectedId ?? null },
        result.data?.pages[0]?.context,
      );
    }
  };
  const accountContent =
    selectedId && !invalidSelected && (target || (!listUnavailable && !pageMismatch)) ? (
      <AccountView
        key={`${scope}:${selectedId}`}
        scope={scope}
        id={selectedId}
        onChanged={restartList}
        target={target}
      />
    ) : null;
  return (
    <>
      {target && (
        <section
          className="sa-market-origin"
          aria-label={target.origin === 'creation' ? '创建结果指定账户' : '市场所选账户'}
        >
          <div>
            <strong>
              {target.origin === 'creation'
                ? '精确实验账户 · 当前账户账本'
                : '来自市场所选实验 · 当前账户账本'}
            </strong>
            <p>
              {target.origin === 'creation'
                ? '按指定账户、品种、原发布和数据范围核验后读取；创建不代表已启用，也不代表已生成订单或成交。'
                : '按市场所选账户读取，品种与原发布核验通过后才显示当前账户。市场历史报告不会替换当前账本或报告。'}
            </p>
          </div>
          <div className="sa-origin-actions">
            <a className="sa-picker-link" href="#simulation-account-picker">
              其他账户
            </a>
            <Button variant="link" size="small" onClick={onBack}>
              <ArrowLeft size={15} />
              返回市场
            </Button>
          </div>
        </section>
      )}
      {scope === 'fixture' && (
        <div className="sa-fixture" role="note">
          <BookOpen size={18} />
          <div>
            <strong>TEST 隔离验收账户 · 合成数据</strong>
            <p>用于验证订单与账本机制，不是真实行情、真实收益或已开放的正式模拟。</p>
          </div>
        </div>
      )}
      {target && accountContent}
      <section id="simulation-account-picker" className="panel sa-picker" aria-label="账户列表">
        <div className="sa-row">
          <label>
            查看账户
            <select
              aria-label="查看账户"
              value={selectedId ?? ''}
              disabled={(!items.length && !selected) || pageMismatch || listUnavailable}
              onChange={(event) => {
                const next = { ...location, selected: event.target.value };
                setLocation(next);
                writeLocation(next, pages?.[0]?.context, true);
              }}
            >
              {!items.length && !selected && <option value="">暂无可选账户</option>}
              {invalidSelected && !!items.length && <option value="">无效账户链接</option>}
              {selected && !items.some((item) => item.id === selected) && (
                <option value={selected}>直达账户 · {selected}</option>
              )}
              {items.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name} · {item.currency}
                  {item.health !== 'ready' ? ' · 版本不可用' : ''}
                </option>
              ))}
            </select>
          </label>
          <label className="sa-checkbox">
            <input
              type="checkbox"
              checked={includeArchived}
              onChange={(event) => {
                listGeneration.current += 1;
                const next = {
                  ...location,
                  includeArchived: event.target.checked,
                  context: undefined,
                };
                setLocation(next);
                writeLocation(next);
              }}
            />
            显示已归档
          </label>
        </div>
        {query.isPending && <Notice>正在读取账户列表…</Notice>}
        {(query.isError || pageMismatch) && (
          <Notice error>
            {pageMismatch
              ? '账户分页上下文或成员重复，未继续显示不一致的账户列表。'
              : appendFailure
                ? '更多账户暂未加载，已读取的账户不受影响。'
                : accountError(query.error)}
            <Button
              variant="outline"
              onClick={() => (appendFailure ? void loadMore() : restartList())}
            >
              {appendFailure ? '重试加载更多' : '刷新账户列表'}
            </Button>
          </Notice>
        )}
        {query.isSuccess && !items.length && !selected && (
          <Notice>
            <strong>{scope === 'fixture' ? '尚无 TEST 验收账户' : '尚无实验账户'}</strong>
            <p>
              {scope === 'fixture'
                ? 'TEST 实验须在明确隔离的测试数据库中通过正常创建流程建立，不会改名为真实来源。'
                : '可在上方配置新实验；创建前须核对来源与用途许可，不会补造交易。下方库存说明不替代创建检查。'}
            </p>
          </Notice>
        )}
        {!!items.length && !pageMismatch && (
          <div className="sa-list-foot">
            <p className="sa-muted">
              已显示 {items.length} 个账户
              {query.hasNextPage ? '，并非全部历史账户。' : '。'}
              列表成员固定；金额与状态为读取时的当前值。
            </p>
            <div className="sa-actions">
              {query.hasNextPage && (
                <Button
                  variant="outline"
                  size="small"
                  disabled={query.isFetching || listUnavailable}
                  onClick={() => void loadMore()}
                >
                  {query.isFetchingNextPage ? '正在加载…' : '加载更多账户'}
                </Button>
              )}
              <Button
                variant="outline"
                size="small"
                disabled={query.isFetching}
                onClick={() => restartList()}
              >
                刷新列表
              </Button>
            </div>
          </div>
        )}
      </section>
      {invalidSelected && (
        <Notice error>账户链接无效。请选择列表中的账户，未自动切换到其他账户。</Notice>
      )}
      {!target && accountContent}
      {scope === 'real' && <SimulationReadiness onBack={onBack} />}
    </>
  );
}
