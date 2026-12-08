import { RefreshCw } from 'lucide-react';
import { useState } from 'react';
import { Button } from '../components/ui/button';
import type { MarketCoverage } from './market-coverage-api';
import type { MarketSessionProjection } from './market-session-projection-api';
import { useMarketCoverage } from './use-market-coverage';
import './market-coverage.css';

const labels = {
  complete: '所列封存区间完整',
  later_completed_sessions: '有更晚已完成交易日尚未收录',
  calendar_unknown: '日历覆盖外日期未知',
};
export function MarketCoverageStatus({
  coverage,
  sessionProjection,
  checking = false,
  failed = false,
  stock = false,
  onRecheck,
}: {
  coverage: MarketCoverage | undefined;
  sessionProjection?: MarketSessionProjection | null;
  checking?: boolean;
  failed?: boolean;
  stock?: boolean;
  onRecheck: () => void;
}) {
  const { expired } = useMarketCoverage(coverage);
  const current = !!coverage && !checking && !failed && !expired;
  return (
    <div className="market-coverage" role="group" aria-label="行情覆盖状态">
      <p role="status">
        {checking
          ? '正在重新核对覆盖状态'
          : failed || !coverage
            ? '覆盖状态未核对'
            : expired
              ? '覆盖状态已过期，待重新核对'
              : labels[coverage.status]}
        {current && <small> · 按原快照与已核日历</small>}
      </p>
      {current && (
        <p className="market-coverage-snapshot">
          价格记录至 <time dateTime={coverage.range.last_date}>{coverage.range.last_date}</time>
          {coverage.status === 'later_completed_sessions' && (
            <span className="market-coverage-missing">
              本快照之后另有 <strong>{coverage.later_completed_count}</strong> 个已完成交易日未收录
            </span>
          )}
          {coverage.status === 'calendar_unknown' && <span>日历范围外不能判断未收录日期</span>}
        </p>
      )}
      <details>
        <summary>覆盖依据</summary>
        <p>
          {stock
            ? '重新读取当前日线及其覆盖依据，可能取得新收据。'
            : '仅重新核对当前快照上下文与当前范围；不切换到其他快照，不采集来源。'}{' '}
          覆盖范围指完整封存快照，不是图中局部窗口；未完成日与闭市日不算缺数，日历外未知不是零。
        </p>
        {!!sessionProjection?.missing_completed_dates.length && (
          <UnrecordedDates
            key={JSON.stringify(sessionProjection.missing_completed_dates)}
            dates={sessionProjection.missing_completed_dates}
            current={current}
          />
        )}
        <Button variant="link" size="small" disabled={checking} onClick={onRecheck}>
          <RefreshCw size={14} className={checking ? 'spin' : ''} />
          {stock ? '重新读取日线及覆盖状态' : '重新核对覆盖状态'}
        </Button>
        {coverage && (
          <dl>
            <div>
              <dt>原检查结果</dt>
              <dd>
                {labels[coverage.status]}
                {!current && ' · 原结果，不作当前依据'}
              </dd>
            </div>
            <div>
              <dt>完整封存区间</dt>
              <dd>
                <time dateTime={coverage.range.first_date}>{coverage.range.first_date}</time> 至{' '}
                <time dateTime={coverage.range.last_date}>{coverage.range.last_date}</time> · 已收{' '}
                {coverage.range.observed_count} / 应有 {coverage.range.expected_count} 条
              </dd>
            </div>
            <div>
              <dt>更晚已完成交易日</dt>
              <dd>
                {coverage.later_completed_count === null
                  ? '未知'
                  : coverage.later_completed_count + ' 日'}{' '}
                · 已核完成至 {coverage.latest_completed_date ?? '未知'}
              </dd>
            </div>
            <div>
              <dt>覆盖检查 / 到期</dt>
              <dd>
                <time dateTime={coverage.checked_at}>{coverage.checked_at}</time>
                <br />
                <time dateTime={coverage.expires_at}>{coverage.expires_at}</time>
              </dd>
            </div>
            <div>
              <dt>本快照末日完成点 / 下一已核完成点</dt>
              <dd>
                <time dateTime={coverage.completion.last_bar_completed_at}>
                  {coverage.completion.last_bar_completed_at}
                </time>
                <br />
                {coverage.completion.next_session_completed_at ? (
                  <time dateTime={coverage.completion.next_session_completed_at}>
                    {coverage.completion.next_session_completed_at}
                  </time>
                ) : (
                  '已核日历未提供后续完成点'
                )}
              </dd>
            </div>
            <div>
              <dt>完成口径</dt>
              <dd>
                {coverage.completion.rule === 'baostock_1730'
                  ? '北京时间17:30来源完成规则'
                  : '工程夹具：原日历收盘后30分钟'}{' '}
                · {coverage.calendar.timezone}
              </dd>
            </div>
            {coverage.anchor.kind === 'etf' ? (
              <>
                <div>
                  <dt>同锚上下文</dt>
                  <dd>
                    <code>{coverage.anchor.view_context.id}</code>
                  </dd>
                </div>
                <div>
                  <dt>品种 / 快照 / 原输入截止</dt>
                  <dd>
                    <code>{coverage.anchor.view_context.instrument_id}</code>
                    <code>{coverage.anchor.view_context.snapshot_id}</code>
                    <time dateTime={coverage.anchor.view_context.quote_cutoff}>
                      {coverage.anchor.view_context.quote_cutoff}
                    </time>
                  </dd>
                </div>
                <div>
                  <dt>原策略引用</dt>
                  <dd>
                    <code>{coverage.anchor.view_context.strategy_result_id ?? '无'}</code>
                  </dd>
                </div>
              </>
            ) : (
              <>
                <div>
                  <dt>品种 / 独立快照</dt>
                  <dd>
                    <code>{coverage.anchor.instrument_id}</code>
                    <code>{coverage.anchor.snapshot_id}</code>
                  </dd>
                </div>
                <div>
                  <dt>本收据</dt>
                  <dd>
                    <code>{coverage.anchor.receipt_id}</code> · 序号{' '}
                    {coverage.anchor.receipt_ordinal}
                  </dd>
                </div>
              </>
            )}
            <div>
              <dt>原日历与覆盖</dt>
              <dd>
                <code>{coverage.calendar.calendar_id}</code>
                {coverage.calendar.covered_start} 至 {coverage.calendar.covered_end}
                <br />
                <time dateTime={coverage.calendar.as_of}>{coverage.calendar.as_of}</time>
              </dd>
            </div>
            <div>
              <dt>日历证据 / 封存摘要</dt>
              <dd>
                <code>{coverage.calendar.evidence_hash}</code>
                <code>{coverage.calendar.sealed_hash}</code>
              </dd>
            </div>
          </dl>
        )}
      </details>
    </div>
  );
}

function UnrecordedDates({ dates, current }: { dates: string[]; current: boolean }) {
  const [count, setCount] = useState(30);
  const remaining = dates.length - count;
  return (
    <section className="market-session-dates" aria-label="未收录日期说明">
      <p>
        {current ? '本次核对的未收录日期' : '原检查记录的日期，不作当前缺数判断'}
        <small>仅指本快照，不代表其他快照尚未采集，也不表示停牌。</small>
      </p>
      <ul aria-label="本快照未收录的已完成交易日" data-current={current}>
        {dates.slice(0, count).map((date) => (
          <li key={date}>
            <time dateTime={date}>{date}</time>
          </li>
        ))}
      </ul>
      {remaining > 0 && (
        <Button variant="link" size="small" onClick={() => setCount((value) => value + 30)}>
          再显示{Math.min(30, remaining)}日 · 余{remaining}日
        </Button>
      )}
    </section>
  );
}
