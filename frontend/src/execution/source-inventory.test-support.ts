// Wire-only UI fixtures. These do not register real sources or create approvals.
import type { Instrument } from '../market/api';
import {
  SOURCE_CATEGORIES,
  type SourceInventory,
  type CalendarCollectionReceipt,
} from './source-inventory-api';

export function calendarCollectionReceiptFixture(): CalendarCollectionReceipt {
  return {
    id: 'c'.repeat(64),
    calendar_snapshot_id: 'b'.repeat(64),
    request_start: '2026-01-01',
    request_end: '2026-12-31',
    request_started_at: '2026-09-18T06:59:59.000001+00:00',
    received_at: '2026-09-18T07:00:00.000002+00:00',
    registered_at: '2026-09-18T08:45:00.000003+00:00',
    stdout_bytes: 19142,
    stdout_sha256: 'd'.repeat(64),
    metadata_sha256: 'e'.repeat(64),
    evidence_level: 'sdk_decoded_stdout_json',
  };
}
export function withCalendarCollectionReceipt(value: SourceInventory): SourceInventory {
  const result = structuredClone(value);
  const calendar = result.items.find((item) => item.category === 'calendar')!;
  calendar.collection_receipt = calendarCollectionReceiptFixture();
  calendar.received_at = calendar.collection_receipt.received_at;
  calendar.as_of = calendar.collection_receipt.received_at;
  calendar.blockers = calendar.blockers.filter(
    (code) => !code.startsWith('CALENDAR_COLLECTION_RECEIPT_'),
  );
  return result;
}

export function sourceInventoryFixture(instrument: Instrument, stored = true): SourceInventory {
  return {
    contract: 'simulation-source-inventory/v2',
    instrument_id: instrument.id,
    venue: instrument.venue,
    currency: instrument.currency,
    timezone: instrument.timezone,
    checked_at: '2026-09-19T08:00:00Z',
    simulation_enabled: false,
    formal_data_ready: false,
    view_context: stored ? `v1:${'a'.repeat(64)}:none:1` : null,
    items: SOURCE_CATEGORIES.map((category) => ({
      category,
      record_status: stored && ['market', 'calendar'].includes(category) ? 'present' : 'missing',
      evidence_id:
        stored && ['market', 'calendar'].includes(category)
          ? (category === 'market' ? 'a' : 'b').repeat(64)
          : null,
      coverage_start: stored && ['market', 'calendar'].includes(category) ? '2026-01-05' : null,
      coverage_end: stored && ['market', 'calendar'].includes(category) ? '2026-09-18' : null,
      record_count:
        stored && ['market', 'calendar'].includes(category)
          ? category === 'market'
            ? 183
            : 242
          : null,
      received_at: stored && category === 'market' ? '2026-09-18T08:00:00Z' : null,
      as_of:
        stored && ['market', 'calendar'].includes(category)
          ? category === 'market'
            ? '2026-09-18T08:30:00Z'
            : '2026-09-18T07:00:00Z'
          : null,
      source_published_at: null,
      source_ids:
        stored && ['market', 'calendar'].includes(category) ? [`${category}-source-v1`] : [],
      blockers: [
        stored && ['market', 'calendar'].includes(category)
          ? 'RESEARCH_RECORDS_NOT_SIMULATION_APPROVAL'
          : 'SOURCE_RECORD_MISSING',
        ...(stored && category === 'calendar' ? ['CALENDAR_COLLECTION_RECEIPT_MISSING'] : []),
      ],
      collection_receipt: null,
    })),
  };
}
