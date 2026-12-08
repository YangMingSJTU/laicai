import { apiFetch } from '../platform/api-fetch';
export const STOCK_PROFILE_ID = 'XSHG:600519';
export const STOCK_PROFILE_REASON =
  '公司资料、估值、财报和来源报告的分红记录按各自时点展示；实施与支付状态未核验，不代表完整TTM覆盖、研究或交易许可。';
export const STOCK_PROFILE_EMPTY_REASON = '尚未收取已核验的股票资料；不以ETF行情或演示数据补齐。';
export const STOCK_EVIDENCE_URLS = {
  'sse-stock-company/v1':
    'https://query.sse.com.cn/commonQuery.do?sqlId=COMMON_SSE_CP_GPJCTPZ_GPLB_GPGK_GSGK_C&isPagination=false&COMPANY_CODE=600519',
  'sse-stock-shares/v1':
    'https://query.sse.com.cn/commonQuery.do?sqlId=COMMON_SSE_CP_GPJCTPZ_GPLB_GPGK_GBJG_C&isPagination=false&COMPANY_CODE=600519',
  'sse-stock-distributions/v1':
    'https://query.sse.com.cn/commonQuery.do?sqlId=COMMON_SSE_CP_GPJCTPZ_GPLB_LRFP_FH_L&isPagination=true&COMPANY_CODE=600519&IS_STAR=0&CONDITION_ZBA=1&CONDITION_ZBB=&pageHelp.pageSize=5&pageHelp.pageNo=1&pageHelp.beginPage=1&pageHelp.endPage=1&pageHelp.cacheSize=1',
  'baostock-stock-basic/v1': 'https://www.baostock.com/mainContent?file=stockBasic.md',
  'baostock-stock-quote/v1': 'https://www.baostock.com/mainContent?file=stockKData.md',
  'baostock-stock-profit/v1': 'https://www.baostock.com/mainContent?file=pythonAPI.md',
  'baostock-stock-industry/v1': 'https://www.baostock.com/mainContent?file=stockIndustry.md',
} as const;
export type StockSourceId = keyof typeof STOCK_EVIDENCE_URLS;
export const STOCK_SOURCE_PARSERS = {
  'stock-profile/v3': '600519-display-profile/v3',
} as const;
export type StockSourceContract = keyof typeof STOCK_SOURCE_PARSERS;
export type StockParserVersion = (typeof STOCK_SOURCE_PARSERS)[StockSourceContract];
export type StockNumber = {
  value: string | null;
  unknown_reason:
    | 'not_reported'
    | 'no_rows'
    | 'tax_treatment_varies'
    | 'coverage_unverified'
    | null;
};
export type StockEvidence = {
  source_id: StockSourceId;
  parser_version: StockParserVersion;
  evidence_url: string;
  body_sha256: string;
  received_at: string;
};
export type StockProfileBatch = {
  contract: 'stock-profile-projection/v2';
  source_contract: StockSourceContract;
  instrument_id: typeof STOCK_PROFILE_ID;
  asset_type: 'stock';
  currency: 'CNY';
  timezone: 'Asia/Shanghai';
  data_mode: 'real';
  parser_version: StockParserVersion;
  received_at: string;
  company: {
    full_name: '贵州茅台酒股份有限公司';
    short_name: '贵州茅台';
    listing_date: '2001-08-27';
    market_board: '主板A';
    region: string;
    industry: string;
    industry_classification: '中国上市公司协会行业分类';
    industry_updated_on: null;
    industry_date_unknown_reason: 'not_reported';
    evidence: StockEvidence;
    identity_evidence: StockEvidence;
  };
  shares: {
    as_of: string;
    reported_total: StockNumber;
    unit: 'ten_thousand_shares';
    precision: 'rounded_two_decimal_places';
    exact_total_shares: null;
    market_cap_cny: null;
    evidence: StockEvidence;
  };
  quote: {
    trade_date: string | null;
    price_basis: 'unadjusted';
    adjustment_flag: '3';
    currency: 'CNY';
    close: StockNumber;
    price_unit: 'yuan_per_share';
    pe_ttm: StockNumber;
    pb_mrq: StockNumber;
    valuation_unit: 'times';
    volume: StockNumber;
    volume_unit: 'shares';
    turnover: StockNumber;
    turnover_unit: 'percent';
    evidence: StockEvidence;
  };
  financials: {
    queried_year: 2026;
    queried_quarter: 2;
    period_end: '2026-06-30' | null;
    published_on: string | null;
    reporting_basis: 'source_reported';
    currency: 'CNY';
    monetary_unit: 'yuan';
    revenue: StockNumber;
    revenue_basis: 'main_business_revenue';
    net_profit: StockNumber;
    eps_ttm: StockNumber;
    eps_ttm_unit: 'yuan_per_share';
    roe_average: StockNumber;
    roe_average_unit: 'ratio';
    evidence: StockEvidence;
  };
  industry: {
    name: string | null;
    code: string | null;
    classification: '证监会行业分类';
    updated_on: string | null;
    unknown_reason: 'not_reported' | 'no_rows' | null;
    evidence: StockEvidence;
  };
  distributions: {
    records: {
      record_date: string;
      ex_date: string;
      announced_on: null;
      announced_unknown_reason: 'not_reported';
      payment_date: null;
      payment_unknown_reason: 'not_reported';
      gross_cash_per_share: string;
      net_cash_per_share: StockNumber;
      currency: 'CNY';
      cash_unit: 'yuan_per_share';
      status: 'reported';
      implementation_status: 'unverified';
      payment_status: 'unverified';
    }[];
    total_reported: number;
    page: 1;
    page_size: 5;
    coverage: 'partial';
    ttm_yield: StockNumber;
    evidence: StockEvidence;
  };
};
export type StockProfile = StockProfileBatch & { snapshot_id: string };
export type StockReceipt = {
  receipt_id: string;
  received_at: string;
  evidence_digest: string;
  evidence: StockEvidence[];
};
type StockEnvelope = {
  contract: 'stock-profile-read/v3';
  current_source_contract: 'stock-profile/v3';
  instrument_id: typeof STOCK_PROFILE_ID;
};
export type StockProfileResponse = StockEnvelope &
  (
    | {
        data_mode: 'real';
        quality: {
          status: 'partial';
          reason_code: 'STOCK_DISPLAY_PROFILE';
          reason: typeof STOCK_PROFILE_REASON;
        };
        profile: StockProfile;
        latest_receipt: StockReceipt;
      }
    | {
        data_mode: 'unavailable';
        quality: {
          status: 'not_connected';
          reason_code: 'STOCK_PROFILE_NOT_COLLECTED';
          reason: typeof STOCK_PROFILE_EMPTY_REASON;
        };
        profile: null;
        latest_receipt: null;
      }
  );
export class StockProfileApiError extends Error {
  constructor(
    public readonly code: 'INVALID_OPTIONS' | 'INVALID_RESPONSE' | 'UNAVAILABLE',
    public readonly status: number,
  ) {
    super(code);
  }
}
export const stockProfileKey = (id: string) => ['service', 'stock-profile', id] as const;
function object(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}
function exact(value: unknown, keys: readonly string[]): value is Record<string, unknown> {
  return (
    object(value) && Object.keys(value).length === keys.length && keys.every((key) => key in value)
  );
}
function label(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    value.trim() === value &&
    value.length >= 1 &&
    value.length <= 160 &&
    [...value].every(
      (character) => character.charCodeAt(0) >= 32 && character.charCodeAt(0) !== 127,
    )
  );
}
function hash(value: unknown): value is string {
  return typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
}
function day(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    /^(?!0000)\d{4}-\d{2}-\d{2}$/.test(value) &&
    Number.isFinite(Date.parse(`${value}T00:00:00Z`)) &&
    new Date(`${value}T00:00:00Z`).toISOString().slice(0, 10) === value
  );
}
function timestamp(value: unknown): value is string {
  if (
    typeof value !== 'string' ||
    !day(value.slice(0, 10)) ||
    !/^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$/.test(
      value,
    )
  )
    return false;
  return Number.isFinite(Date.parse(value));
}
function microseconds(value: string): bigint {
  const fraction = /\.(\d{1,6})(?:Z|[+-]\d{2}:\d{2})$/.exec(value)?.[1] ?? '';
  return BigInt(Date.parse(value)) * 1000n + BigInt(fraction.padEnd(6, '0').slice(3));
}
function decimal(value: unknown): value is string {
  if (typeof value !== 'string' || !/^-?(?:0|[1-9]\d*)(?:\.\d{1,12})?$/.test(value)) return false;
  const [whole, fraction = ''] = value.replace(/^-/, '').split('.');
  return whole.length + fraction.length <= 30 && Math.abs(Number(value)) <= 1e20;
}
function stockNumber(
  value: unknown,
  reasons: readonly string[] = ['not_reported'],
): value is StockNumber {
  return (
    exact(value, ['value', 'unknown_reason']) &&
    (value.value === null
      ? typeof value.unknown_reason === 'string' && reasons.includes(value.unknown_reason)
      : decimal(value.value) && value.unknown_reason === null)
  );
}
function unknownNumber(value: unknown, reason: string): boolean {
  return stockNumber(value, [reason]) && value.value === null && value.unknown_reason === reason;
}
function evidence(
  value: unknown,
  parserVersion: StockParserVersion,
  source?: StockSourceId,
): value is StockEvidence {
  return (
    exact(value, ['source_id', 'parser_version', 'evidence_url', 'body_sha256', 'received_at']) &&
    typeof value.source_id === 'string' &&
    Object.hasOwn(STOCK_EVIDENCE_URLS, value.source_id) &&
    (source === undefined || value.source_id === source) &&
    value.parser_version === parserVersion &&
    value.evidence_url === STOCK_EVIDENCE_URLS[value.source_id as StockSourceId] &&
    hash(value.body_sha256) &&
    timestamp(value.received_at)
  );
}
function notAfter(dayValue: unknown, receipt: unknown): boolean {
  return (
    day(dayValue) &&
    timestamp(receipt) &&
    dayValue >= '2001-08-27' &&
    Date.parse(`${dayValue}T00:00:00+08:00`) <= Date.parse(receipt)
  );
}
const shanghaiDay = (receipt: string) =>
  new Date(Date.parse(receipt) + 8 * 60 * 60 * 1000).toISOString().slice(0, 10);
function quoteWindow(tradeDate: string, receipt: string): boolean {
  const end = new Date(Date.parse(`${shanghaiDay(receipt)}T00:00:00Z`) - 86_400_000);
  const start = new Date(end.getTime() - 30 * 86_400_000).toISOString().slice(0, 10);
  return (
    tradeDate <= end.toISOString().slice(0, 10) &&
    tradeDate >= (start < '2026-01-01' ? '2026-01-01' : start)
  );
}
function validProfile(value: unknown): value is StockProfile {
  if (
    !exact(value, [
      'snapshot_id',
      'contract',
      'source_contract',
      'instrument_id',
      'asset_type',
      'currency',
      'timezone',
      'data_mode',
      'parser_version',
      'received_at',
      'company',
      'shares',
      'quote',
      'financials',
      'industry',
      'distributions',
    ]) ||
    !hash(value.snapshot_id) ||
    value.contract !== 'stock-profile-projection/v2' ||
    typeof value.source_contract !== 'string' ||
    !Object.hasOwn(STOCK_SOURCE_PARSERS, value.source_contract) ||
    value.instrument_id !== STOCK_PROFILE_ID ||
    value.asset_type !== 'stock' ||
    value.currency !== 'CNY' ||
    value.timezone !== 'Asia/Shanghai' ||
    value.data_mode !== 'real' ||
    value.parser_version !== STOCK_SOURCE_PARSERS[value.source_contract as StockSourceContract] ||
    !timestamp(value.received_at) ||
    !shanghaiDay(value.received_at).startsWith('2026-') ||
    !exact(value.company, [
      'full_name',
      'short_name',
      'listing_date',
      'market_board',
      'region',
      'industry',
      'industry_classification',
      'industry_updated_on',
      'industry_date_unknown_reason',
      'evidence',
      'identity_evidence',
    ])
  )
    return false;
  const parserVersion = value.parser_version as StockParserVersion;
  const company = value.company;
  if (
    company.full_name !== '贵州茅台酒股份有限公司' ||
    company.short_name !== '贵州茅台' ||
    company.listing_date !== '2001-08-27' ||
    company.market_board !== '主板A' ||
    !label(company.region) ||
    !label(company.industry) ||
    company.industry_classification !== '中国上市公司协会行业分类' ||
    company.industry_updated_on !== null ||
    company.industry_date_unknown_reason !== 'not_reported' ||
    !evidence(company.evidence, parserVersion, 'sse-stock-company/v1') ||
    !evidence(company.identity_evidence, parserVersion, 'baostock-stock-basic/v1') ||
    !exact(value.shares, [
      'as_of',
      'reported_total',
      'unit',
      'precision',
      'exact_total_shares',
      'market_cap_cny',
      'evidence',
    ])
  )
    return false;
  const shares = value.shares;
  if (
    !stockNumber(shares.reported_total) ||
    (shares.reported_total.value !== null &&
      (Number(shares.reported_total.value) <= 0 ||
        (shares.reported_total.value.split('.')[1]?.length ?? 0) > 2)) ||
    shares.unit !== 'ten_thousand_shares' ||
    shares.precision !== 'rounded_two_decimal_places' ||
    shares.exact_total_shares !== null ||
    shares.market_cap_cny !== null ||
    !evidence(shares.evidence, parserVersion, 'sse-stock-shares/v1') ||
    !notAfter(shares.as_of, shares.evidence.received_at) ||
    !exact(value.quote, [
      'trade_date',
      'price_basis',
      'adjustment_flag',
      'currency',
      'close',
      'price_unit',
      'pe_ttm',
      'pb_mrq',
      'valuation_unit',
      'volume',
      'volume_unit',
      'turnover',
      'turnover_unit',
      'evidence',
    ])
  )
    return false;
  const quote = value.quote;
  const quoteReasons = quote.trade_date === null ? ['no_rows'] : ['not_reported'];
  if (
    quote.price_basis !== 'unadjusted' ||
    quote.adjustment_flag !== '3' ||
    quote.currency !== 'CNY' ||
    quote.price_unit !== 'yuan_per_share' ||
    quote.valuation_unit !== 'times' ||
    quote.volume_unit !== 'shares' ||
    quote.turnover_unit !== 'percent' ||
    !evidence(quote.evidence, parserVersion, 'baostock-stock-quote/v1') ||
    !['close', 'pe_ttm', 'pb_mrq', 'volume', 'turnover'].every(
      (key) =>
        stockNumber(quote[key], quoteReasons) &&
        (quote.trade_date !== null || (quote[key] as StockNumber).value === null),
    )
  )
    return false;
  const close = quote.close as StockNumber,
    volume = quote.volume as StockNumber,
    turnover = quote.turnover as StockNumber;
  if (
    (close.value !== null && Number(close.value) <= 0) ||
    (volume.value !== null &&
      (Number(volume.value) < 0 || !/^-?\d+(?:\.0+)?$/.test(volume.value))) ||
    (turnover.value !== null && (Number(turnover.value) < 0 || Number(turnover.value) > 100)) ||
    (quote.trade_date !== null &&
      (!notAfter(quote.trade_date, quote.evidence.received_at) ||
        !quoteWindow(String(quote.trade_date), quote.evidence.received_at) ||
        Date.parse(`${quote.trade_date}T17:30:00+08:00`) >
          Date.parse(quote.evidence.received_at))) ||
    !exact(value.financials, [
      'queried_year',
      'queried_quarter',
      'period_end',
      'published_on',
      'reporting_basis',
      'currency',
      'monetary_unit',
      'revenue',
      'revenue_basis',
      'net_profit',
      'eps_ttm',
      'eps_ttm_unit',
      'roe_average',
      'roe_average_unit',
      'evidence',
    ])
  )
    return false;
  const financials = value.financials;
  const financialReasons = financials.period_end === null ? ['no_rows'] : ['not_reported'];
  if (
    financials.queried_year !== 2026 ||
    financials.queried_quarter !== 2 ||
    financials.reporting_basis !== 'source_reported' ||
    financials.currency !== 'CNY' ||
    financials.monetary_unit !== 'yuan' ||
    financials.revenue_basis !== 'main_business_revenue' ||
    !evidence(financials.evidence, parserVersion, 'baostock-stock-profit/v1') ||
    !stockNumber(financials.revenue, financialReasons) ||
    !stockNumber(financials.net_profit, financialReasons) ||
    !stockNumber(financials.eps_ttm, financialReasons) ||
    financials.eps_ttm_unit !== 'yuan_per_share' ||
    !stockNumber(financials.roe_average, financialReasons) ||
    financials.roe_average_unit !== 'ratio' ||
    (financials.revenue.value !== null && Number(financials.revenue.value) < 0) ||
    (financials.period_end === null
      ? financials.published_on !== null ||
        financials.revenue.value !== null ||
        financials.net_profit.value !== null ||
        financials.eps_ttm.value !== null ||
        financials.roe_average.value !== null
      : financials.period_end !== '2026-06-30' ||
        !notAfter(financials.published_on, financials.evidence.received_at) ||
        financials.period_end > String(financials.published_on)) ||
    !exact(value.industry, [
      'name',
      'code',
      'classification',
      'updated_on',
      'unknown_reason',
      'evidence',
    ])
  )
    return false;
  const industry = value.industry;
  if (
    industry.classification !== '证监会行业分类' ||
    !evidence(industry.evidence, parserVersion, 'baostock-stock-industry/v1') ||
    (industry.unknown_reason === null
      ? !label(industry.name) ||
        !label(industry.code) ||
        !notAfter(industry.updated_on, industry.evidence.received_at)
      : !['not_reported', 'no_rows'].includes(String(industry.unknown_reason)) ||
        industry.name !== null ||
        industry.code !== null ||
        industry.updated_on !== null) ||
    !exact(value.distributions, [
      'records',
      'total_reported',
      'page',
      'page_size',
      'coverage',
      'ttm_yield',
      'evidence',
    ])
  )
    return false;
  const distributions = value.distributions;
  if (
    !evidence(distributions.evidence, parserVersion, 'sse-stock-distributions/v1') ||
    !Number.isInteger(distributions.total_reported) ||
    Number(distributions.total_reported) < 0 ||
    Number(distributions.total_reported) > 1000 ||
    distributions.page !== 1 ||
    distributions.page_size !== 5 ||
    distributions.coverage !== 'partial' ||
    !unknownNumber(distributions.ttm_yield, 'coverage_unverified') ||
    !Array.isArray(distributions.records) ||
    distributions.records.length !== Math.min(Number(distributions.total_reported), 5)
  )
    return false;
  let previous = '9999-12-31';
  for (const record of distributions.records) {
    if (
      !exact(record, [
        'record_date',
        'ex_date',
        'announced_on',
        'announced_unknown_reason',
        'payment_date',
        'payment_unknown_reason',
        'gross_cash_per_share',
        'net_cash_per_share',
        'currency',
        'cash_unit',
        'status',
        'implementation_status',
        'payment_status',
      ]) ||
      !day(record.record_date) ||
      !day(record.ex_date) ||
      !notAfter(record.ex_date, distributions.evidence.received_at) ||
      record.record_date < '2001-08-27' ||
      record.record_date > record.ex_date ||
      record.ex_date > previous ||
      record.announced_on !== null ||
      record.announced_unknown_reason !== 'not_reported' ||
      record.payment_date !== null ||
      record.payment_unknown_reason !== 'not_reported' ||
      !decimal(record.gross_cash_per_share) ||
      Number(record.gross_cash_per_share) <= 0 ||
      Number(record.gross_cash_per_share) > 10000 ||
      !unknownNumber(record.net_cash_per_share, 'tax_treatment_varies') ||
      record.currency !== 'CNY' ||
      record.cash_unit !== 'yuan_per_share' ||
      record.status !== 'reported' ||
      record.implementation_status !== 'unverified' ||
      record.payment_status !== 'unverified'
    )
      return false;
    previous = record.ex_date;
  }
  const originalEvidence = [
    company.evidence,
    company.identity_evidence,
    shares.evidence,
    quote.evidence,
    financials.evidence,
    industry.evidence,
    distributions.evidence,
  ] as StockEvidence[];
  return originalEvidence.every(
    (item) => microseconds(item.received_at) <= microseconds(value.received_at as string),
  );
}
function valid(value: unknown): value is StockProfileResponse {
  if (
    !exact(value, [
      'contract',
      'current_source_contract',
      'instrument_id',
      'data_mode',
      'quality',
      'profile',
      'latest_receipt',
    ]) ||
    value.contract !== 'stock-profile-read/v3' ||
    value.current_source_contract !== 'stock-profile/v3' ||
    value.instrument_id !== STOCK_PROFILE_ID ||
    !exact(value.quality, ['status', 'reason_code', 'reason'])
  )
    return false;
  if (value.data_mode === 'unavailable')
    return (
      value.profile === null &&
      value.latest_receipt === null &&
      value.quality.status === 'not_connected' &&
      value.quality.reason_code === 'STOCK_PROFILE_NOT_COLLECTED' &&
      value.quality.reason === STOCK_PROFILE_EMPTY_REASON
    );
  if (
    value.data_mode !== 'real' ||
    value.quality.status !== 'partial' ||
    value.quality.reason_code !== 'STOCK_DISPLAY_PROFILE' ||
    value.quality.reason !== STOCK_PROFILE_REASON ||
    !validProfile(value.profile) ||
    !exact(value.latest_receipt, ['receipt_id', 'received_at', 'evidence_digest', 'evidence'])
  )
    return false;
  const parserVersion = value.profile.parser_version;
  const receipt = value.latest_receipt;
  const complete =
    hash(receipt.receipt_id) &&
    timestamp(receipt.received_at) &&
    hash(receipt.evidence_digest) &&
    microseconds(receipt.received_at) >= microseconds(value.profile.received_at) &&
    Array.isArray(receipt.evidence) &&
    receipt.evidence.length === 7 &&
    receipt.evidence.every(
      (item) =>
        evidence(item, parserVersion) &&
        microseconds(item.received_at) <= microseconds(receipt.received_at as string),
    ) &&
    receipt.evidence.map((item: StockEvidence) => item.source_id).join('|') ===
      Object.keys(STOCK_EVIDENCE_URLS).sort().join('|');
  if (!complete || !timestamp(receipt.received_at) || !Array.isArray(receipt.evidence))
    return false;
  const current = Object.fromEntries(
    receipt.evidence.map((item: StockEvidence) => [item.source_id, item]),
  ) as Record<StockSourceId, StockEvidence>;
  const original = [
    value.profile.company.evidence,
    value.profile.company.identity_evidence,
    value.profile.shares.evidence,
    value.profile.quote.evidence,
    value.profile.financials.evidence,
    value.profile.industry.evidence,
    value.profile.distributions.evidence,
  ];
  if (
    !original.every(
      (item) => microseconds(current[item.source_id].received_at) >= microseconds(item.received_at),
    )
  )
    return false;
  // Current evidence must support these same dated facts, not merely contain seven plausible hashes.
  return validProfile({
    ...value.profile,
    received_at: receipt.received_at,
    company: {
      ...value.profile.company,
      evidence: current['sse-stock-company/v1'],
      identity_evidence: current['baostock-stock-basic/v1'],
    },
    shares: { ...value.profile.shares, evidence: current['sse-stock-shares/v1'] },
    quote: { ...value.profile.quote, evidence: current['baostock-stock-quote/v1'] },
    financials: { ...value.profile.financials, evidence: current['baostock-stock-profit/v1'] },
    industry: { ...value.profile.industry, evidence: current['baostock-stock-industry/v1'] },
    distributions: {
      ...value.profile.distributions,
      evidence: current['sse-stock-distributions/v1'],
    },
  });
}
export function parseStockProfile(value: unknown, id: string): StockProfileResponse {
  if (id !== STOCK_PROFILE_ID) throw new StockProfileApiError('INVALID_OPTIONS', 422);
  if (!valid(value)) throw new StockProfileApiError('INVALID_RESPONSE', 502);
  return value;
}
export async function getStockProfile(
  id: string,
  signal?: AbortSignal,
): Promise<StockProfileResponse> {
  if (id !== STOCK_PROFILE_ID) throw new StockProfileApiError('INVALID_OPTIONS', 422);
  signal?.throwIfAborted();
  let response: Response;
  try {
    response = await apiFetch(`/api/v1/instruments/${encodeURIComponent(id)}/stock-profile`, {
      method: 'GET',
      cache: 'no-store',
      headers: { Accept: 'application/json' },
      signal,
    });
    signal?.throwIfAborted();
  } catch (error) {
    signal?.throwIfAborted();
    if (error instanceof StockProfileApiError) throw error;
    throw new StockProfileApiError('UNAVAILABLE', 0);
  }
  if (!response.ok) throw new StockProfileApiError('UNAVAILABLE', response.status);
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    signal?.throwIfAborted();
    throw new StockProfileApiError('INVALID_RESPONSE', 502);
  }
  signal?.throwIfAborted();
  return parseStockProfile(body, id);
}
