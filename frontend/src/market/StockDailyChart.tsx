import { Component, lazy, Suspense, useMemo, type ReactNode } from 'react';
import { ChevronDown, Database, LoaderCircle, RefreshCw, ShieldCheck } from 'lucide-react';
import { Button } from '../components/ui/button';
import { MarketCoverageStatus } from './MarketCoverageStatus';
import { decimalText } from '../execution/account-format';
import { STOCK_DAILY_ID, StockDailyApiError, type StockDailyReady } from './stock-daily-api';
import type { useStockDaily } from './use-stock-daily';
import type { useStockDailyRefresh } from './use-stock-daily-refresh';
import { StockDailyRefreshStatus } from './StockDailyRefresh';
import { useStockDailyPreferences } from './browser-preferences';
import { RememberedMarketDetails } from './market-disclosures';
import type { PriceScale } from './price-index';
import type { Instrument } from './api';
import { MarketPriceComparison } from './MarketPriceComparison';
import { stockComparisonSource } from './price-comparison-source';

const PriceChart = lazy(() => import('./PriceChart'));
class PlotBoundary extends Component<
  { children: ReactNode; fallbackFooter?: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? (
      <>
        <div className="service-notice service-notice-error" role="alert">
          <Database size={18} />
          <div>
            <h3>走势图组件未能加载</h3>
            <p>组件未能加载，其他内容仍可查看，请先保存编辑后刷新页面。</p>
            <Button variant="link" size="small" onClick={() => window.location.reload()}>
              刷新页面重新载入
            </Button>
          </div>
        </div>
        {this.props.fallbackFooter}
      </>
    ) : (
      this.props.children
    );
  }
}
type Range = '1m' | '3m' | '6m' | '1y' | 'all';
const ranges: [Range, string][] = [
  ['1m', '1 月'],
  ['3m', '3 月'],
  ['6m', '6 月'],
  ['1y', '1 年'],
  ['all', '全部已接入'],
];
function firstDate(last: string, months: number) {
  const day = new Date(`${last}T00:00:00Z`);
  const result = new Date(Date.UTC(day.getUTCFullYear(), day.getUTCMonth() - months, 1));
  const finalDay = new Date(
    Date.UTC(result.getUTCFullYear(), result.getUTCMonth() + 1, 0),
  ).getUTCDate();
  result.setUTCDate(Math.min(day.getUTCDate(), finalDay));
  return result.toISOString().slice(0, 10);
}
function message(error: unknown) {
  if (!(error instanceof StockDailyApiError))
    return '尚未取得可核验日线，未使用资料报价或演示数据补图。';
  if (error.status === 403) return '日线展示能力已撤回，已撤下旧日线；资料展示独立。';
  if (error.status === 404) return '当前日线入口不可用，已撤下旧日线；不会回退到ETF历史。';
  if (error.code === 'INVALID_RESPONSE')
    return '日线响应未通过核验，已撤下旧日线，不混用其他快照。';
  return '日线读取未完成，旧日线不再作为当前依据；资料展示独立。';
}
function Evidence({ response }: { response: StockDailyReady }) {
  const { snapshot, receipt } = response;
  const fact = snapshot.fact;
  return (
    <RememberedMarketDetails
      disclosureKey="stock.daily-evidence"
      className="stock-inline-detail stock-daily-evidence"
    >
      <summary>
        展开日线来源、时点与完整指纹
        <ChevronDown size={14} />
      </summary>
      <p>
        日K按北京时间17:30完成规则读取，收取时点不是来源发布时间。这里核对读取协议与原始引用，不代表浏览器独立审核来源许可；重新读取不触发采集。
      </p>
      <dl className="stock-facts">
        <div>
          <dt>独立日线快照</dt>
          <dd>
            <code>{snapshot.id}</code>
          </dd>
        </div>
        <div>
          <dt>本次读取收据</dt>
          <dd>
            <code>{receipt.id}</code>
            <small>序号 {receipt.ordinal} · 内容相同仍可有独立新收据</small>
          </dd>
        </div>
        <div>
          <dt>首采开始 / 完成</dt>
          <dd>
            <time dateTime={snapshot.started_at}>{snapshot.started_at}</time>
            <br />
            <time dateTime={snapshot.completed_at}>{snapshot.completed_at}</time>
          </dd>
        </div>
        <div>
          <dt>首次事实登记</dt>
          <dd>
            <time dateTime={snapshot.recorded_at}>{snapshot.recorded_at}</time>
          </dd>
        </div>
        <div>
          <dt>本收据采集时点</dt>
          <dd>
            <time dateTime={receipt.started_at}>{receipt.started_at}</time>
            <br />
            <time dateTime={receipt.completed_at}>{receipt.completed_at}</time>
          </dd>
        </div>
        <div>
          <dt>本收据登记</dt>
          <dd>
            <time dateTime={receipt.recorded_at}>{receipt.recorded_at}</time>
          </dd>
        </div>
        <div>
          <dt>收集证据摘要</dt>
          <dd>
            <code>{receipt.evidence_digest}</code>
          </dd>
        </div>
        <div>
          <dt>来源 / 标准化</dt>
          <dd>
            <code>{fact.source_id}</code>
            <small>{fact.normalization_version}</small>
          </dd>
        </div>
        <div>
          <dt>来源审核引用</dt>
          <dd>
            <code>{fact.source_review_hash}</code>
          </dd>
        </div>
        <div>
          <dt>查询日期范围</dt>
          <dd>
            {fact.range.requested_start} 至 {fact.range.requested_end}
            <small>
              所列样本 {fact.range.first_date} 至 {fact.range.last_date} · {fact.range.count} 条
            </small>
          </dd>
        </div>
        <div>
          <dt>交易日日历</dt>
          <dd>
            <code>{fact.calendar.calendar_id}</code>
            <small>
              {fact.calendar.covered_start} 至 {fact.calendar.covered_end}
            </small>
            <code>{fact.calendar.evidence_hash}</code>
            <code>{fact.calendar.raw_hash}</code>
          </dd>
        </div>
        <div>
          <dt>来源参考</dt>
          <dd>
            {fact.source_refs.map((ref) => (
              <code key={ref}>{ref}</code>
            ))}
          </dd>
        </div>
        <div>
          <dt>价格与量额口径</dt>
          <dd>
            人民币元 / 股 · 不复权；成交量为股，成交额为人民币元。较来源昨收不是持仓收益或总收益。
          </dd>
        </div>
      </dl>
    </RememberedMarketDetails>
  );
}
export function StockDailyChart({
  instrumentId = STOCK_DAILY_ID,
  instrument,
  comparisonInstruments = [],
  reading,
  disabled,
  refreshStatus,
  refreshWithdrawn = false,
  onRefresh,
}: {
  instrumentId?: string;
  instrument?: Instrument;
  comparisonInstruments?: readonly Instrument[];
  reading: ReturnType<typeof useStockDaily>;
  disabled: boolean;
  refreshStatus?: ReturnType<typeof useStockDailyRefresh>;
  refreshWithdrawn?: boolean;
  onRefresh?: () => void;
}) {
  const [{ range, showRows }, setPreferences] = useStockDailyPreferences(instrumentId);
  const { query, response } = reading;
  const fact = response?.snapshot.fact;
  const latest = fact?.rows.at(-1);
  const selected = useMemo(() => {
    if (!fact) return [];
    if (range === 'all') return fact.rows;
    const start = firstDate(fact.range.last_date, range === '1y' ? 12 : Number(range.slice(0, -1)));
    return fact.rows.filter((row) => row.date >= start);
  }, [fact, range]);
  const bars = useMemo(
    () => selected.map((row) => ({ date: row.date, close: Number(row.close) })),
    [selected],
  );
  const comparisonSource = useMemo(
    () =>
      instrument && response && !disabled
        ? stockComparisonSource(instrument, response, selected)
        : undefined,
    [instrument, response, disabled, selected],
  );
  const suspendedDates = useMemo(
    () => fact?.rows.filter((row) => row.trade_status === 'suspended').map((row) => row.date),
    [fact],
  );
  const chartFooter = (scale: PriceScale) => (
    <div className="chart-footer">
      <span>
        {scale === 'index' ? '价格指数' : '收盘价'} · {selected.length} 条原始样本
      </span>
      <span>截至 {fact?.range.last_date}；区间切换不采集、不换快照</span>
    </div>
  );
  return (
    <section
      id="stock-daily"
      className="panel detail-section stock-card stock-daily-chart"
      aria-label="股票日线走势"
    >
      <div className="section-heading">
        <div>
          <span className="eyebrow">DAILY / 展示专用</span>
          <h2>日线走势</h2>
          <p className="real-section-caption">原始数据口径：不复权 · 元 / 股 · 非实时</p>
        </div>
        <Button
          variant="ghost"
          size="small"
          aria-label="重新读取股票日线"
          disabled={disabled || query.isFetching}
          onClick={() => (onRefresh ? onRefresh() : void query.refetch())}
        >
          <RefreshCw size={14} className={query.isFetching ? 'spin' : ''} />
          重新读取日线
        </Button>
      </div>
      <p className="stock-scope-note">
        <ShieldCheck size={15} />
        独立日线仅供本地盘后展示，不授予研究、预测、模拟或交易许可。
      </p>
      {fact && latest ? (
        <>
          <div className="stock-daily-tools">
            <span>
              {fact.range.last_date}
              {latest.trade_status === 'suspended'
                ? ' · 来源标记停牌，非成交价格更新'
                : ' · 已完成盘后记录'}
            </span>
            <div className="segmented" role="group" aria-label="股票日线区间">
              {ranges.map(([key, label]) => (
                <button
                  key={key}
                  data-range={key}
                  aria-pressed={range === key}
                  className={range === key ? 'selected' : ''}
                  onClick={() => setPreferences((previous) => ({ ...previous, range: key }))}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
          <PlotBoundary fallbackFooter={chartFooter('price')}>
            <Suspense
              fallback={
                <>
                  <div className="service-notice" role="status" data-market-layout-pending="true">
                    <LoaderCircle className="spin" size={17} />
                    正在准备股票日线图表
                  </div>
                  {chartFooter('price')}
                </>
              }
            >
              <PriceChart
                viewIdentity={JSON.stringify([
                  'stock-daily',
                  'real',
                  instrumentId,
                  response!.snapshot.id,
                  range,
                ])}
                bars={bars}
                allBars={bars}
                showMa={false}
                precision={2}
                dataLabel="独立展示快照"
                currency="元 / 股"
                suspendedDates={suspendedDates}
                calendarCoverage={{
                  coverage: response?.coverage,
                  sessionProjection: response?.session_projection,
                  checking: query.isFetching,
                  failed: query.isError,
                }}
                renderFooter={chartFooter}
              />
            </Suspense>
          </PlotBoundary>
          <MarketCoverageStatus
            stock
            coverage={response?.coverage}
            sessionProjection={response?.session_projection}
            checking={query.isFetching}
            failed={query.isError}
            onRecheck={() => void query.refetch()}
          />
          {range === 'all' && (
            <p className="chart-range-coverage">
              全部已接入仅指当前已核验快照：
              <time dateTime={fact.range.first_date}>{fact.range.first_date}</time> 至{' '}
              <time dateTime={fact.range.last_date}>{fact.range.last_date}</time> ·{' '}
              {fact.rows.length} 条；不代表上市以来全历史。
            </p>
          )}
          <dl className="stock-daily-metrics">
            <div>
              <dt>开盘</dt>
              <dd>
                {decimalText(latest.open, 10, true)}
                <small>元 / 股</small>
              </dd>
            </div>
            <div>
              <dt>最高 / 最低</dt>
              <dd>
                {decimalText(latest.high, 10, true)} / {decimalText(latest.low, 10, true)}
                <small>元 / 股</small>
              </dd>
            </div>
            <div>
              <dt>成交量</dt>
              <dd>
                {decimalText(latest.volume, 0, true)}
                <small>股</small>
              </dd>
            </div>
            <div>
              <dt>成交额</dt>
              <dd>
                {decimalText(latest.amount, 10, true)}
                <small>元人民币</small>
              </dd>
            </div>
          </dl>
          {query.isFetching && (
            <p className="stock-section-note" role="status">
              正在重新读取；当前仍为所列日期的原快照。
            </p>
          )}
          {refreshStatus && (
            <StockDailyRefreshStatus status={refreshStatus} withdrawn={refreshWithdrawn} />
          )}
          <Evidence response={response} />
          <details
            className="stock-inline-detail"
            open={showRows}
            onToggle={(event) => {
              const open = event.currentTarget.open;
              if (open !== showRows)
                setPreferences((previous) => ({ ...previous, showRows: open }));
            }}
          >
            <summary>
              展开原始日线与昨收口径
              <ChevronDown size={14} />
            </summary>
            <p>
              原始十进制值按所列单位保留；来源昨收不等于复权价格或总收益，停牌不代表零价格。下列全部来自同一快照。
            </p>
            {showRows && (
              <ol className="stock-daily-rows">
                {fact.rows.map((row) => (
                  <li key={row.date}>
                    <strong>
                      {row.date} · {row.trade_status === 'suspended' ? '停牌' : '交易'}
                    </strong>
                    <dl className="stock-facts">
                      <div>
                        <dt>开 / 高 / 低 / 收</dt>
                        <dd>
                          {row.open} / {row.high} / {row.low} / {row.close} 元 / 股
                        </dd>
                      </div>
                      <div>
                        <dt>来源昨收</dt>
                        <dd>{row.preclose} 元 / 股</dd>
                      </div>
                      <div>
                        <dt>成交量 / 额</dt>
                        <dd>
                          {row.volume} 股 / {row.amount} 元人民币
                        </dd>
                      </div>
                      <div>
                        <dt>原始行摘要</dt>
                        <dd>
                          <code>{row.raw_hash}</code>
                        </dd>
                      </div>
                    </dl>
                  </li>
                ))}
              </ol>
            )}
          </details>
        </>
      ) : (
        <>
          <div className="service-notice" role={query.isError && !disabled ? 'alert' : 'status'}>
            {query.isPending && !disabled ? (
              <LoaderCircle size={18} className="spin" />
            ) : (
              <Database size={18} />
            )}
            <div>
              <h3>
                {disabled
                  ? '股票日线展示尚未开放'
                  : query.isError
                    ? '股票日线读取失败'
                    : query.isPending
                      ? '正在读取独立日线'
                      : '股票日线尚未收取'}
              </h3>
              <p>
                {disabled
                  ? '当前没有独立日线展示能力；不以资料报价或ETF历史补图。'
                  : query.isError
                    ? message(query.error)
                    : '只读取已保存的独立快照；资料报价不构成历史曲线，也不会使用演示数据补齐。'}
              </p>
              {query.isError && !disabled && (
                <Button
                  variant="link"
                  size="small"
                  onClick={() => (onRefresh ? onRefresh() : void query.refetch())}
                  disabled={query.isFetching}
                >
                  重试股票日线
                </Button>
              )}
            </div>
          </div>
          {refreshStatus && (
            <StockDailyRefreshStatus status={refreshStatus} withdrawn={refreshWithdrawn} />
          )}
        </>
      )}
      {instrument && (
        <MarketPriceComparison
          instrument={instrument}
          mode="real"
          instruments={comparisonInstruments}
          primary={comparisonSource}
          primaryChecking={query.isFetching}
        />
      )}
    </section>
  );
}
