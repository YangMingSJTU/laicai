import { useState } from 'react';
import { useInfiniteQuery } from '@tanstack/react-query';
import { RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import type { AccountDetail, AccountScope } from './accounts-api';
import { money, quantity, stamp } from './account-format';
import {
  getValuationReports,
  initialValuationPage,
  valuationError,
  type ValuationPage,
  type ValuationReport,
} from './valuation-api';
import './valuation.css';

const jobLabels = {
  waiting: '等待后台估值',
  ready: '报告已生成',
  incomplete: '报告不完整',
  blocked: '估值被阻断',
};
function Report({
  report,
  account,
  latest,
}: {
  report: ValuationReport;
  account: AccountDetail;
  latest: boolean;
}) {
  const values = report.components;
  return (
    <div className="av-report" aria-label="固定估值报告">
      <div className="sa-row av-report-heading">
        <div>
          <p className="sa-eyebrow">
            {latest ? '最新已发表报告' : '历史固定报告'} · {report.currency}
          </p>
          <h3>估值时点 {stamp(report.as_of)}</h3>
        </div>
        <span className={`sa-status ${report.status === 'incomplete' ? 'av-incomplete' : ''}`}>
          {report.status === 'complete' ? '估值完整' : '估值不完整'}
        </span>
      </div>
      {report.account_revision < account.revision! && (
        <p className="av-revision-note">
          报告依据账户版本 r{report.account_revision}；上方当前账本为 r{account.revision}
          ，两者不是同一时点的金额。
        </p>
      )}
      <dl className="av-metrics">
        <div className="av-equity">
          <dt>
            账户权益 <span>{report.currency}</span>
          </dt>
          <dd>{money(values.equity)}</dd>
          <p>{values.equity === null ? '报告不完整，暂不可得' : '固定时点的资产合计'}</p>
        </div>
        <div>
          <dt>报告时点现金</dt>
          <dd>{money(values.cash)}</dd>
          <p>包含当时冻结资金</p>
        </div>
        <div>
          <dt>持仓市值</dt>
          <dd>{money(values.held_market_value)}</dd>
          <p>{values.held_market_value === null ? '未将已知部分冒充总额' : '按报告中的价格计量'}</p>
        </div>
        <div>
          <dt>应收款项</dt>
          <dd>{money(values.receivables)}</dd>
          <p>尚不可作为可用现金</p>
        </div>
        <div>
          <dt>应付款项</dt>
          <dd>{money(values.payables)}</dd>
          <p>从资产合计中扣除</p>
        </div>
      </dl>
      <p className="sa-muted av-equation">
        权益 = 现金 + 持仓市值 + 应收 − 应付。冻结资金属于现金，不重复相加。
      </p>
      {report.status === 'incomplete' && (
        <div className="sa-warning" role="status">
          <strong>以下原因使本报告不完整</strong>
          <ul>
            {report.reasons.map((reason, index) => (
              <li key={`${reason.code}:${index}`}>
                {reason.message}
                <span className="sa-reason-code">
                  {reason.code}
                  {reason.instrument_id ? ` · ${reason.instrument_id}` : ''}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
      <dl className="sa-details av-provenance">
        <div>
          <dt>报告发布</dt>
          <dd>{stamp(report.published_at)}</dd>
        </div>
        <div>
          <dt>证据获知截止</dt>
          <dd>{stamp(report.known_at)}</dd>
        </div>
        <div>
          <dt>报告账户版本</dt>
          <dd>r{report.account_revision}</dd>
        </div>
        <div>
          <dt>价格来源</dt>
          <dd>
            {report.sources.length
              ? [...new Set(report.sources.map((source) => source.source_id))].join(' · ')
              : report.positions.length
                ? '尚无可用价格来源'
                : '无持仓，不需要价格输入'}
          </dd>
        </div>
      </dl>
      <p className="sa-muted">晚到证据只形成新报告，不覆盖旧报告；获知时间与估值时点分别保留。</p>
      <details>
        <summary>展开报告持仓与价格依据</summary>
        {report.positions.length ? (
          <div className="av-positions">
            {report.positions.map((position) => (
              <article key={position.instrument_id}>
                <strong>{position.instrument_id}</strong>
                <dl className="sa-details">
                  <div>
                    <dt>报告持有数量</dt>
                    <dd>{quantity(position.quantity)} 份</dd>
                  </div>
                  <div>
                    <dt>报告累计成本</dt>
                    <dd>{money(position.cost)}</dd>
                  </div>
                  <div>
                    <dt>估值价格</dt>
                    <dd>
                      {position.unit_price === null
                        ? '缺失，未以零替代'
                        : quantity(position.unit_price)}
                    </dd>
                  </div>
                  <div>
                    <dt>该持仓市值</dt>
                    <dd>{money(position.market_value)}</dd>
                  </div>
                  <div>
                    <dt>价格记录引用</dt>
                    <dd>{position.source_ref ?? '无可用价格记录'}</dd>
                  </div>
                </dl>
              </article>
            ))}
          </div>
        ) : (
          <p className="sa-muted">报告时点无持仓。</p>
        )}
        {report.sources.map((source) => (
          <dl className="sa-details av-source" key={source.bar_id}>
            <div>
              <dt>来源 / 标的</dt>
              <dd>
                {source.source_id}
                <br />
                {source.instrument_id}
              </dd>
            </div>
            <div>
              <dt>价格时点</dt>
              <dd>{stamp(source.price_as_of)}</dd>
            </div>
            <div>
              <dt>来源可用时间</dt>
              <dd>{stamp(source.available_at)}</dd>
            </div>
            <div>
              <dt>证据记录时间</dt>
              <dd>{stamp(source.recorded_at)}</dd>
            </div>
            <div>
              <dt>快照 / 价格记录</dt>
              <dd>
                {source.snapshot_id}
                <br />
                {source.bar_id}
              </dd>
            </div>
            <div>
              <dt>输入内容哈希</dt>
              <dd>{source.input_hash}</dd>
            </div>
          </dl>
        ))}
      </details>
      <details>
        <summary>展开报告金额与版本标识</summary>
        <dl className="sa-details">
          <div>
            <dt>报告冻结现金</dt>
            <dd>{money(values.frozen_cash)}</dd>
          </div>
          <div>
            <dt>报告可用现金</dt>
            <dd>{money(values.available_cash)}</dd>
          </div>
          <div>
            <dt>报告累计费用</dt>
            <dd>{money(values.fees)}</dd>
          </div>
          <div>
            <dt>报告标识</dt>
            <dd>{report.report_id}</dd>
          </div>
          <div>
            <dt>报告账户状态哈希</dt>
            <dd>{report.account_state_hash}</dd>
          </div>
          <div>
            <dt>冻结规则绑定</dt>
            <dd>{report.binding_hash}</dd>
          </div>
        </dl>
      </details>
    </div>
  );
}

export function AccountValuation({
  account,
  scope,
  readVersion = 0,
}: {
  account: AccountDetail;
  scope: AccountScope;
  readVersion?: number;
}) {
  // A fresh read generation resets the watermark and pagination atomically.
  const [generation, setGeneration] = useState(0);
  const [selected, setSelected] = useState<string | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const query = useInfiniteQuery({
    queryKey: [
      'service',
      'account-valuations',
      scope,
      account.id,
      account.revision,
      readVersion,
      generation,
    ],
    initialPageParam: initialValuationPage,
    queryFn: ({ pageParam, signal }) => getValuationReports(account, scope, pageParam, signal),
    getNextPageParam: (last, pages, _lastParam, pageParams): ValuationPage | undefined =>
      last.next_cursor === null
        ? undefined
        : {
            cursor: last.next_cursor,
            latest: pages[0].latest_report_id,
            reports: pages.flatMap((page) => page.items.map((report) => report.report_id)),
            cursors: pageParams.flatMap((page) => (page.cursor === null ? [] : [page.cursor])),
          },
    retry: false,
    refetchOnWindowFocus: false,
  });
  const first = query.data?.pages[0];
  const reports = query.data?.pages.flatMap((page) => page.items) ?? [];
  const report =
    reports.find((item) => item.report_id === selected) ??
    reports.find((item) => item.report_id === first?.latest_report_id);
  const refresh = () => {
    setSelected(null);
    setHistoryOpen(false);
    setGeneration((current) => current + 1);
  };
  const failed = query.isError;
  const loading = query.isPending || query.isFetching;
  return (
    <section className="panel sa-section av-section" aria-labelledby="sa-valuation-title">
      <div className="sa-row">
        <div>
          <h2 id="sa-valuation-title">资产估值</h2>
          <p className="sa-muted">固定报告与上方当前现金分别展示；读取不会生成报告。</p>
        </div>
        <Button variant="outline" size="small" onClick={refresh} disabled={loading}>
          <RefreshCw size={14} />
          刷新估值报告
        </Button>
      </div>
      {failed ? (
        <div className="sa-notice sa-error" role="alert">
          <strong>估值报告读取失败</strong>
          <p>{valuationError(query.error)}</p>
          <Button variant="outline" size="small" onClick={refresh}>
            重新读取报告
          </Button>
        </div>
      ) : loading ? (
        <div className="sa-notice" role="status">
          {query.isFetchingNextPage ? '正在读取同一报告集的历史记录…' : '正在读取固定估值报告…'}
        </div>
      ) : (
        <>
          {first?.job && (
            <div className="av-job">
              <span>{jobLabels[first.job.status]}</span>
              {first.job.reason_code && <code>{first.job.reason_code}</code>}
              <span>
                最近检查 {first.job.last_checked_at ? stamp(first.job.last_checked_at) : '尚未检查'}
              </span>
              <span>
                下次检查 {first.job.next_check_at ? stamp(first.job.next_check_at) : '暂无计划'}
              </span>
            </div>
          )}
          {report ? (
            <Report
              report={report}
              account={account}
              latest={report.report_id === first?.latest_report_id}
            />
          ) : (
            <div className="sa-notice" role="status">
              <strong>
                {first?.job?.status === 'blocked' ? '尚无报告，后台估值已阻断' : '尚无固定估值报告'}
              </strong>
              <p>未生成报告不等于资产为零；当前现金与订单仍可在上方查看。</p>
            </div>
          )}
          {reports.length > 0 && (
            <details
              className="av-history"
              open={historyOpen}
              onToggle={(event) => setHistoryOpen(event.currentTarget.open)}
            >
              <summary>展开历史估值报告 · 已载入 {reports.length} 份</summary>
              <p className="sa-muted">各报告保留原时点、账户版本和输入来源，不拼接为收益曲线。</p>
              <div className="av-report-list">
                {reports.map((item) => (
                  <button
                    type="button"
                    key={item.report_id}
                    className={report?.report_id === item.report_id ? 'av-selected' : ''}
                    aria-pressed={report?.report_id === item.report_id}
                    onClick={() => setSelected(item.report_id)}
                  >
                    <span>{stamp(item.as_of)}</span>
                    <span>
                      r{item.account_revision} · {item.status === 'complete' ? '完整' : '不完整'}
                      {item.report_id === first?.latest_report_id ? ' · 最新' : ''}
                    </span>
                    <small>发布 {stamp(item.published_at)}</small>
                  </button>
                ))}
              </div>
              {query.hasNextPage ? (
                <>
                  <p className="sa-muted">
                    仅显示已载入报告，并非全部历史；后续页沿用本次固定报告集。
                  </p>
                  <Button variant="outline" size="small" onClick={() => void query.fetchNextPage()}>
                    加载更多历史报告
                  </Button>
                </>
              ) : (
                <p className="sa-muted">本次固定报告集已全部载入。</p>
              )}
            </details>
          )}
        </>
      )}
    </section>
  );
}
