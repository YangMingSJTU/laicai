// Synthetic report DTOs for isolated tests only; never imported by the application.
import {
  FUND_PROFILE_ID,
  FUND_PROFILE_REASON,
  type PublishedFundProfile,
} from './fund-profile-api';
import type { Section } from './api';

export function fundProfileFixture(): PublishedFundProfile {
  return {
    instrument_id: FUND_PROFILE_ID,
    data_mode: 'real',
    quality: {
      status: 'partial',
      reason_code: 'FUND_REPORTED_PROFILE',
      reason: FUND_PROFILE_REASON,
    },
    items: [],
    summary: {
      snapshot_id: 'a'.repeat(64),
      contract: 'fund-profile/v1',
      instrument_id: FUND_PROFILE_ID,
      data_mode: 'real',
      source_id: 'sse-fund-report/v1',
      parser_version: 'sse-510300-interim-profile/v1',
      report: {
        title: 'TEST 2026 年中期报告 · 界面验收夹具',
        period_start: '2026-01-01',
        period_end: '2026-06-30',
        announced_on: '2026-08-29',
        received_at: '2026-10-19T08:00:00.123456Z',
        document_url:
          'https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-08-29/510300_20260829_TEST.pdf',
        document_sha256: 'b'.repeat(64),
        evidence_pages: [5, 7, 21, 23],
        audited: false,
      },
      full_name: 'TEST 沪深300 ETF 资料夹具',
      manager: 'TEST 基金管理人',
      custodian: 'TEST 基金托管人',
      benchmark: 'TEST 沪深300指数',
      inception_date: '2012-05-04',
      listing_date: '2012-05-28',
      net_assets_cny: '164321050123.45',
      total_units: '100000000000',
      unit_nav_cny: '1.6432',
      management_fee_annual_rate: '0.0015',
      custody_fee_annual_rate: '0.0005',
      fee_effective_from: null,
    },
    next_cursor: null,
    as_of: '2026-06-30',
  };
}
export function unavailableFundProfile(id = FUND_PROFILE_ID): Section {
  return {
    instrument_id: id,
    data_mode: 'unavailable',
    quality: {
      status: 'not_connected',
      reason_code: 'PROFILE_NOT_COLLECTED',
      reason: '尚未收取可核验的基金报告资料。',
    },
    items: [],
    summary: null,
    next_cursor: null,
    as_of: null,
  };
}
