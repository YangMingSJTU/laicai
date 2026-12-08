import { useState } from 'react';
import { ChevronDown, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import { decimalText } from '../execution/account-format';
import {
  cashYieldPercent,
  fundCashYieldReasons,
  FundCashYieldApiError,
} from './fund-cash-yield-api';
import type { FundCashYieldState } from './use-fund-cash-yield';
import { FundCashRefreshStatus } from './FundCashRefresh';
import './fund-cash-yield.css';

function explanation(state: FundCashYieldState) {
  if (state.disabled) return '资料展示已停用';
  if (!state.eligible) return '此口径暂不适用';
  if (state.checking) return '正在核验同锚价格与分配来源';
  if (
    state.invalid ||
    (state.query.error instanceof FundCashYieldApiError &&
      state.query.error.code === 'INVALID_RESPONSE')
  )
    return '响应未通过核验，旧比例已撤下';
  if (
    state.query.error instanceof FundCashYieldApiError &&
    [403, 404, 409].includes(state.query.error.status)
  )
    return state.query.error.status === 409
      ? '价格上下文已变化，请刷新品种'
      : '展示依据已撤回，旧比例已撤下';
  if (state.query.isError) return '读取未确认，不沿用旧比例';
  if (state.response?.status === 'unknown') return fundCashYieldReasons[state.response.reason_code];
  if (state.expired && state.query.data) return '核验已到期，请重新读取';
  return '等待完整来源核验';
}
export function FundCashYieldMetric({ state }: { state: FundCashYieldState }) {
  if (!state.eligible) return null;
  const ready = state.response?.status === 'ready' ? state.response : undefined;
  return (
    <div className="fcy-quote-stat">
      <dt>近12月现金分配率</dt>
      <dd>{ready ? cashYieldPercent(ready.result) : '—'}</dd>
      <p>{ready ? `截至 ${ready.price.date} · 税前` : explanation(state)}</p>
    </div>
  );
}
export function FundCashYield({ state }: { state: FundCashYieldState }) {
  const [expanded, setExpanded] = useState(false);
  if (!state.eligible) return null;
  const response = state.response,
    ready = response?.status === 'ready' ? response : undefined;
  const source = response?.source;
  return (
    <section className="panel detail-section real-detail fcy-panel" aria-label="近12月现金分配率">
      <div className="section-heading">
        <div>
          <h2>近12月现金分配率</h2>
          <p className="real-section-caption">税前现金 / 同锚不复权收盘价 · 不是总收益</p>
        </div>
        {!state.disabled && (
          <Button
            variant="ghost"
            size="small"
            onClick={() => void state.query.refetch()}
            disabled={state.checking}
          >
            <RefreshCw size={14} className={state.checking ? 'spin' : ''} />
            重新读取分配率
          </Button>
        )}
      </div>
      <div className="fcy-summary">
        <strong>{ready ? cashYieldPercent(ready.result) : '—'}</strong>
        <div>
          <p role="status" aria-label="分配率核验状态">
            {ready
              ? `价格日期 ${ready.price.date} · ${decimalText(ready.price.close, 8, true)} 元 / 份`
              : explanation(state)}
          </p>
          {ready && (
            <p>
              统计窗口 ({ready.result.window_start_exclusive}, {ready.result.window_end_inclusive}]
            </p>
          )}
        </div>
      </div>
      {ready && (
        <p className="fcy-boundary">
          依赖官方完整公告目录与已审核报告的条件性覆盖；实际市场除息不等于个人支付到账。
        </p>
      )}
      {response && (
        <details
          className="fcy-evidence"
          open={expanded}
          onToggle={(event) => setExpanded(event.currentTarget.open)}
        >
          <summary>
            展开计算、来源与覆盖依据
            <ChevronDown size={14} />
          </summary>
          <dl>
            <div>
              <dt>同锚原始价格</dt>
              <dd>
                {response.price.close} CNY / 份 · {response.price.date}
              </dd>
            </div>
            <div>
              <dt>价格输入截止</dt>
              <dd>
                <time>{response.price.cutoff}</time>
              </dd>
            </div>
            <div>
              <dt>价格行 / 上下文</dt>
              <dd>
                <code>{response.price.bar_id}</code>
                <br />
                <code>{response.view_context.id}</code>
              </dd>
            </div>
            <div>
              <dt>核验 / 到期</dt>
              <dd>
                <time>{response.checked_at}</time>
                <br />
                <time>{response.expires_at}</time>
              </dd>
            </div>
            {ready && (
              <>
                <div>
                  <dt>每份窗口现金（精确）</dt>
                  <dd>
                    {ready.result.cash_per_unit.numerator} /{' '}
                    {ready.result.cash_per_unit.denominator} 元 / 份
                  </dd>
                </div>
                <div>
                  <dt>分配率（精确比值）</dt>
                  <dd>
                    {ready.result.yield_ratio.numerator} / {ready.result.yield_ratio.denominator}
                  </dd>
                </div>
                <div>
                  <dt>百分数显示口径</dt>
                  <dd>
                    {ready.result.yield_percent}% ·
                    六位小数，四舍五入；摘要保留两位，小正值显示低于0.01%
                  </dd>
                </div>
                <div>
                  <dt>公开信息核验截止</dt>
                  <dd>
                    <time>{ready.result.knowledge_cutoff}</time>
                    <br />
                    公开依据按价格日末与原行情截止较早者核验；不是当时实际收取或精确发布时间。
                  </dd>
                </div>
                <div>
                  <dt>来源政策 / 覆盖</dt>
                  <dd>
                    <code>{ready.result.policy_id}</code>
                    <br />
                    {ready.result.coverage_start} 至 {ready.result.coverage_end}
                    ；不是上述12个月窗口起点
                  </dd>
                </div>
              </>
            )}
            {source && (
              <>
                <div>
                  <dt>完整目录范围</dt>
                  <dd>
                    {source.ranges.map((range) => (
                      <p key={range.start}>
                        {range.start} 至 {range.end}
                      </p>
                    ))}
                    每轮 {source.pages_per_round} 页 · {source.row_count} 条；两轮核对，不重复计数
                  </dd>
                </div>
                <div>
                  <dt>来源事实 / 选定收据</dt>
                  <dd>
                    <code>{source.snapshot_id}</code>
                    <br />
                    <code>{source.receipt_id}</code>
                    <br />第 {source.ordinal} 次收据
                  </dd>
                </div>
                <div>
                  <dt>原始来源收取区间</dt>
                  <dd>
                    <time>{source.started_at}</time>
                    <br />
                    <time>{source.completed_at}</time>
                  </dd>
                </div>
                <div>
                  <dt>实际注册时间</dt>
                  <dd>
                    <time>{source.recorded_at}</time>
                  </dd>
                </div>
              </>
            )}
          </dl>
          {ready && (
            <ul className="fcy-events">
              {ready.result.events.map((event) => (
                <li key={event.id}>
                  <strong>{event.cash_per_unit} 元 / 份</strong>
                  <span>
                    实际市场除息 {event.ex_date} · {event.included ? '计入窗口' : '窗口外，不计入'}
                  </span>
                  <p>宣告日 {event.declared_on} · 普通现金分配</p>
                  <code>{event.id}</code>
                </li>
              ))}
            </ul>
          )}
          {source?.reports.map((report) => (
            <article className="fcy-report" key={report.document_url}>
              <h3>
                {report.year}年{report.kind === 'annual' ? '年度' : '中期'}报告
              </h3>
              <p>
                公开送出日 {report.published_on} · {report.page_count} 页 · {report.document_size}{' '}
                字节
              </p>
              <p>
                原始收取 <time>{report.received_at}</time>
              </p>
              <a
                href={report.document_url}
                target="_blank"
                rel="noopener noreferrer"
                referrerPolicy="no-referrer"
              >
                查看上交所原报告
              </a>
              <code>{report.document_sha256}</code>
            </article>
          ))}
          <p className="fcy-boundary">
            税前现金分配，不含价格涨跌、费用、持仓与税务差异；非账户收益、未来分红承诺或交易许可。支付状态未核验。
          </p>
        </details>
      )}
      <FundCashRefreshStatus
        disabled={
          state.disabled ||
          (state.query.error instanceof FundCashYieldApiError && state.query.error.status === 403)
        }
      />
    </section>
  );
}
