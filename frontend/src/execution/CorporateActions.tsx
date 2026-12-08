import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import type { AccountDetail, AccountScope } from './accounts-api';
import { money, quantity, stamp } from './account-format';
import { corporateError, getCorporateActions, type CorporateAction } from './corporate-api';
import './corporate-actions.css';

const stageLabels = {
  scheduled: '计划尚未入账',
  recorded: '资格已登记',
  accrued: '应收已确认',
  paid: '分红已到账',
  applied: '份额已调整',
  blocked: '处理被阻断',
};
const stepLabels = {
  record: '资格登记',
  accrue: '除息应收 / 预提税',
  pay: '净额到账',
  split: '份额调整',
};
const reasons: Record<string, string> = {
  ACTION_TERMS_CONFLICT: '同一行动的条款发生冲突，未重复入账。',
  ACTION_FRACTIONAL_UNSUPPORTED: '碎股份额的现金替代尚不支持，未补造现金。',
  ACTION_PENDING_ORDER: '相关订单尚待确认，不能猜测分红资格或改变股份单位。',
  ACTION_SPLIT_LATE: '拆合股证据晚到，不能用当前持仓改写过去。',
  ACTION_PAYMENT_UNCONFIRMED: '分红到账证据尚未确认，应收不等于可用现金。',
  ACTION_HISTORY_OMITTED: '最新来源遗漏已入账行动；原有财务事实继续保留。',
  CORPORATE_APPROVAL_EXPIRED: '公司行动依据已超过核验有效期，等待后台重新检查。',
  CORPORATE_EVIDENCE_MISSING: '缺少可核验的公司行动依据。',
  COVERAGE_UNPROVEN: '公司行动覆盖尚未证明，空记录不代表没有行动。',
  SOURCE_NOT_APPROVED: '公司行动来源尚未通过核验。',
};
function Reason({ code }: { code: string }) {
  return (
    <p className="sa-warning">
      {reasons[code] ?? '公司行动核验尚未通过，请查看保留的原因码。'}
      <span className="sa-reason-code">{code}</span>
    </p>
  );
}
const shares = (value: string | null) => (value === null ? '尚未入账' : `${quantity(value)} 份`);
const amount = (value: string | null) => (value === null ? '尚未入账' : money(value));
function ActionItem({ action }: { action: CorporateAction }) {
  const dividend = action.dividend;
  const split = action.split;
  return (
    <article className="ca-item">
      <div className="sa-row">
        <div>
          <strong>
            {dividend ? '现金分红' : split && split.ratio.split('.')[0] === '0' ? '合股' : '拆股'}
          </strong>
          <span className="ca-date">{stamp(dividend?.ex_at ?? split!.effective_at)}</span>
        </div>
        <span className={`sa-status ${action.financial_stage === 'blocked' ? 'ca-blocked' : ''}`}>
          {stageLabels[action.financial_stage]}
        </span>
      </div>
      <p className="ca-item-summary">
        {dividend ? (
          <>
            剩余税前应收 {amount(dividend.gross_receivable)} · 剩余预提税应付{' '}
            {amount(dividend.tax_payable)} · 净额到账 {amount(dividend.net_cash_paid)}
          </>
        ) : (
          <>
            数量 {shares(split!.quantity_before)} → {shares(split!.quantity_after)} · 比例{' '}
            {split!.ratio}（新 / 旧）
          </>
        )}
      </p>
      {action.reason_code && <Reason code={action.reason_code} />}
      <details>
        <summary>展开{dividend ? '分红阶段与依据' : '拆合股详情与依据'}</summary>
        <ol className="ca-timeline">
          {action.stages.map((stage) => (
            <li key={stage.stage} className={stage.event_id ? 'ca-booked' : ''}>
              <div className="sa-row">
                <strong>{stepLabels[stage.stage]}</strong>
                <span>{stage.event_id ? '已入账' : '尚未入账'}</span>
              </div>
              <p>计划生效 {stamp(stage.effective_at)}</p>
              <p>实际入账 {stage.booked_at ? stamp(stage.booked_at) : '尚未发生'}</p>
              {stage.event_id && <small>账本事件 {stage.event_id}</small>}
            </li>
          ))}
        </ol>
        <dl className="sa-details">
          {dividend ? (
            <>
              <div>
                <dt>登记资格份数</dt>
                <dd>{shares(dividend.entitlement_quantity)}</dd>
              </div>
              <div>
                <dt>每份税前分红</dt>
                <dd>{quantity(dividend.gross_per_share)}</dd>
              </div>
              <div>
                <dt>预提税率（比例）</dt>
                <dd>{quantity(dividend.withholding_rate)}</dd>
              </div>
              <div>
                <dt>分红债权标识</dt>
                <dd>{dividend.claim_id}</dd>
              </div>
            </>
          ) : (
            <>
              <div>
                <dt>调整前总成本</dt>
                <dd>{amount(split!.cost_before)}</dd>
              </div>
              <div>
                <dt>调整后总成本</dt>
                <dd>{amount(split!.cost_after)}</dd>
              </div>
              <div>
                <dt>碎股处理</dt>
                <dd>
                  {split!.fractional_status === 'unsupported'
                    ? '暂不支持；保留精确份额，不补造现金'
                    : split!.fractional_status === 'none'
                      ? '无碎股待处理'
                      : '尚未确认'}
                </dd>
              </div>
              <div>
                <dt>拆合口径</dt>
                <dd>只改变份额，不改变总成本；不视为买卖或收益。</dd>
              </div>
            </>
          )}
          <div>
            <dt>行动标识</dt>
            <dd>{action.action_id}</dd>
          </div>
          <div>
            <dt>冻结条款哈希</dt>
            <dd>{action.terms_hash}</dd>
          </div>
        </dl>
        {action.source ? (
          <dl className="sa-details ca-source">
            <div>
              <dt>行动来源</dt>
              <dd>{action.source.source_id}</dd>
            </div>
            <div>
              <dt>来源可用时间</dt>
              <dd>{stamp(action.source.available_at)}</dd>
            </div>
            <div>
              <dt>回执记录时间</dt>
              <dd>{stamp(action.source.recorded_at)}</dd>
            </div>
            <div>
              <dt>回执 / 输入哈希</dt>
              <dd>
                {action.source.receipt_id}
                <br />
                {action.source.input_hash}
              </dd>
            </div>
          </dl>
        ) : (
          <p className="sa-muted">尚无可展示的来源回执，不代表无需核验。</p>
        )}
      </details>
    </article>
  );
}
export function CorporateActions({
  account,
  scope,
  readVersion = 0,
}: {
  account: AccountDetail;
  scope: AccountScope;
  readVersion?: number;
}) {
  const [generation, setGeneration] = useState(0);
  const [shown, setShown] = useState(5);
  const query = useQuery({
    queryKey: [
      'service',
      'corporate-actions',
      scope,
      account.id,
      account.revision,
      account.state_hash,
      readVersion,
      generation,
    ],
    queryFn: ({ signal }) => getCorporateActions(account, scope, signal),
    retry: false,
    refetchOnWindowFocus: false,
  });
  const loading = query.isPending || query.isFetching;
  const report = query.data;
  const refresh = () => {
    setShown(5);
    setGeneration((value) => value + 1);
  };
  return (
    <section className="panel sa-section ca-section" aria-labelledby="sa-corporate-title">
      <div className="sa-row">
        <div>
          <h2 id="sa-corporate-title">公司行动</h2>
          <p className="sa-muted">
            分红与份额调整分别记账；核算事实与处理计划分开呈现，不在页面补录。
          </p>
        </div>
        <Button variant="outline" size="small" onClick={refresh} disabled={loading}>
          <RefreshCw size={14} />
          刷新公司行动
        </Button>
      </div>
      {query.isError ? (
        <div className="sa-notice sa-error" role="alert">
          <strong>公司行动读取失败</strong>
          <p>{corporateError(query.error)}</p>
          <Button variant="outline" size="small" onClick={refresh}>
            重新读取公司行动
          </Button>
        </div>
      ) : loading ? (
        <div className="sa-notice" role="status">
          正在读取对应账户版本的公司行动…
        </div>
      ) : (
        report && (
          <>
            <div className="ca-context">
              <span>
                {report.coverage.status === 'ready'
                  ? '覆盖已核验'
                  : report.coverage.status === 'blocked'
                    ? '覆盖被阻断'
                    : '覆盖尚未核验'}
              </span>
              <span>账户版本 r{report.account_revision}</span>
              <span>最近核验 {report.checked_at ? stamp(report.checked_at) : '尚未核验'}</span>
              {report.job && (
                <span>
                  后台
                  {report.job.status === 'waiting'
                    ? '等待检查'
                    : report.job.status === 'ready'
                      ? '已完成检查'
                      : '检查被阻断'}
                </span>
              )}
            </div>
            {report.coverage.reason_code && <Reason code={report.coverage.reason_code} />}
            {report.job?.reason_code && report.job.reason_code !== report.coverage.reason_code && (
              <Reason code={report.job.reason_code} />
            )}
            <dl className="ca-metrics">
              <div>
                <dt>未到账应收</dt>
                <dd>{money(report.totals.receivables)}</dd>
                <p>已入账，不等于可用现金</p>
              </div>
              <div>
                <dt>预提税应付</dt>
                <dd>{money(report.totals.payables)}</dd>
                <p>到账时扣除并冲销</p>
              </div>
              <div>
                <dt>累计净分红到账</dt>
                <dd>{money(report.totals.net_dividend_paid)}</dd>
                <p>已计入现金，不重复相加</p>
              </div>
            </dl>
            <p className="sa-muted">
              以上为已入账事实合计，不代表未知行动为零。交易费用不包含分红预提税。
            </p>
            {report.items.length ? (
              <div className="ca-items">
                {report.items.slice(0, shown).map((action) => (
                  <ActionItem
                    key={`${account.id}:${generation}:${action.action_id}`}
                    action={action}
                  />
                ))}
              </div>
            ) : (
              <p className="sa-empty-line">
                {report.coverage.status === 'ready'
                  ? '本次已核验覆盖内没有公司行动记录。'
                  : '尚无可展示行动；覆盖未通过，不能认定没有分红或拆合股。'}
              </p>
            )}
            {shown < report.items.length && (
              <div className="ca-more">
                <p className="sa-muted">
                  当前显示 {shown} / {report.items.length} 项，更多记录在本页展开。
                </p>
                <Button
                  variant="outline"
                  size="small"
                  onClick={() => setShown((value) => value + 20)}
                >
                  展开更多公司行动
                </Button>
              </div>
            )}
            <details>
              <summary>展开累计核算与覆盖说明</summary>
              <dl className="sa-details">
                <div>
                  <dt>累计税前分红应收</dt>
                  <dd>{money(report.totals.gross_dividend_accrued)}</dd>
                </div>
                <div>
                  <dt>累计预提分红税</dt>
                  <dd>{money(report.totals.dividend_tax_accrued)}</dd>
                </div>
                <div>
                  <dt>累计已扣分红税</dt>
                  <dd>{money(report.totals.dividend_tax_paid)}</dd>
                </div>
                <div>
                  <dt>核验覆盖区间</dt>
                  <dd>
                    {report.coverage.covered_from
                      ? `${stamp(report.coverage.covered_from)} — ${stamp(report.coverage.covered_through)}`
                      : '尚未证明'}
                  </dd>
                </div>
                <div>
                  <dt>后台最近 / 下次检查</dt>
                  <dd>
                    {report.job?.last_checked_at ? stamp(report.job.last_checked_at) : '尚未检查'}
                    <br />
                    {report.job ? stamp(report.job.next_check_at) : '暂无计划'}
                  </dd>
                </div>
              </dl>
              <p className="sa-muted">
                暂停、停止或归档不抹去已登记资格；公司行动处理状态与账户运行状态分别保留。固定估值报告有独立时点，不用本区当前金额覆盖旧报告。
              </p>
            </details>
          </>
        )
      )}
    </section>
  );
}
