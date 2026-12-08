import { type FundDistribution, type PublishedDistributions } from './distributions-api';

export const DISTRIBUTION_ID = 'XSHG:510300';
export function distributionRecord(index = 0, id = DISTRIBUTION_ID): FundDistribution {
  const announced = new Date(Date.UTC(2026, 8, 30 - index));
  const nextDate = (days: number) =>
    new Date(announced.getTime() + days * 86_400_000).toISOString().slice(0, 10);
  const announcedOn = nextDate(0);
  return {
    id: (1000 - index).toString(16).padStart(64, '0'),
    announced_on: announcedOn,
    record_date: nextDate(4),
    ex_date: nextDate(7),
    payment_date: nextDate(15),
    cash_per_unit: `0.${1230 - index}`,
    currency: 'CNY',
    document_sha256: 'a'.repeat(64),
    document_url: `https://www.sse.com.cn/disclosure/fund/announcement/c/new/${announcedOn}/${id.split(':')[1]}_${announcedOn.replaceAll('-', '')}_VTCZ.pdf`,
    received_at: '2026-10-11T10:00:00Z',
  };
}
export function distributionPage({
  id = DISTRIBUTION_ID,
  total = 1,
  offset = 0,
}: { id?: string; total?: number; offset?: number } = {}): PublishedDistributions {
  const length = Math.min(20, total - offset);
  return {
    instrument_id: id,
    data_mode: 'real',
    quality: {
      status: 'partial',
      reason_code: 'DISCLOSURE_RECORDS_ONLY',
      reason: '仅解析指定区间的官方分配公告，未核验完整公司行动覆盖。',
    },
    snapshot_id: 'b'.repeat(64),
    items: Array.from({ length }, (_, index) => distributionRecord(offset + index, id)),
    summary: {
      record_count: total,
      coverage_start: '2026-01-05',
      coverage_end: '2026-10-10',
      history_complete: false,
      ttm_cash_per_unit: null,
      distribution_yield_ttm: null,
    },
    as_of: '2026-10-11T10:01:00Z',
    next_cursor: offset + length < total ? `page-${offset + length}` : null,
  };
}
