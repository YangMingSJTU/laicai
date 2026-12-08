/** Explicit synthetic query evidence, never captured or current market data. */
import { createHash } from 'node:crypto';
import {
  STOCK_QUERY_ID,
  STOCK_QUERY_RAW_FIELDS,
  STOCK_QUERY_REASON,
  STOCK_QUERY_EMPTY_REASON,
  STOCK_QUERY_SCOPE,
  STOCK_QUERY_SCOPE_HASH,
  stockQueryPageUrl,
  type StockQueryItem,
  type StockQueryPage,
  type StockQueryEmpty,
} from './stock-distribution-query-api';

export const canonicalQueryJson = (v: unknown): string =>
  JSON.stringify(v, (_key, value) =>
    value && typeof value === 'object' && !Array.isArray(value)
      ? Object.fromEntries(Object.entries(value).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)))
      : value,
  );
export const queryDigest = (v: unknown) =>
  createHash('sha256').update(canonicalQueryJson(v)).digest('hex');
export const queryCursor = (
  snapshotId: string,
  receiptId: string,
  limit: number,
  offset: number,
) => {
  const base = {
    contract: 'stock-distribution-query-cursor/v1',
    instrument_id: STOCK_QUERY_ID,
    snapshot_id: snapshotId,
    receipt_id: receiptId,
    query_scope_hash: STOCK_QUERY_SCOPE_HASH,
    limit,
    offset,
  };
  return Buffer.from(canonicalQueryJson({ ...base, checksum: queryDigest(base) })).toString(
    'base64url',
  );
};
export function queryMetadata(pageNo: number, total: number) {
  return {
    actionErrors: [],
    actionMessages: [],
    fieldErrors: {},
    isPagination: 'true',
    jsonCallBack: null,
    locale: 'en_CN',
    pageHelp: {
      beginPage: pageNo,
      cacheSize: 1,
      endDate: null,
      endPage: pageNo,
      objectResult: null,
      pageCount: Math.ceil(total / 5),
      pageNo,
      pageSize: 5,
      pageSizeWithOutLimit: 5,
      searchDate: null,
      sort: null,
      startDate: null,
      total,
    },
    pageNo: null,
    pageSize: null,
    queryDate: '',
    securityCode: '',
    sqlId: 'COMMON_SSE_CP_GPJCTPZ_GPLB_LRFP_FH_L',
    texts: null,
    type: '',
    validateCode: '',
  };
}
export function queryRecord(position: number, cash = '1.23450', sameDate = false): StockQueryItem {
  const date = new Date(Date.UTC(2026, 9, 19 - (sameDate && position === 2 ? 1 : position)));
  const ex = date.toISOString().slice(0, 10);
  date.setUTCDate(date.getUTCDate() - 1);
  const record = date.toISOString().slice(0, 10);
  const raw: Record<string, string | null> = Object.fromEntries(
    STOCK_QUERY_RAW_FIELDS.map((key) => [key, '']),
  );
  Object.assign(raw, {
    COMPANY_CODE: '600519',
    A_STOCK_CODE: '600519',
    COMPANY_ABBR: '贵州茅台',
    FULL_NAME: '贵州茅台酒股份有限公司',
    NUM: String(position),
    A_REG_DATE: record.replaceAll('-', ''),
    A_DIV_DATE: ex.replaceAll('-', ''),
    A_BEFR_TAX_DIV: cash,
    A_AFTR_TAX_DIV: '1.2345或0.9876',
    A_STOCK_VOL: '125008.16',
    ISSUE_VOL: '125008.1601',
  });
  return {
    position,
    record_date: record,
    ex_date: ex,
    gross_cash_per_share: cash,
    currency: 'CNY',
    cash_unit: 'yuan_per_share',
    raw_fields: Object.entries(raw).sort(([a], [b]) => (a < b ? -1 : 1)),
    status: 'reported',
    implementation_status: 'unverified',
    payment_status: 'unverified',
  };
}
export function queryFixture({
  total = 9,
  limit = 5,
  offset = 0,
  cash = '1.23450',
  sameDate = false,
  seconds = 0,
} = {}): StockQueryPage {
  const at = (second: number) =>
    new Date(Date.UTC(2026, 9, 20, 9, 0, second + seconds)).toISOString().replace('.000Z', 'Z');
  const records = Array.from({ length: total }, (_, index) =>
    queryRecord(index + 1, cash, sameDate),
  );
  const sourceRecords = records.map((row) => ({
    position: row.position,
    record_date: row.record_date,
    ex_date: row.ex_date,
    gross_cash_per_share: row.gross_cash_per_share,
    currency: row.currency,
    cash_unit: row.cash_unit,
    raw_fields: row.raw_fields,
  }));
  const pageCount = Math.ceil(total / 5);
  const rounds = [1, 2].map((number) => ({
    number,
    pages: Array.from({ length: pageCount }, (_, index) => {
      const pageRecords = sourceRecords.slice(index * 5, index * 5 + 5);
      const metadata = queryMetadata(index + 1, total);
      const rawRows = pageRecords.map((row) => Object.fromEntries(row.raw_fields));
      const body = canonicalQueryJson({
        ...metadata,
        pageHelp: { ...metadata.pageHelp, data: rawRows },
        result: rawRows,
      });
      return {
        page_no: index + 1,
        total,
        request_url: stockQueryPageUrl(index + 1),
        raw_sha256: createHash('sha256').update(body).digest('hex'),
        raw_size: Buffer.byteLength(body),
        received_at: at((number - 1) * pageCount + index + 1),
        metadata_digest: queryDigest(metadata),
        records: pageRecords,
      };
    }),
  }));
  const source = {
    contract: 'sse-stock-distribution-query/v1',
    parser_version: '600519-distribution-query/v1',
    instrument_id: STOCK_QUERY_ID,
    query_scope: STOCK_QUERY_SCOPE,
    started_at: at(0),
    completed_at: at(pageCount * 2 + 1),
    total_reported: total,
    records: sourceRecords,
    rounds,
    listing_complete_for_query: true,
    economic_history_complete: 'unverified',
    ttm_coverage: 'unverified',
    ttm_cash_per_share: null,
    ttm_yield: null,
    server_snapshot_atomicity: 'unverified',
  };
  const facts = Object.fromEntries(
    Object.entries(source).filter(
      ([key]) => !['started_at', 'completed_at', 'rounds'].includes(key),
    ),
  );
  const semantic = queryDigest({
    ...facts,
    page_metadata: rounds[0].pages.map((p) => ({
      page_no: p.page_no,
      metadata_digest: p.metadata_digest,
    })),
  });
  const receipt = queryDigest({ ...source, semantic_digest: semantic });
  const times = {
    started_at: source.started_at,
    completed_at: source.completed_at,
    recorded_at: at(pageCount * 2 + 2),
  };
  return {
    contract: 'stock-distribution-query-read/v1',
    instrument_id: STOCK_QUERY_ID,
    data_mode: 'real',
    checked_at: at(pageCount * 2 + 3),
    quality: {
      status: 'partial',
      reason_code: 'STOCK_DISTRIBUTION_QUERY_LISTING',
      reason: STOCK_QUERY_REASON,
    },
    context: {
      snapshot_id: semantic,
      receipt_id: receipt,
      query_scope_hash: STOCK_QUERY_SCOPE_HASH,
      limit,
      offset,
    },
    snapshot: {
      id: semantic,
      source_contract: 'sse-stock-distribution-query/v1',
      parser_version: '600519-distribution-query/v1',
      query_scope: STOCK_QUERY_SCOPE.map(([k, v]) => [k, v]),
      total_reported: total,
      ...times,
      listing_complete_for_query: true,
      economic_history_complete: 'unverified',
      ttm_coverage: 'unverified',
      ttm_cash_per_share: null,
      ttm_yield: null,
      server_snapshot_atomicity: 'unverified',
    },
    receipt: {
      id: receipt,
      ordinal: 1,
      ...times,
      rounds: rounds.map((r) => ({
        number: r.number,
        pages: r.pages.map((proof) => ({
          page_no: proof.page_no,
          total: proof.total,
          request_url: proof.request_url,
          raw_sha256: proof.raw_sha256,
          raw_size: proof.raw_size,
          received_at: proof.received_at,
          metadata_digest: proof.metadata_digest,
        })),
      })),
    },
    items: records.slice(offset, offset + limit),
    next_cursor:
      offset + limit < total ? queryCursor(semantic, receipt, limit, offset + limit) : null,
  };
}
export function emptyQueryFixture(): StockQueryEmpty {
  return {
    contract: 'stock-distribution-query-read/v1',
    instrument_id: STOCK_QUERY_ID,
    checked_at: '2026-10-20T09:10:00Z',
    data_mode: 'unavailable',
    quality: {
      status: 'not_collected',
      reason_code: 'STOCK_DISTRIBUTION_QUERY_NOT_COLLECTED',
      reason: STOCK_QUERY_EMPTY_REASON,
    },
    context: null,
    snapshot: null,
    receipt: null,
    items: [],
    next_cursor: null,
  };
}
