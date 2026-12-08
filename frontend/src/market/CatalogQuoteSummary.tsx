import { ChevronDown, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import type { Instrument } from './api';
import type { MarketSummaryItem } from './market-summaries-api';
import { summaryForInstrument } from './catalog-summary-identity';
import { summaryComparison, summaryPrice } from './market-summaries-format';
import type { useMarketSummaries } from './use-market-summaries';

type SummaryState = ReturnType<typeof useMarketSummaries>;
const qualityLabels = {
  LATEST_COMPLETED_SESSION: '已覆盖最近完成日线',
  LATER_COMPLETED_SESSION: '有较新完成日线尚未收取',
  CALENDAR_COVERAGE_ENDED: '已超出所核验日历覆盖',
  NOT_COLLECTED: '尚未采集日线',
  NOT_PERMITTED: '日线展示未开放',
};

export function CatalogQuoteSummary({
  item,
  current,
  pending,
}: {
  item: MarketSummaryItem | undefined;
  current: boolean;
  pending: boolean;
}) {
  const quote = item?.quote;
  const comparison = quote?.comparison ? summaryComparison(quote.comparison) : undefined;
  const state = quote ? (current ? item.quality.status : 'unconfirmed') : 'unavailable';
  return (
    <span className="catalog-quote" data-state={state} aria-label="盘后报价摘要">
      {quote ? (
        <>
          <span className="catalog-quote-price">
            {summaryPrice(quote.price)}
            <small>
              {item.instrument.currency} / {quote.unit === 'share' ? '股' : '份'}
            </small>
          </span>
          <span
            className="catalog-quote-change"
            data-direction={current ? comparison?.direction : undefined}
          >
            {comparison ? (
              <>
                <span>{comparison.delta}</span>
                <span>{comparison.percent}</span>
              </>
            ) : (
              '涨跌待核验'
            )}
          </span>
          <span className="catalog-quote-date">
            <time dateTime={quote.trading_date}>{quote.trading_date}</time>
            <span>
              {!current
                ? '原快照 · 当前未核对'
                : item.quality.status === 'older_snapshot'
                  ? '历史快照'
                  : quote.trade_status === 'suspended'
                    ? '当日停牌记录'
                    : '已完成日线'}
            </span>
          </span>
        </>
      ) : (
        <>
          <span className="catalog-quote-empty">—</span>
          <span className="catalog-quote-date">
            {pending
              ? '正在读取报价'
              : item
                ? qualityLabels[item.quality.reason_code]
                : '报价待核对'}
          </span>
        </>
      )}
    </span>
  );
}

export function CatalogQuoteStatus({ state }: { state: SummaryState }) {
  const { query, snapshot, current, expired } = state;
  return (
    <div className="catalog-quote-status" data-current={current}>
      <div aria-live="polite">
        <strong>盘后行情</strong>
        <span>不复权 · 非实时</span>
        {!snapshot && !query.isFetching && <span>报价暂不可用，目录与自选仍可使用。</span>}
        {snapshot && !current && (
          <span className="catalog-quote-warning">
            {expired ? '核对状态已过期' : '本次读取未完成'} · 所列报价仅为原快照
          </span>
        )}
      </div>
      <Button
        variant="link"
        size="small"
        onClick={() => void query.refetch()}
        disabled={query.isFetching}
      >
        <RefreshCw size={13} className={query.isFetching ? 'spin' : undefined} />
        {query.isFetching ? '正在读取' : '重新读取报价'}
      </Button>
    </div>
  );
}

function Stamp({ value, missing = '来源未提供' }: { value: string | null; missing?: string }) {
  return value === null ? (
    missing
  ) : (
    <>
      <span>
        {new Intl.DateTimeFormat('zh-CN', {
          timeZone: 'Asia/Shanghai',
          dateStyle: 'short',
          timeStyle: 'medium',
          hour12: false,
        }).format(new Date(value))}{' '}
        · 北京时间
      </span>
      <code>{value}</code>
    </>
  );
}

export function CatalogQuoteEvidence({
  state,
  instruments,
}: {
  state: SummaryState;
  instruments: Instrument[];
}) {
  const { snapshot, current } = state;
  if (!snapshot) return null;
  const items = instruments.flatMap((instrument) => {
    const item = summaryForInstrument(snapshot, instrument);
    return item ? [item] : [];
  });
  if (!items.length) return null;
  return (
    <details className="catalog-quote-evidence">
      <summary>
        报价口径与来源 <ChevronDown size={14} />
      </summary>
      <p>
        涨跌是所列不复权价格的比较，不代表持有或总收益。各品种使用各自基准；重新读取只访问本机记录，不触发采集。
      </p>
      <dl className="catalog-quote-read-clock">
        <div>
          <dt>{current ? '本机摘要核对' : '原摘要核对 · 当前未确认'}</dt>
          <dd>
            <Stamp value={snapshot.checked_at} />
          </dd>
        </div>
      </dl>
      {items.map((item) => {
        const quote = item.quote;
        return (
          <section key={item.instrument.id} aria-label={`${item.instrument.name} 报价依据`}>
            <h3>
              {item.instrument.name} <small>{item.instrument.id}</small>
            </h3>
            <p>
              {qualityLabels[item.quality.reason_code]}
              {!current ? '；本次尚未重新核对。' : '。'}
            </p>
            {quote && (
              <dl>
                <div>
                  <dt>报价口径</dt>
                  <dd>
                    不复权 · {item.instrument.currency} · 元 /{' '}
                    {quote.unit === 'share' ? '股' : '份'}
                  </dd>
                </div>
                <div>
                  <dt>日线日期</dt>
                  <dd>
                    {quote.trading_date}
                    {quote.trade_status === 'suspended'
                      ? ' · 来源标记该日停牌，不表示当前状态'
                      : ''}
                  </dd>
                </div>
                <div>
                  <dt>涨跌基准</dt>
                  <dd>
                    {quote.comparison ? (
                      <>
                        <span>
                          {quote.comparison.basis === 'source_preclose'
                            ? '来源昨收'
                            : '同快照前一完成收盘'}{' '}
                          · {summaryPrice(quote.comparison.reference_price)}
                        </span>
                        <span>
                          {quote.comparison.reference_date ?? '来源未提供基准日期，不按前一行推定'}
                        </span>
                      </>
                    ) : (
                      '无同快照上一完成日线，不推算涨跌'
                    )}
                  </dd>
                </div>
                <div>
                  <dt>规则完成时点</dt>
                  <dd>
                    <Stamp
                      value={quote.completed_at}
                      missing="未单列该行完成时点，不以整批完成替代"
                    />
                  </dd>
                </div>
                <div>
                  <dt>来源发布时间</dt>
                  <dd>
                    <Stamp value={quote.source_published_at} />
                  </dd>
                </div>
                <div>
                  <dt>
                    {quote.anchors.kind === 'stock_daily_receipt'
                      ? '本次整批收取完成'
                      : '原日线收取时点'}
                  </dt>
                  <dd>
                    <Stamp value={quote.received_at} />
                  </dd>
                </div>
                <div>
                  <dt>本次事实登记</dt>
                  <dd>
                    <Stamp
                      value={quote.recorded_at}
                      missing="未单列登记时点，不以判断生成时间替代"
                    />
                  </dd>
                </div>
                <div>
                  <dt>事实快照</dt>
                  <dd>
                    <code>{quote.anchors.snapshot_id}</code>
                  </dd>
                </div>
                {quote.anchors.kind === 'stock_daily_receipt' ? (
                  <>
                    <div>
                      <dt>本次读取收据</dt>
                      <dd>
                        <code>{quote.anchors.receipt_id}</code>
                        <span>独立收据序号 {quote.anchors.receipt_ordinal}</span>
                      </dd>
                    </div>
                    <div>
                      <dt>原日线摘要</dt>
                      <dd>
                        <code>{quote.anchors.row_hash}</code>
                      </dd>
                    </div>
                  </>
                ) : (
                  <>
                    <div>
                      <dt>原快照关联记录</dt>
                      <dd>
                        <code>{quote.anchors.observation_id}</code>
                        <span>关联事实，不代替策略判断或研究许可</span>
                      </dd>
                    </div>
                    <div>
                      <dt>原日线修订</dt>
                      <dd>
                        <code>{quote.anchors.bar_id}</code>
                      </dd>
                    </div>
                    <div>
                      <dt>比较日线修订</dt>
                      <dd>
                        {quote.anchors.previous_bar_id ? (
                          <code>{quote.anchors.previous_bar_id}</code>
                        ) : (
                          '无上一完成日线'
                        )}
                      </dd>
                    </div>
                  </>
                )}
              </dl>
            )}
          </section>
        );
      })}
    </details>
  );
}
