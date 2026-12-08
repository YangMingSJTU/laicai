import { createHash } from 'node:crypto';
import { lstatSync, readFileSync } from 'node:fs';
import { isAbsolute } from 'node:path';
import { it } from 'vitest';
import {
  parseAcknowledgeReceipt,
  parseIncidentPage,
  type AcknowledgeCommand,
  type IncidentContinuation,
  type IncidentFilter,
  type IncidentPage,
  type IncidentRow,
} from './incident-api';
import {
  parseTimelinePage,
  type TimelineContinuation,
  type TimelinePage,
  type TimelineEntry,
} from './incident-timeline-api';

// Only an explicit opt-in reads the captured public artifact. This does not call
// an API, launch a browser, verify private commitments or claim cold-start E2E.
const CONTRACT = 'decision-transition-http-capture/v1';
const MAX_BYTES = 4 * 1024 * 1024;
function requireCapture(value: unknown): asserts value {
  if (!value) throw new Error('INVALID_DECISION_PUBLIC_CAPTURE');
}
function object(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}
function exact(value: unknown, keys: readonly string[]): value is Record<string, unknown> {
  return (
    object(value) &&
    Object.keys(value).length === keys.length &&
    keys.every((k) => Object.hasOwn(value, k))
  );
}
function nonempty(value: unknown): value is unknown[] {
  return Array.isArray(value) && value.length > 0;
}
function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  if (object(value))
    return `{${Object.keys(value)
      .sort()
      .map((k) => `${JSON.stringify(k)}:${canonical(value[k])}`)
      .join(',')}}`;
  return JSON.stringify(value);
}
function digest(value: unknown) {
  return createHash('sha256').update(canonical(value), 'utf8').digest('hex');
}
const rowKey = (incident: string, event: string) => `${incident}:${event}`;
function addRow(rows: Map<string, IncidentRow>, row: IncidentRow) {
  // These are public binding digests. Neither source_fingerprint nor
  // binding_fingerprint can be reconstructed from the public projection.
  requireCapture(
    digest({ contract: 'platform-incident-binding/v1', binding: row.binding }) === row.incident_id,
  );
  const projection = row.snapshot.decision_transition?.source_projection;
  if (projection) requireCapture(projection.subject_reference === row.binding.source_id);
  const key = rowKey(row.incident_id, row.event_id),
    previous = rows.get(key);
  requireCapture(!previous || canonical(previous) === canonical(row));
  rows.set(key, row);
}
function readCapture() {
  const path = process.env.LAICAI_DECISION_TRANSITION_CAPTURE;
  requireCapture(typeof path === 'string' && isAbsolute(path) && /\.json$/i.test(path));
  const info = lstatSync(path);
  requireCapture(info.isFile() && info.size > 0 && info.size <= MAX_BYTES);
  const bytes = readFileSync(path);
  requireCapture(bytes.byteLength <= MAX_BYTES);
  const value: unknown = JSON.parse(bytes.toString('utf8'));
  requireCapture(
    exact(value, ['contract', 'scope', 'incident_pages', 'timeline_pages', 'acknowledgements']),
  );
  requireCapture(value.contract === CONTRACT && value.scope === 'fixture');
  requireCapture(
    nonempty(value.incident_pages) &&
      nonempty(value.timeline_pages) &&
      nonempty(value.acknowledgements),
  );
  return value;
}

it.skipIf(process.env.LAICAI_DECISION_TRANSITION_CROSSSTACK !== '1')(
  'accepts captured owned-PG HTTP decision history, fixed pagination and ACK through production parsers',
  () => {
    const captured = readCapture();
    const rows = new Map<string, IncidentRow>();
    const incidentHeads = new Map<string, IncidentRow>();
    for (const group of captured.incident_pages as unknown[]) {
      requireCapture(exact(group, ['status', 'pages']));
      requireCapture(
        ['all', 'unacknowledged'].includes(String(group.status)) && nonempty(group.pages),
      );
      let first: IncidentPage | undefined, previous: IncidentPage | undefined;
      const seenIds: string[] = [];
      for (const raw of group.pages) {
        let continuation: IncidentContinuation | undefined;
        if (previous) {
          requireCapture(previous.next_cursor && previous.items.length && first);
          continuation = {
            cursor: previous.next_cursor,
            first,
            previous: previous.items.at(-1)!,
            seenIds: [...seenIds],
          };
        }
        const parsed = parseIncidentPage(
          raw,
          'fixture',
          group.status as IncidentFilter,
          continuation,
        );
        first ??= parsed;
        previous = parsed;
        for (const row of parsed.items) {
          addRow(rows, row);
          addRow(incidentHeads, row);
          seenIds.push(row.incident_id);
        }
      }
      requireCapture(previous?.next_cursor === null);
    }
    requireCapture([...incidentHeads.values()].some((row) => !!row.snapshot.decision_transition));
    for (const group of captured.timeline_pages as unknown[]) {
      requireCapture(nonempty(group) && object(group[0]));
      const head = group[0];
      requireCapture(
        typeof head.incident_id === 'string' && typeof head.head_event_id === 'string',
      );
      const outer = incidentHeads.get(rowKey(head.incident_id, head.head_event_id));
      requireCapture(outer && typeof head.watermark === 'number');
      let first: TimelinePage | undefined, previous: TimelinePage | undefined;
      const seenEventIds: string[] = [];
      const loadedEntries: TimelineEntry[] = [];
      for (const raw of group) {
        let continuation: TimelineContinuation | undefined;
        if (previous) {
          requireCapture(previous.next_cursor && previous.items.length && first);
          continuation = {
            cursor: previous.next_cursor,
            first,
            previous: previous.items.at(-1)!,
            seenEventIds: [...seenEventIds],
            loadedEntries: [...loadedEntries],
          };
        }
        const parsed = parseTimelinePage(raw, 'fixture', outer, head.watermark, continuation);
        first ??= parsed;
        previous = parsed;
        for (const entry of parsed.items) {
          addRow(rows, entry.record);
          seenEventIds.push(entry.record.event_id);
          loadedEntries.push(entry);
        }
      }
      requireCapture(previous?.next_cursor === null);
    }
    for (const entry of captured.acknowledgements as unknown[]) {
      requireCapture(
        exact(entry, ['command', 'payload']) &&
          exact(entry.command, ['scope', 'expected_event_id', 'request_id']) &&
          object(entry.payload),
      );
      const command = entry.command;
      requireCapture(
        command.scope === 'fixture' &&
          typeof command.expected_event_id === 'string' &&
          /^[0-9a-f]{64}$/.test(command.expected_event_id) &&
          typeof command.request_id === 'string' &&
          /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(command.request_id) &&
          typeof entry.payload.incident_id === 'string',
      );
      const original = rows.get(rowKey(entry.payload.incident_id, command.expected_event_id));
      requireCapture(original && original.acknowledgement === null);
      const receipt = parseAcknowledgeReceipt(
        entry.payload,
        original,
        command as AcknowledgeCommand,
      );
      const acknowledged = rows.get(rowKey(receipt.incident_id, receipt.event_id));
      requireCapture(
        acknowledged &&
          acknowledged.version === receipt.version &&
          acknowledged.acknowledgement?.acknowledged_event_id === command.expected_event_id &&
          acknowledged.acknowledgement.request_id === command.request_id &&
          acknowledged.recorded_at === receipt.acknowledged_at &&
          canonical(acknowledged.snapshot) === canonical(original.snapshot) &&
          acknowledged.state === original.state,
      );
    }
  },
);
