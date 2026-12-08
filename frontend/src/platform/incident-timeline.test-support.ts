import { CHECKED, hashId, incident, REQUEST_ID } from './incident-api.test-support';
import type { IncidentRow } from './incident-api';
import type { TimelineContinuation, TimelineEntry, TimelinePage } from './incident-timeline-api';

// Synthetic, ordered observations only; never inserted into a real incident stream.
export const TIMELINE_WATERMARK = 100;
const at = (version: number) => new Date(Date.UTC(2026, 9, 16, 7, 9 + version)).toISOString();
export function timelineEntries(total = 4): TimelineEntry[] {
  const entries: TimelineEntry[] = [];
  for (let version = 1; version <= total; version++) {
    const previous = entries.at(-1);
    let record: IncidentRow = {
      ...incident(),
      version,
      event_id: hashId(10000 + version),
      first_detected_at: at(1),
      detected_at: at(version),
      recorded_at: at(version),
    };
    const event_type = version === 2 ? 'acknowledged' : version === 4 ? 'not_reported' : 'observed';
    if (event_type === 'acknowledged')
      record = {
        ...structuredClone(previous!.record),
        version,
        event_id: record.event_id,
        recorded_at: at(version),
        acknowledgement: {
          event_id: record.event_id,
          request_id: REQUEST_ID,
          acknowledged_event_id: previous!.record.event_id,
          acknowledged_at: at(version),
        },
      };
    else if (event_type === 'not_reported')
      record = {
        ...structuredClone(previous!.record),
        version,
        event_id: record.event_id,
        state: 'unverified',
        detected_at: at(version),
        recorded_at: at(version),
        acknowledgement: null,
      };
    else if (version >= 3) {
      const task = record.snapshot.task!;
      task.occurred_at = at(version);
      task.message = `TEST：第 ${version} 次来源观测仍需核对`;
      task.reason_code = 'PROCESSING_FAILED';
      task.severity = 'error';
      task.source_status = 'failed';
      record.source_occurred_at = task.occurred_at;
    }
    entries.push({
      sequence: version * 2,
      event_type,
      previous_event_id: previous?.record.event_id ?? null,
      record,
    });
  }
  return entries.reverse();
}
export function timelinePage(total = 4, offset = 0): TimelinePage {
  const entries = timelineEntries(total);
  return {
    scope: 'fixture',
    incident_id: entries[0].record.incident_id,
    head_event_id: entries[0].record.event_id,
    checked_at: CHECKED,
    watermark: TIMELINE_WATERMARK,
    total_events: total,
    items: entries.slice(offset, offset + 20),
    next_cursor: offset + 20 < total ? 'dGltZWxpbmUtMg' : null,
  };
}
export function timelineContinuation(): TimelineContinuation {
  const first = timelinePage(22);
  return {
    cursor: first.next_cursor!,
    first,
    previous: first.items.at(-1)!,
    seenEventIds: first.items.map((entry) => entry.record.event_id),
  };
}
