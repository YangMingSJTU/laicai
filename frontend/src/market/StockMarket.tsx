import { ChevronDown, Database, LoaderCircle, RefreshCw, ShieldCheck } from 'lucide-react';
import { Button } from '../components/ui/button';
import { decimalText } from '../execution/account-format';
import { stockRatioPercent } from './stock-financial-format';
import { useQueryClient } from '@tanstack/react-query';
import type { Instrument } from './api';
import { StockProfileApiError, type StockEvidence, type StockNumber } from './stock-profile-api';
import { useStockProfile } from './use-stock-profile';
import { useStockProfileRefresh } from './use-stock-profile-refresh';
import { StockProfileRefreshStatus } from './StockProfileRefresh';
import { StockDistributionHistory } from './StockDistributionHistory';
import { StockCashEvidence } from './StockCashEvidence';
import { StockShareEvidence, StockShareEvidenceNotes } from './StockShareEvidence';
import { useStockShareEvidence, useStockShareEvidenceWithdrawal } from './use-stock-share-evidence';
import { useStockCashEvidenceWithdrawal } from './use-stock-cash-evidence';
import { useStockQueryWithdrawal } from './use-stock-distribution-query';
import { useStockDaily } from './use-stock-daily';
import { STOCK_DAILY_ID, stockDailyKey } from './stock-daily-api';
import { useStockDailyRefresh } from './use-stock-daily-refresh';
import { StockDailyChart } from './StockDailyChart';
import { stockDailyChange } from './stock-daily-format';
import { MarketSectionNav } from './MarketSectionNav';
import { RememberedMarketDetails } from './market-disclosures';
import './stock-profile.css';

const sourceLabels = {
  'sse-stock-company/v1': '上交所 · 公司概况',
  'sse-stock-shares/v1': '上交所 · 股本结构',
  'sse-stock-distributions/v1': '上交所 · 分红记录',
  'baostock-stock-basic/v1': 'BaoStock · 股票身份',
  'baostock-stock-quote/v1': 'BaoStock · 盘后价格与估值',
  'baostock-stock-profit/v1': 'BaoStock · 指定季度财务',
  'baostock-stock-industry/v1': 'BaoStock · 行业分类',
};
const unknown = {
  not_reported: '来源未提供',
  no_rows: '本次查询无记录',
  tax_treatment_varies: '税务处理因持有人而异',
  coverage_unverified: '完整滚动窗口与单位尚未核验',
};
const received = (value: string) =>
  new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    dateStyle: 'short',
    timeStyle: 'medium',
    hour12: false,
  }).format(new Date(value));
function number(value: StockNumber, digits = 2) {
  if (value.value === null) return '—';
  const rounded = decimalText(value.value, digits, true);
  // Never turn an accepted nonzero value into an apparent zero.
  return rounded === '0' && /[1-9]/.test(value.value)
    ? decimalText(value.value, 12, true)
    : rounded;
}
function money(value: StockNumber) {
  if (value.value === null) return { value: '—', unit: '亿元' };
  const negative = value.value.startsWith('-');
  const [whole, fraction = ''] = value.value.replace(/^-/, '').split('.');
  const places = BigInt(whole) >= 100_000_000n ? 8 : BigInt(whole) >= 10_000n ? 4 : 0;
  const padded = whole.padStart(places + 1, '0');
  const scaled = places
    ? `${negative ? '-' : ''}${padded.slice(0, -places)}.${padded.slice(-places)}${fraction}`
    : value.value;
  return {
    value: number({ value: scaled, unknown_reason: null }),
    unit: places === 8 ? '亿元' : places === 4 ? '万元' : '元',
  };
}
function reason(value: StockNumber) {
  return value.unknown_reason ? unknown[value.unknown_reason] : null;
}
function message(error: unknown) {
  if (!(error instanceof StockProfileApiError)) return '资料读取未完成，请重试。';
  if (error.code === 'INVALID_RESPONSE') return '股票资料响应未通过核验，已撤下本页旧资料。';
  if (error.status === 403) return '股票资料展示权限已撤回；本页不再展示已收取的资料。';
  if (error.status === 404) return '当前股票资料入口已不可用，已撤下本页旧资料。';
  return '股票资料服务暂不可用；不会使用ETF行情或演示数据补齐。';
}
function Sources({ evidence }: { evidence: StockEvidence[] }) {
  return (
    <dl className="stock-evidence-list">
      {evidence.map((item) => (
        <div key={item.source_id}>
          <dt>{sourceLabels[item.source_id]}</dt>
          <dd>
            <p>{received(item.received_at)} · 北京时间收取</p>
            <code>{item.evidence_url}</code>
            <code>SHA-256 {item.body_sha256}</code>
            <code>
              {item.source_id} · {item.parser_version}
            </code>
          </dd>
        </div>
      ))}
    </dl>
  );
}
function StockMarketContent({
  instrument,
  disabled,
  comparisonInstruments,
}: {
  instrument: Instrument;
  disabled: boolean;
  comparisonInstruments: readonly Instrument[];
}) {
  const client = useQueryClient();
  const { query, response } = useStockProfile(instrument.id, disabled);
  const dailyCapability = instrument.capabilities.daily_bars;
  const dailyDisabled =
    instrument.id !== STOCK_DAILY_ID ||
    !(
      (dailyCapability?.status === 'available' &&
        dailyCapability.reason_code === 'STOCK_DAILY_DISPLAY_VERIFIED') ||
      (dailyCapability?.status === 'disabled' &&
        dailyCapability.reason_code === 'STOCK_DAILY_BARS_NOT_APPROVED')
    );
  const dailyContext = JSON.stringify(dailyCapability);
  const [deniedContext, setDeniedContext] = useState<string | null>(null);
  const dailyDenied = deniedContext === dailyContext;
  const withdrawDaily = useCallback(() => setDeniedContext(dailyContext), [dailyContext]);
  const dailyRefresh = useStockDailyRefresh(
    instrument.id,
    dailyDisabled || dailyDenied,
    withdrawDaily,
  );
  const daily = useStockDaily(instrument.id, dailyDisabled || dailyDenied, withdrawDaily);
  const dailyEntry = client.getQueryCache().find({
    queryKey: stockDailyKey(instrument.id),
    exact: true,
  });
  const syncOwner = useMemo(
    () => ({
      query: dailyEntry,
      instrumentId: instrument.id,
      context: dailyContext,
      attempted: new Set<string>(),
    }),
    [dailyEntry, instrument.id, dailyContext],
  );
  const currentSyncOwner = useRef(syncOwner);
  useLayoutEffect(() => {
    currentSyncOwner.current = syncOwner;
  }, [syncOwner]);
  const [syncEpoch, setSyncEpoch] = useState(0);
  const successfulReceipt =
    dailyRefresh.response &&
    ['published', 'unchanged'].includes(dailyRefresh.response.outcome ?? '')
      ? dailyRefresh.response.receipt_id
      : null;
  useEffect(() => {
    if (
      dailyDisabled ||
      dailyDenied ||
      !successfulReceipt ||
      daily.query.isFetching ||
      daily.query.isPending ||
      !dailyEntry ||
      syncOwner.attempted.has(successfulReceipt)
    )
      return;
    syncOwner.attempted.add(successfulReceipt);
    if (daily.response?.receipt.id === successfulReceipt) return;
    const updates = dailyEntry.state.dataUpdateCount;
    void daily.query.refetch().then((result) => {
      if (
        currentSyncOwner.current !== syncOwner ||
        client.getQueryCache().find({ queryKey: stockDailyKey(instrument.id), exact: true }) !==
          dailyEntry
      )
        return;
      // Cancelling a refetch can resolve successfully with the reverted R1,
      // not the requested R2. Only that uncommitted attempt may run again;
      // real HTTP success (even unchanged R1) and ordinary errors stay deduped.
      if (
        result.isSuccess &&
        dailyEntry.state.fetchStatus === 'idle' &&
        dailyEntry.state.dataUpdateCount === updates &&
        !(result.data.availability === 'ready' && result.data.receipt.id === successfulReceipt)
      ) {
        syncOwner.attempted.delete(successfulReceipt);
        setSyncEpoch((value) => value + 1);
      }
    });
  }, [
    client,
    dailyDisabled,
    dailyDenied,
    dailyEntry,
    successfulReceipt,
    daily.query,
    daily.response?.receipt.id,
    instrument.id,
    syncOwner,
    syncEpoch,
  ]);
  const dailyQuote = daily.response?.snapshot.fact.rows.at(-1);
  const change = dailyQuote ? stockDailyChange(dailyQuote.close, dailyQuote.preclose) : null;
  const missing: StockNumber = { value: null, unknown_reason: 'not_reported' };
  const refreshWithdrawn =
    disabled ||
    (query.error instanceof StockProfileApiError &&
      (query.error.status === 403 ||
        query.error.status === 404 ||
        query.error.code === 'INVALID_RESPONSE'));
  const cashWithdrawn =
    disabled ||
    instrument.capabilities.profile?.status === 'disabled' ||
    (query.error instanceof StockProfileApiError && query.error.status === 403);
  useStockQueryWithdrawal(instrument.id, refreshWithdrawn);
  useStockCashEvidenceWithdrawal(instrument.id, cashWithdrawn);
  useStockShareEvidenceWithdrawal(instrument.id, cashWithdrawn);
  const shareReading = useStockShareEvidence(instrument.id, cashWithdrawn);
  const refreshStatus = useStockProfileRefresh(instrument.id, refreshWithdrawn);
  const batch = response?.profile;
  const quote = batch?.quote;
  const profileUncollected = !disabled && !query.isError && query.data?.data_mode === 'unavailable';
  const missingProfile = profileUncollected ? '尚未收取独立资料' : '独立资料尚未就绪';
  const missingDistributions = profileUncollected ? '尚未收取独立分红资料' : '独立分红资料尚未就绪';
  const latestDistribution = batch?.distributions.records[0];
  const revenue = batch ? money(batch.financials.revenue) : null;
  const profit = batch ? money(batch.financials.net_profit) : null;
  const originalEvidence = batch
    ? [
        batch.company.evidence,
        batch.company.identity_evidence,
        batch.shares.evidence,
        batch.quote.evidence,
        batch.financials.evidence,
        batch.industry.evidence,
        batch.distributions.evidence,
      ]
    : [];
  const refreshProfile = () => {
    void query.refetch();
    if (!refreshWithdrawn) void refreshStatus.query.refetch();
  };
  const refreshDaily = () => {
    if (dailyDisabled) return;
    setDeniedContext(null);
    void daily.query.refetch();
    if (!dailyDenied) void dailyRefresh.query.refetch();
  };
  const refreshCurrent = () => {
    if (!disabled) refreshProfile();
    refreshDaily();
  };
  const refreshingCurrent =
    (!dailyDisabled && daily.query.isFetching) ||
    (!disabled && (query.isFetching || (!refreshWithdrawn && refreshStatus.query.isFetching)));
  return (
    <div
      className="stock-market"
      data-market-reading-scope={instrument.id.startsWith('TEST:') ? 'fixture' : 'real'}
      data-market-reading-instrument={instrument.id}
    >
      <div className="stock-core-layout">
        <section className="panel quote-panel real-quote stock-quote" aria-label="当前股票">
          <div className="quote-heading">
            <div className="asset-identity">
              <span className="asset-monogram">股</span>
              <div>
                <div className="asset-name-row">
                  <h1>{batch?.company.short_name ?? instrument.name}</h1>
                  <span className="badge badge-neutral">A股 · 独立资料</span>
                </div>
                <p>
                  {instrument.id} ·{' '}
                  {batch ? `${batch.company.market_board} · ${batch.company.region} · ` : ''}人民币
                  / 股
                </p>
              </div>
            </div>
            <Button
              variant="ghost"
              size="small"
              onClick={refreshCurrent}
              disabled={(disabled && dailyDisabled) || refreshingCurrent}
              aria-label={
                dailyDisabled
                  ? '重新读取股票资料'
                  : disabled
                    ? '重新读取股票日线'
                    : '重新读取股票日线与资料'
              }
            >
              <RefreshCw size={14} className={refreshingCurrent ? 'spin' : ''} /> 重新读取
            </Button>
          </div>
          {dailyQuote || (batch && quote) ? (
            <>
              <div className="stock-quote-bottom">
                <div className="stock-primary-price">
                  <span className="metric-label">
                    {dailyQuote
                      ? `${dailyQuote.date} 独立日线收盘`
                      : quote?.trade_date
                        ? `${quote.trade_date} 盘后收盘`
                        : '本次查询未取得收盘记录'}
                  </span>
                  <strong>
                    {number(
                      dailyQuote
                        ? { value: dailyQuote.close, unknown_reason: null }
                        : (quote?.close ?? missing),
                      dailyQuote ? 10 : 2,
                    )}
                  </strong>
                  {change && (
                    <div className={`stock-price-change stock-price-${change.direction}`}>
                      <span>
                        {change.delta.startsWith('+') ? '+' : ''}
                        {decimalText(change.delta.replace(/^\+/, ''), 10, true)}
                      </span>
                      <span>{change.percent}</span>
                      <small>较来源昨收 · 非收益</small>
                    </div>
                  )}
                  <p>
                    元 / 股 · 不复权 · 非实时行情
                    {dailyQuote
                      ? dailyQuote.trade_status === 'suspended'
                        ? ' · 来源标记停牌'
                        : ' · 独立展示快照'
                      : ' · 原资料报价，不作为历史曲线'}
                    {!dailyQuote && reason(quote?.close ?? missing)
                      ? ` · ${reason(quote?.close ?? missing)}`
                      : ''}
                  </p>
                </div>
                <dl className="stock-core-metrics">
                  <div>
                    <dt>市盈率 PE TTM</dt>
                    <dd>
                      {number(quote?.pe_ttm ?? missing)}
                      <small>倍</small>
                    </dd>
                    <p>
                      {batch
                        ? (reason(quote?.pe_ttm ?? missing) ?? `资料日期 ${quote?.trade_date}`)
                        : missingProfile}
                    </p>
                  </div>
                  <div>
                    <dt>市净率 PB MRQ</dt>
                    <dd>
                      {number(quote?.pb_mrq ?? missing)}
                      <small>倍</small>
                    </dd>
                    <p>
                      {batch
                        ? (reason(quote?.pb_mrq ?? missing) ?? `资料日期 ${quote?.trade_date}`)
                        : missingProfile}
                    </p>
                  </div>
                  <div>
                    <dt>所列最近每股分红</dt>
                    <dd>
                      {latestDistribution
                        ? decimalText(latestDistribution.gross_cash_per_share, 12, true)
                        : '—'}
                      <small>元 · 税前</small>
                    </dd>
                    <p>
                      {latestDistribution
                        ? `${latestDistribution.ex_date} 除息`
                        : batch
                          ? '所列记录为空，不代表历史无分红'
                          : missingDistributions}
                    </p>
                  </div>
                  <div>
                    <dt>TTM 股息率</dt>
                    <dd className="stock-unavailable-value">待核验</dd>
                    <p>{batch ? '分红覆盖与单位尚未完整核验' : missingDistributions}</p>
                  </div>
                </dl>
              </div>
              <p className="stock-data-boundary">
                日线与资料各自独立截止；估值不沿用日线日期。实施依据见下方独立分红区，支付仍未核验。
              </p>
            </>
          ) : (
            <div className="service-notice" role="status">
              {query.isPending && !disabled ? (
                <LoaderCircle size={18} className="spin" />
              ) : (
                <Database size={18} />
              )}
              <div>
                <h3>
                  {disabled
                    ? '股票资料展示已停用'
                    : query.isPending
                      ? '正在读取股票资料'
                      : '股票资料尚未就绪'}
                </h3>
                <p>
                  {disabled
                    ? '资料展示能力已撤回；历史未删除，本页不再展示。'
                    : query.isPending
                      ? '读取已保存的独立来源资料，不触发来源采集。'
                      : (query.data?.quality.reason ?? '尚无可展示的已核验资料。')}
                </p>
              </div>
            </div>
          )}
          {!disabled && query.isError && (
            <div className="service-notice service-notice-error" role="alert">
              <Database size={18} />
              <div>
                <h3>{batch ? '股票资料重新读取未完成' : '股票资料读取失败'}</h3>
                <p>
                  {message(query.error)}
                  {batch && ' 保留各自所列日期的已核验快照，尚未确认更新。'}
                </p>
                <Button
                  variant="link"
                  size="small"
                  onClick={refreshProfile}
                  disabled={query.isFetching}
                >
                  重试股票资料
                </Button>
              </div>
            </div>
          )}
        </section>
        <MarketSectionNav
          label="股票本页内容"
          sections={[
            { id: 'stock-daily', label: '日线走势' },
            ...(!cashWithdrawn ? [{ id: 'stock-company', label: '公司与股本' }] : []),
            ...(batch ? [{ id: 'stock-financials', label: '报告期财务' }] : []),
            ...(!cashWithdrawn ? [{ id: 'stock-distributions', label: '分红记录' }] : []),
            ...(!refreshWithdrawn ? [{ id: 'stock-sources', label: '资料来源' }] : []),
          ]}
        />
        <StockDailyChart
          instrumentId={instrument.id}
          instrument={instrument}
          comparisonInstruments={comparisonInstruments}
          reading={daily}
          disabled={dailyDisabled}
          refreshStatus={dailyRefresh}
          refreshWithdrawn={dailyDisabled || dailyDenied}
          onRefresh={refreshDaily}
        />
      </div>
      {!cashWithdrawn && (
        <>
          <p className="stock-scope-note">
            <ShieldCheck size={15} />
            {!dailyDisabled
              ? '独立日线仅供展示；策略观察、预测与模拟尚未开放。'
              : '股票历史图表、策略观察与模拟尚未开放；'}
            本页资料不授予研究或交易许可。
          </p>
          <div className="stock-detail-grid">
            <section
              className="panel detail-section real-detail stock-card"
              id="stock-company"
              aria-label="公司与股本"
            >
              <div className="section-heading">
                <div>
                  <span className="eyebrow">COMPANY / 公司</span>
                  <h2>公司与股本</h2>
                </div>
                <span className="badge badge-neutral">独立截止</span>
              </div>
              <p className="stock-company-name">{batch?.company.full_name ?? instrument.name}</p>
              <dl className="stock-facts">
                <div>
                  <dt>行业</dt>
                  <dd>
                    {batch?.company.industry ?? '资料尚未就绪'}
                    <small>
                      {batch?.company.industry_classification ?? '目录身份；无独立行业资料'} ·
                      更新日未提供
                    </small>
                  </dd>
                </div>
                <div>
                  <dt>上市日期</dt>
                  <dd>{batch?.company.listing_date ?? '资料尚未就绪'}</dd>
                </div>
                <StockShareEvidence reading={shareReading} />
                <div>
                  <dt>总市值</dt>
                  <dd>
                    待核验<small>报告期股数不能拼接另一日期价格推算当前总市值</small>
                  </dd>
                </div>
              </dl>
              <RememberedMarketDetails
                disclosureKey="stock.company-notes"
                className="stock-inline-detail"
              >
                <summary>
                  展开分类口径与股本说明
                  <ChevronDown size={14} />
                </summary>
                <dl className="stock-facts">
                  <div>
                    <dt>另一个行业口径</dt>
                    <dd>
                      {batch?.industry.name ?? '—'}
                      {batch?.industry.code ? `（${batch.industry.code}）` : ''}
                      <small>
                        {batch?.industry.classification ?? '资料尚未就绪'} ·{' '}
                        {batch?.industry.updated_on
                          ? `更新 ${batch?.industry.updated_on}`
                          : '本次查询未取得行业记录'}
                      </small>
                    </dd>
                  </div>
                  <div>
                    <dt>来源报告舍入股本</dt>
                    <dd>
                      {batch ? number(batch.shares.reported_total, 2) + ' 万股' : '资料尚未就绪'}
                      <small>
                        {batch
                          ? `截至 ${batch.shares.as_of} · 来源已舍入至小数点后两位；不能作为精确股数。`
                          : '未取得原来源股本，不填零或演示值。'}
                      </small>
                    </dd>
                  </div>
                </dl>
                <StockShareEvidenceNotes reading={shareReading} />
              </RememberedMarketDetails>
            </section>
            {batch && response && (
              <section
                className="panel detail-section real-detail stock-card"
                id="stock-financials"
                aria-label="报告期财务"
              >
                <div className="section-heading">
                  <div>
                    <span className="eyebrow">FINANCIALS / 财务</span>
                    <h2>报告期财务</h2>
                  </div>
                  <span className="badge badge-neutral">2026 Q2</span>
                </div>
                <p className="stock-section-note">明确查询2026年第2季度；不声称是最新财报。</p>
                <dl className="stock-financial-metrics">
                  <div>
                    <dt>主营业务收入</dt>
                    <dd>
                      {revenue?.value}
                      <small>{revenue?.unit}</small>
                    </dd>
                    <p>
                      {reason(batch.financials.revenue) ?? `截至 ${batch.financials.period_end}`}
                    </p>
                  </div>
                  <div>
                    <dt>来源报告净利润</dt>
                    <dd>
                      {profit?.value}
                      <small>{profit?.unit}</small>
                    </dd>
                    <p>
                      {reason(batch.financials.net_profit) ?? `截至 ${batch.financials.period_end}`}
                    </p>
                  </div>
                  <div>
                    <dt>每股收益 EPS TTM</dt>
                    <dd>
                      {number(batch.financials.eps_ttm, 4)}
                      <small>元/股</small>
                    </dd>
                    <p>{reason(batch.financials.eps_ttm) ?? '该报告期来源TTM值'}</p>
                  </div>
                  <div>
                    <dt>平均净资产收益率 ROE</dt>
                    <dd>
                      {number({
                        ...batch.financials.roe_average,
                        value:
                          batch.financials.roe_average.value === null
                            ? null
                            : stockRatioPercent(batch.financials.roe_average.value),
                      })}
                      <small>%</small>
                    </dd>
                    <p>{reason(batch.financials.roe_average) ?? '平均口径 · 非加权、非年化'}</p>
                  </div>
                </dl>
                <dl className="stock-facts">
                  <div>
                    <dt>报告期末</dt>
                    <dd>{batch.financials.period_end ?? '本次查询无记录'}</dd>
                  </div>
                  <div>
                    <dt>发布日期</dt>
                    <dd>{batch.financials.published_on ?? '本次查询无记录'}</dd>
                  </div>
                </dl>
                <RememberedMarketDetails
                  disclosureKey="stock.financial-raw"
                  className="stock-inline-detail"
                >
                  <summary>
                    展开原值与财务口径
                    <ChevronDown size={14} />
                  </summary>
                  <dl className="stock-facts">
                    <div>
                      <dt>主营业务收入原值</dt>
                      <dd>{number(batch.financials.revenue, 12)} 元人民币</dd>
                    </div>
                    <div>
                      <dt>净利润原值</dt>
                      <dd>{number(batch.financials.net_profit, 12)} 元人民币</dd>
                    </div>
                    <div>
                      <dt>EPS TTM原值</dt>
                      <dd>{number(batch.financials.eps_ttm, 12)} 元/股</dd>
                    </div>
                    <div>
                      <dt>平均ROE原比值</dt>
                      <dd>{number(batch.financials.roe_average, 12)}</dd>
                    </div>
                    <div>
                      <dt>每股收益与ROE口径</dt>
                      <dd>
                        EPS为来源TTM每股收益，不是单季度增量，不用于重算当日PE；ROE保留原比值，仅显示百分数时乘100，为平均口径，非加权、非年化。
                      </dd>
                    </div>
                    <div>
                      <dt>计量口径</dt>
                      <dd>
                        收入与净利润仅为来源报告值；不另行推导TTM、季度增量、归母口径或增长率。
                      </dd>
                    </div>
                    <div>
                      <dt>当日成交量 / 换手率</dt>
                      <dd>
                        {number(batch.quote.volume, 0)} 股 / {number(batch.quote.turnover, 6)}%
                        <small>
                          交易日 {batch.quote.trade_date ?? '本次查询无记录'}；不是财报期数据
                        </small>
                      </dd>
                    </div>
                  </dl>
                </RememberedMarketDetails>
              </section>
            )}
          </div>
        </>
      )}
      {!cashWithdrawn && (
        <section
          className="panel detail-section real-detail stock-card"
          id="stock-distributions"
          aria-label="分红记录"
        >
          <div className="section-heading">
            <div>
              <span className="eyebrow">DISTRIBUTIONS / 分红</span>
              <h2>分红记录</h2>
            </div>
          </div>
          <StockCashEvidence instrumentId={instrument.id} disabled={cashWithdrawn} />
          {batch ? (
            <>
              <div className="section-heading">
                <div>
                  <h3>资料摘要所列记录</h3>
                  <p className="real-section-caption">
                    下列资料摘要记录自身的实施与支付状态未核验；仅列本次取得的第1页，不否定上方独立依据，也不代表完整历史或TTM覆盖
                  </p>
                </div>
                <span className="badge badge-neutral">
                  {batch.distributions.records.length} / 来源报告{' '}
                  {batch.distributions.total_reported} 条
                </span>
              </div>
              {batch.distributions.records.length ? (
                <div className="stock-distribution-list">
                  {batch.distributions.records.map((record, index) => (
                    <article key={`${record.ex_date}-${index}`}>
                      <div>
                        <span>除息日</span>
                        <strong>{record.ex_date}</strong>
                      </div>
                      <div>
                        <span>每股税前现金</span>
                        <strong>
                          {decimalText(record.gross_cash_per_share, 12, true)}
                          <small> 元 / 股</small>
                        </strong>
                      </div>
                      <div>
                        <span>登记日</span>
                        <strong>{record.record_date}</strong>
                      </div>
                    </article>
                  ))}
                </div>
              ) : (
                <p className="stock-section-note">本次取得的记录为空，不能据此宣称历史无分红。</p>
              )}
              <RememberedMarketDetails
                disclosureKey="stock.distribution-notes"
                className="stock-inline-detail"
              >
                <summary>
                  展开分红日期、税务与覆盖说明
                  <ChevronDown size={14} />
                </summary>
                <p>
                  来源报告不等于实施或支付确认。来源未提供公告日和派息日；登记日、除息日不作为到账日。税后现金因持有人税务处理而异，未作为单一确定金额展示。
                </p>
                <p>
                  当前仅取得第1页（最多5条）。完整滚动窗口、拆合单位与同截止价格尚未核验，TTM股息率保持未知；这些记录不触发模拟账户现金入账。
                </p>
              </RememberedMarketDetails>
            </>
          ) : (
            <>
              <p className="stock-section-note">
                资料摘要尚未就绪；上方独立依据与下方独立查询各自读取，不补造报价、估值或完整TTM。
              </p>
            </>
          )}
          <StockDistributionHistory instrumentId={instrument.id} disabled={refreshWithdrawn} />
        </section>
      )}
      {batch && response && (
        <section
          className="panel detail-section real-detail stock-card"
          id="stock-sources"
          aria-label="股票资料来源"
        >
          <div className="section-heading">
            <div>
              <span className="eyebrow">EVIDENCE / 数据依据</span>
              <h2>资料来源</h2>
            </div>
            <span className="badge badge-neutral">7份独立依据</span>
          </div>
          <StockProfileRefreshStatus status={refreshStatus} withdrawn={refreshWithdrawn} />
          <dl className="stock-receipts">
            <div>
              <dt>原始资料快照收取</dt>
              <dd>{received(batch.received_at)} · 北京时间</dd>
            </div>
            <div>
              <dt>最近来源收取</dt>
              <dd>{received(response.latest_receipt.received_at)} · 北京时间</dd>
            </div>
          </dl>
          <p className="stock-section-note">
            来源重新收取不改写原始快照时点，也不是价格更新、自动刷新或后台持续运行的证明。
          </p>
          <RememberedMarketDetails
            disclosureKey="stock.latest-evidence"
            className="stock-inline-detail"
          >
            <summary>
              展开最近收取依据与指纹
              <ChevronDown size={14} />
            </summary>
            <Sources evidence={response.latest_receipt.evidence} />
            <dl className="stock-facts">
              <div>
                <dt>最近收据</dt>
                <dd>
                  <code>{response.latest_receipt.receipt_id}</code>
                </dd>
              </div>
              <div>
                <dt>最近证据摘要</dt>
                <dd>
                  <code>{response.latest_receipt.evidence_digest}</code>
                </dd>
              </div>
            </dl>
          </RememberedMarketDetails>
          <RememberedMarketDetails
            disclosureKey="stock.original-evidence"
            className="stock-inline-detail"
          >
            <summary>
              展开原始快照与原始依据
              <ChevronDown size={14} />
            </summary>
            <p>以下仅为首次保存此批事实时的依据，不与上方最近收据混为同一次收取。</p>
            <Sources evidence={originalEvidence} />
            <dl className="stock-facts">
              <div>
                <dt>原始资料快照</dt>
                <dd>
                  <code>{batch.snapshot_id}</code>
                </dd>
              </div>
            </dl>
          </RememberedMarketDetails>
          <p className="stock-section-note">{response.quality.reason}</p>
          <a
            className="stock-official-link"
            href="https://www.sse.com.cn"
            target="_blank"
            rel="noopener noreferrer"
            referrerPolicy="no-referrer"
          >
            上海证券交易所
          </a>
        </section>
      )}
      {!batch && !refreshWithdrawn && (
        <section
          className="panel detail-section real-detail stock-card"
          id="stock-sources"
          aria-label="股票资料来源"
        >
          <div className="section-heading">
            <h2>资料来源</h2>
            <span className="badge badge-neutral">核查记录独立读取</span>
          </div>
          <StockProfileRefreshStatus status={refreshStatus} />
        </section>
      )}
    </div>
  );
}
export function StockMarket({
  instrument,
  disabled = false,
  comparisonInstruments = [],
}: {
  instrument: Instrument;
  disabled?: boolean;
  comparisonInstruments?: readonly Instrument[];
}) {
  return (
    <StockMarketContent
      key={instrument.id}
      instrument={instrument}
      disabled={disabled}
      comparisonInstruments={comparisonInstruments}
    />
  );
}
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
