import { RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import type { AccountDetail, AccountScope } from './accounts-api';
import { accountScopeMatches } from './accounts-api';
import { money, quantity, stamp } from './account-format';
import { BenchmarkApiError, benchmarkError, type BenchmarkPair } from './benchmark-api';
import {
  benchmarkReadIdentity,
  useAccountBenchmarkRead,
  type AccountBenchmarkRead,
} from './account-benchmark-read';
import './benchmark.css';

const orderLabels = {
  accepted: '已提交 · 等待原执行机会',
  pending: '待证据确认 · 冻结保留',
  filled: '已全部成交',
  partial_cancelled: '部分成交 · 余量取消',
  cancelled: '已取消 · 不换日补买',
};
const confirmationLabels = {
  waiting: '等待原确认时点',
  queued: '等待处理',
  running: '正在处理',
  retry_wait: '等待重试',
  waiting_evidence: '等待原执行证据',
  succeeded: '确认处理完成',
  failed: '确认处理失败',
};
function LinkedBenchmark({ pair }: { pair: BenchmarkPair }) {
  const { account, plan } = pair;
  if (plan === null)
    return (
      <div className="sa-notice" role="status">
        <strong>独立基准已创建，尚未开始</strong>
        <p>本次基准账本没有建仓计划或订单，资金尚未投入；不将未开始的实验显示为零收益。</p>
        <dl className="ba-metrics">
          <div>
            <dt>基准现金</dt>
            <dd>{money(account.cash)}</dd>
          </div>
          <div>
            <dt>基准初始本金</dt>
            <dd>{money(account.initial_cash)}</dd>
          </div>
        </dl>
        <details>
          <summary>基准独立性与版本标识</summary>
          <dl className="sa-details">
            <div>
              <dt>基准账户</dt>
              <dd>{account.id}</dd>
            </div>
            <div>
              <dt>配对标识</dt>
              <dd>{pair.id}</dd>
            </div>
            <div>
              <dt>建立时间</dt>
              <dd>{stamp(pair.created_at)}</dd>
            </div>
            <div>
              <dt>冻结环境</dt>
              <dd>{account.binding_hash}</dd>
            </div>
          </dl>
        </details>
      </div>
    );
  const position = account.positions[0];
  const order = account.orders[0];
  return (
    <div className="ba-linked">
      <div className="sa-row ba-order-summary">
        <span className="sa-status">{orderLabels[order.status]}</span>
        <span className="sa-muted">独立账本 r{account.revision}</span>
      </div>
      {order.status === 'pending' && (
        <p className="sa-warning">
          原执行机会的成交证据尚未确认；冻结资金保留，不改用后来价格或其他交易日。
        </p>
      )}
      {order.confirmation?.status === 'waiting_evidence' && order.status !== 'pending' && (
        <p className="sa-warning">后台仍在等待原执行证据，已提交不代表已成交；冻结资金保留。</p>
      )}
      <dl className="ba-metrics">
        <div>
          <dt>基准现金</dt>
          <dd>{money(account.cash)}</dd>
          <p>其中可用 {money(account.available_cash)}</p>
        </div>
        <div>
          <dt>基准持有份额</dt>
          <dd>{quantity(position?.quantity ?? '0')}</dd>
          <p>{position ? '独立持仓，含已入账份额调整' : '当前独立账本无持仓'}</p>
        </div>
        <div>
          <dt>基准冻结资金</dt>
          <dd>{money(account.frozen_cash)}</dd>
          <p>原订单占用，不计为额外资产</p>
        </div>
      </dl>
      <p className="sa-muted ba-boundary">
        基准预先建立，独立买入并持有；不等待策略看多信号，不随策略暂停或停止而改变。
        剩余现金不换日重试，分红留现金、不自动再投资。
      </p>
      <details>
        <summary>展开基准订单与固定建仓计划</summary>
        <dl className="sa-details">
          <div>
            <dt>首单状态</dt>
            <dd>{orderLabels[order.status]}</dd>
          </div>
          <div>
            <dt>已成交 / 原计划份数</dt>
            <dd>
              {quantity(order.filled_quantity)} / {quantity(order.quantity)}
            </dd>
          </div>
          <div>
            <dt>计划提交</dt>
            <dd>{stamp(plan.submitted_at)}</dd>
          </div>
          <div>
            <dt>原执行开盘 / 确认收盘</dt>
            <dd>
              {stamp(plan.opens_at)}
              <br />
              {stamp(plan.closes_at)}
            </dd>
          </div>
          <div>
            <dt>冻结计划预算</dt>
            <dd>{money(plan.budget)}</dd>
          </div>
          <div>
            <dt>计划参考收盘价</dt>
            <dd>
              {quantity(plan.reference_close)}
              <p className="sa-muted">只用于事前计划，不是成交价。</p>
            </dd>
          </div>
          <div>
            <dt>计划历史成交量</dt>
            <dd>{quantity(plan.history_volume)} 份</dd>
          </div>
          <div>
            <dt>首单手续费 / 交易税</dt>
            <dd>
              {money(order.fees)} / {money(order.tax)}
            </dd>
          </div>
          <div>
            <dt>订单标识</dt>
            <dd>{order.id}</dd>
          </div>
          <div>
            <dt>原订单处理原因</dt>
            <dd>{order.reason ?? '暂无处理原因'}</dd>
          </div>
          <div>
            <dt>后台确认状态</dt>
            <dd>
              {order.confirmation
                ? confirmationLabels[order.confirmation.status]
                : '尚无确认任务信息'}
            </dd>
          </div>
          <div>
            <dt>后台确认原因</dt>
            <dd>{order.confirmation?.reason_code ?? '暂无原因码'}</dd>
          </div>
          <div>
            <dt>确认最近更新 / 下次检查</dt>
            <dd>
              {order.confirmation ? stamp(order.confirmation.updated_at) : '尚无记录'}
              <br />
              {order.confirmation?.next_attempt_at
                ? stamp(order.confirmation.next_attempt_at)
                : '暂无后续计划'}
            </dd>
          </div>
          {order.confirmation && (
            <div>
              <dt>确认尝试次数</dt>
              <dd>{order.confirmation.attempt}</dd>
            </div>
          )}
        </dl>
        <p className="sa-muted">
          计划和后台状态是本次读取记录，不据此推断 Worker 当前在线；实际成交仍以确认账本为准。
        </p>
      </details>
      <details>
        <summary>展开基准成本与公司行动</summary>
        <dl className="sa-details">
          <div>
            <dt>基准持仓累计成本</dt>
            <dd>{money(position?.cost ?? '0')}</dd>
          </div>
          <div>
            <dt>基准累计交易费用</dt>
            <dd>{money(account.fees)}</dd>
          </div>
          <div>
            <dt>基准未到账应收</dt>
            <dd>{money(account.corporate.receivables)}</dd>
          </div>
          <div>
            <dt>基准预提税应付</dt>
            <dd>{money(account.corporate.payables)}</dd>
          </div>
          <div>
            <dt>基准累计净分红到账</dt>
            <dd>{money(account.corporate.net_dividend_paid)}</dd>
          </div>
          <div>
            <dt>基准累计已扣分红税</dt>
            <dd>{money(account.corporate.dividend_tax_paid)}</dd>
          </div>
        </dl>
        <p className="sa-muted">
          已付净分红包含在基准现金中，不重复相加；交易费用不包含分红预提税。以上是已入账事实，不代表公司行动覆盖完整。
        </p>
      </details>
      <details>
        <summary>展开基准独立性与版本标识</summary>
        <dl className="sa-details">
          <div>
            <dt>基准账户</dt>
            <dd>{account.id}</dd>
          </div>
          <div>
            <dt>配对标识</dt>
            <dd>{pair.id}</dd>
          </div>
          <div>
            <dt>预先建立时间</dt>
            <dd>{stamp(pair.created_at)}</dd>
          </div>
          <div>
            <dt>基准初始本金</dt>
            <dd>{money(account.initial_cash)}</dd>
          </div>
          <div>
            <dt>基准冻结环境</dt>
            <dd>{account.binding_hash}</dd>
          </div>
          <div>
            <dt>基准状态哈希</dt>
            <dd>{account.state_hash}</dd>
          </div>
        </dl>
      </details>
    </div>
  );
}
type BenchmarkAccountProps = {
  account: AccountDetail;
  scope: AccountScope;
  readVersion?: number;
  benchmarkRead?: AccountBenchmarkRead;
};

function BenchmarkAccountView({
  account,
  scope,
  readVersion = 0,
  benchmarkRead,
}: BenchmarkAccountProps & { benchmarkRead: AccountBenchmarkRead }) {
  const { query, generation, refresh } = benchmarkRead;
  const mismatched =
    !accountScopeMatches(account, scope) ||
    benchmarkRead.identity !== benchmarkReadIdentity(account, scope, readVersion);
  const loading = query.isPending || query.isFetching;
  return (
    <section className="panel sa-section ba-section" aria-labelledby="sa-benchmark-title">
      <div className="sa-row">
        <div>
          <h2 id="sa-benchmark-title">独立基准账户</h2>
          <p className="sa-muted">
            与策略分别核算 · {account.currency} · 此处展示独立账本，收益以本页固定比较报告为准。
          </p>
        </div>
        <Button
          className="sa-read-refresh"
          variant="outline"
          size="small"
          onClick={refresh}
          disabled={loading || mismatched}
        >
          <RefreshCw size={14} />
          刷新独立基准
        </Button>
      </div>
      {mismatched || query.isError ? (
        <div className="sa-notice sa-error" role="alert">
          <strong>独立基准读取失败</strong>
          <p>
            {benchmarkError(
              mismatched ? new BenchmarkApiError('BENCHMARK_RESPONSE_INVALID') : query.error,
            )}
          </p>
          <Button variant="outline" size="small" onClick={refresh} disabled={mismatched}>
            重新读取独立基准
          </Button>
        </div>
      ) : loading ? (
        <div className="sa-notice" role="status">
          正在读取对应账户版本的独立基准…
        </div>
      ) : query.data ? (
        <>
          <p className="sa-muted ba-context">
            策略账户 r{query.data.current_revision} · 检查 {stamp(query.data.checked_at)}
          </p>
          {query.data.status === 'linked' ? (
            <LinkedBenchmark key={`${query.data.pair.id}:${generation}`} pair={query.data.pair} />
          ) : (
            <div className="sa-notice" role="status">
              <strong>此账户未预先建立独立基准</strong>
              <p>不能根据后来价格事后补造基准；未配置不等于基准现金或收益为零。</p>
            </div>
          )}
        </>
      ) : null}
    </section>
  );
}

function StandaloneBenchmarkAccount(props: BenchmarkAccountProps) {
  const benchmarkRead = useAccountBenchmarkRead(props.account, props.scope, props.readVersion ?? 0);
  return <BenchmarkAccountView {...props} benchmarkRead={benchmarkRead} />;
}

export function BenchmarkAccount(props: BenchmarkAccountProps) {
  return props.benchmarkRead ? (
    <BenchmarkAccountView {...props} benchmarkRead={props.benchmarkRead} />
  ) : (
    <StandaloneBenchmarkAccount {...props} />
  );
}
