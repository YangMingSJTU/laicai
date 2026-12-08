// Closed synthetic DTOs for isolated tests, never a source or simulation approval.
import { TEST_INSTRUMENT } from '../market/api.test-support';
import type { Instrument } from '../market/api';
import {
  EXCHANGE_SESSION_SEGMENTS,
  EXCHANGE_SESSION_SOURCES,
  type ExchangeSessionReference,
} from './exchange-session-reference-api';

export const SESSION_REFERENCE_ETF: Instrument = {
  ...structuredClone(TEST_INSTRUMENT),
  verification_status: 'verified',
};
export const SESSION_REFERENCE_STOCK: Instrument = {
  ...structuredClone(SESSION_REFERENCE_ETF),
  id: 'XSHG:600519',
  symbol: '600519',
  asset_type: 'stock',
  name: '测试股票（接口夹具）',
};
export function exchangeSessionReferenceFixture(
  instrument: Instrument = SESSION_REFERENCE_ETF,
): ExchangeSessionReference {
  return {
    contract: 'exchange-session-reference/v1',
    instrument_id: instrument.id,
    venue: 'XSHG',
    timezone: 'Asia/Shanghai',
    checked_at: '2026-10-24T12:00:05.000001Z',
    reference: {
      evidence_id: 'a'.repeat(64),
      recorded_at: '2026-10-24T12:00:04.000001Z',
      received_at: '2026-10-24T12:00:03.000001Z',
      effective_from: '2026-07-06',
      calendar_year: 2026,
      scheduled_days: 242,
      first_scheduled_day: '2026-01-05',
      last_scheduled_day: '2026-12-31',
      exception_coverage: 'unverified',
      simulation_enabled: false,
      segments: EXCHANGE_SESSION_SEGMENTS.map((segment) => ({ ...segment })),
      sources: EXCHANGE_SESSION_SOURCES.map((source, index) => ({
        ...source,
        received_at: `2026-10-24T12:00:0${index}.000001Z`,
      })),
    },
  };
}
