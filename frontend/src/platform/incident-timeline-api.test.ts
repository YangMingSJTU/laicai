import { afterEach, describe, expect, it, vi } from 'vitest';
import { IncidentApiError } from './incident-api';
import {
  getIncidentTimeline,
  parseTimelinePage,
  timelineError,
  type TimelineEntry,
} from './incident-timeline-api';
import { CHECKED, hashId, json } from './incident-api.test-support';
import {
  timelineContinuation,
  timelineEntries,
  timelinePage,
  TIMELINE_WATERMARK,
} from './incident-timeline.test-support';

const originalFetch = globalThis.fetch;
afterEach(() => {
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
});
const parse = (value = timelinePage()) =>
  parseTimelinePage(value, 'fixture', timelineEntries()[0].record, TIMELINE_WATERMARK);
describe('fixed incident event prefix', () => {
  it('keeps a historical acknowledgement separate from a later unverified head', () => {
    const value = timelinePage();
    expect(parse(value)).toBe(value);
    expect(value.items.map((entry) => entry.event_type)).toEqual([
      'not_reported',
      'observed',
      'acknowledged',
      'observed',
    ]);
    expect(value.items[0].record.acknowledgement).toBeNull();
    expect(value.items[2].record.acknowledgement!.acknowledged_event_id).toBe(
      value.items[3].record.event_id,
    );
  });
  it('accepts a new timeline read clock later than the outer incident reading', () => {
    const value = timelinePage();
    value.checked_at = '2026-10-16T09:00:00Z';
    expect(parse(value)).toBe(value);
  });
  it('compares head content structurally, not by JSON property order', () => {
    const value = timelinePage();
    value.items[0].record = Object.fromEntries(
      Object.entries(value.items[0].record).reverse(),
    ) as TimelineEntry['record'];
    expect(parse(value)).toBe(value);
  });
  it.each([
    [
      'unknown field',
      (v: Record<string, unknown>) => {
        v.private_payload = 'private';
      },
    ],
    [
      'wrong scope',
      (v: Record<string, unknown>) => {
        v.scope = 'real';
      },
    ],
    [
      'wrong incident',
      (v: Record<string, unknown>) => {
        v.incident_id = hashId(9999);
      },
    ],
    [
      'wrong head',
      (v: Record<string, unknown>) => {
        v.head_event_id = hashId(9999);
      },
    ],
    [
      'wrong watermark',
      (v: Record<string, unknown>) => {
        v.watermark = 101;
      },
    ],
    [
      'unsafe watermark',
      (v: Record<string, unknown>) => {
        v.watermark = Number.MAX_SAFE_INTEGER + 1;
      },
    ],
    [
      'wrong total',
      (v: Record<string, unknown>) => {
        v.total_events = 5;
      },
    ],
    [
      'boolean total',
      (v: Record<string, unknown>) => {
        v.total_events = true;
      },
    ],
    [
      'zero total',
      (v: Record<string, unknown>) => {
        v.total_events = 0;
      },
    ],
    [
      'nonUTC clock',
      (v: Record<string, unknown>) => {
        v.checked_at = '2026-10-16T16:00:00+08:00';
      },
    ],
    [
      'invalid day',
      (v: Record<string, unknown>) => {
        v.checked_at = '2026-02-30T08:00:00Z';
      },
    ],
    [
      'bad cursor',
      (v: Record<string, unknown>) => {
        v.next_cursor = 'private?token';
      },
    ],
    [
      'empty page',
      (v: Record<string, unknown>) => {
        v.items = [];
      },
    ],
  ] as const)('rejects response %s', (_label, mutate) => {
    const value = timelinePage();
    mutate(value as unknown as Record<string, unknown>);
    expect(() => parse(value)).toThrow(IncidentApiError);
  });
  it.each([
    [
      'extra entry fields',
      (e: TimelineEntry) => {
        Object.assign(e, { payload: 'private' });
      },
    ],
    [
      'unknown type',
      (e: TimelineEntry) => {
        e.event_type = 'recovered' as TimelineEntry['event_type'];
      },
    ],
    [
      'sequence past watermark',
      (e: TimelineEntry) => {
        e.sequence = 101;
      },
    ],
    [
      'sequence below ordinal',
      (e: TimelineEntry) => {
        e.sequence = 1;
      },
    ],
    [
      'unsafe sequence',
      (e: TimelineEntry) => {
        e.sequence = Number.MAX_SAFE_INTEGER + 1;
      },
    ],
    [
      'missing previous',
      (e: TimelineEntry) => {
        e.previous_event_id = null;
      },
    ],
    [
      'self reference',
      (e: TimelineEntry) => {
        e.previous_event_id = e.record.event_id;
      },
    ],
    [
      'foreign incident',
      (e: TimelineEntry) => {
        e.record.incident_id = hashId(9999);
      },
    ],
    [
      'foreign binding',
      (e: TimelineEntry) => {
        e.record.binding.source_id = hashId(9999);
      },
    ],
    [
      'wrong ordinal',
      (e: TimelineEntry) => {
        e.record.version = 3;
      },
    ],
    [
      'future microsecond',
      (e: TimelineEntry) => {
        e.record.recorded_at = '2026-10-16T08:00:00.000101Z';
      },
    ],
    [
      'false absence recovery',
      (e: TimelineEntry) => {
        e.record.state = 'recovered';
      },
    ],
    [
      'head content mismatch',
      (e: TimelineEntry) => {
        e.record.snapshot.task!.message = 'different';
      },
    ],
  ] as const)('rejects entry %s', (_label, mutate) => {
    const value = timelinePage();
    mutate(value.items[0]);
    expect(() => parse(value)).toThrow(IncidentApiError);
  });
  it.each([
    'reference',
    'sequence',
    'clock',
    'first-detection',
    'ack-type',
    'ack-target',
    'ack-source',
    'absence-source',
    'initial-type',
    'initial-previous',
    'initial-detection',
    'observed-state',
  ] as const)('rejects linked-history %s', (kind) => {
    const value = timelinePage();
    if (kind === 'reference') value.items[0].previous_event_id = hashId(9999);
    if (kind === 'sequence') value.items[1].sequence = value.items[0].sequence;
    if (kind === 'clock') value.items[1].record.recorded_at = '2026-10-16T07:14:00Z';
    if (kind === 'first-detection')
      value.items[1].record.first_detected_at = '2026-10-16T07:09:00Z';
    if (kind === 'ack-type') value.items[2].event_type = 'observed';
    if (kind === 'ack-target')
      value.items[2].record.acknowledgement!.acknowledged_event_id = hashId(9999);
    if (kind === 'ack-source')
      value.items[2].record.snapshot.task!.message = 'different historical source';
    if (kind === 'absence-source') {
      value.items[0].record.snapshot.task!.message = 'different preserved source';
    }
    if (kind === 'initial-type') value.items[3].event_type = 'not_reported';
    if (kind === 'initial-previous') value.items[3].previous_event_id = hashId(9999);
    if (kind === 'initial-detection')
      value.items[3].record.detected_at = value.items[3].record.recorded_at =
        '2026-10-16T07:11:00Z';
    if (kind === 'observed-state') value.items[1].record.state = 'unverified';
    expect(() => parse(value)).toThrow(IncidentApiError);
  });
  it('appends continuous old ordinals without assuming global sequences are contiguous', () => {
    const last = timelinePage(22, 20);
    expect(
      parseTimelinePage(
        last,
        'fixture',
        timelineEntries(22)[0].record,
        100,
        timelineContinuation(),
      ).items.map((e) => e.record.version),
    ).toEqual([2, 1]);
  });
  it.each(['head', 'ack-clock', 'detection', 'state'] as const)(
    'rejects an acknowledgement that changes its %s evidence',
    (kind) => {
      const value = timelinePage(),
        row = value.items[2].record;
      if (kind === 'head') row.acknowledgement!.event_id = hashId(9999);
      if (kind === 'ack-clock')
        row.acknowledgement!.acknowledged_at = '2026-10-16T07:11:00.000001Z';
      if (kind === 'detection') row.detected_at = '2026-10-16T07:10:00.000001Z';
      if (kind === 'state') row.state = 'unverified';
      expect(() => parse(value)).toThrow(IncidentApiError);
    },
  );
  it.each([
    'clock',
    'head',
    'watermark',
    'total',
    'duplicate',
    'broken-edge',
    'repeated-cursor',
    'short-page',
  ] as const)('rejects cursor page %s', (kind) => {
    const value = timelinePage(22, 20);
    if (kind === 'clock') value.checked_at = '2026-10-16T08:00:00.000101Z';
    if (kind === 'head') value.head_event_id = hashId(9999);
    if (kind === 'watermark') value.watermark = 101;
    if (kind === 'total') value.total_events = 23;
    if (kind === 'duplicate') value.items[0] = timelineEntries(22)[19];
    if (kind === 'broken-edge') value.items[0].record.event_id = hashId(9999);
    if (kind === 'repeated-cursor') value.next_cursor = 'dGltZWxpbmUtMg';
    if (kind === 'short-page') value.items.pop();
    expect(() =>
      parseTimelinePage(
        value,
        'fixture',
        timelineEntries(22)[0].record,
        100,
        timelineContinuation(),
      ),
    ).toThrow(IncidentApiError);
  });
  it('cannot omit a cursor before v1 or invent a cursor after v1', () => {
    const first = timelinePage(22);
    first.next_cursor = null;
    expect(() => parseTimelinePage(first, 'fixture', timelineEntries(22)[0].record, 100)).toThrow(
      IncidentApiError,
    );
    const end = timelinePage();
    end.next_cursor = 'dGltZWxpbmUtMg';
    expect(() => parse(end)).toThrow(IncidentApiError);
  });
});
describe('timeline transport is GET-only and scope bound', () => {
  it('sends the exact outer head/watermark and abort signal, with no write or body', async () => {
    const fetch = vi.fn().mockResolvedValue(json(timelinePage()));
    vi.stubGlobal('fetch', fetch);
    const outer = timelineEntries()[0].record,
      signal = new AbortController().signal;
    await getIncidentTimeline('fixture', outer, 100, signal);
    const [url, init] = fetch.mock.calls[0];
    const params = new URL(String(url), 'http://localhost');
    expect(params.pathname).toBe(`/api/v1/system/incidents/${outer.incident_id}/events`);
    expect([...params.searchParams]).toEqual([
      ['scope', 'fixture'],
      ['head_event_id', outer.event_id],
      ['watermark', '100'],
      ['limit', '20'],
    ]);
    expect(init).toMatchObject({ method: 'GET', cache: 'no-store', signal });
    expect(init.body).toBeUndefined();
  });
  it.each([403, 404])(
    'preserves HTTP %i for malformed or empty refusal without reading private text',
    async (status) => {
      vi.stubGlobal(
        'fetch',
        vi
          .fn()
          .mockResolvedValue(
            new Response(status === 403 ? '<html>PRIVATE</html>' : null, { status }),
          ),
      );
      await expect(
        getIncidentTimeline('fixture', timelineEntries()[0].record, 100),
      ).rejects.toMatchObject({ status });
      expect(timelineError(new IncidentApiError('PRIVATE', status))).not.toContain('PRIVATE');
    },
  );
  it('rejects successful bad JSON and ignores a late aborted response', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('PRIVATE', { status: 200 })));
    await expect(
      getIncidentTimeline('fixture', timelineEntries()[0].record, 100),
    ).rejects.toMatchObject({ status: 502 });
    const controller = new AbortController();
    controller.abort();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json(timelinePage())));
    await expect(
      getIncidentTimeline('fixture', timelineEntries()[0].record, 100, controller.signal),
    ).rejects.toMatchObject({ name: 'AbortError' });
  });
  it.each(['scope', 'watermark', 'cursor', 'other-head', 'seen-order'] as const)(
    'rejects invalid query %s before fetch',
    async (kind) => {
      const fetch = vi.fn();
      vi.stubGlobal('fetch', fetch);
      const outer = timelineEntries(22)[0].record,
        next = timelineContinuation();
      if (kind === 'cursor') next.cursor = 'private?cursor';
      if (kind === 'other-head') next.first.head_event_id = hashId(9999);
      if (kind === 'seen-order') next.seenEventIds.reverse();
      await expect(
        getIncidentTimeline(
          kind === 'scope' ? ('shared' as 'real') : 'fixture',
          outer,
          kind === 'watermark' ? 0 : 100,
          undefined,
          next,
        ),
      ).rejects.toMatchObject({ status: 422 });
      expect(fetch).not.toHaveBeenCalled();
    },
  );
  it.each([400, 409])(
    'asks for upper-history refresh on %i, never an automatic new head',
    (status) => {
      expect(timelineError(new IncidentApiError('UNKNOWN', status))).toContain(
        '先刷新上层异常记录',
      );
      expect(timelineError(new IncidentApiError('UNKNOWN', status))).toContain(
        '未自动切换事件版本',
      );
      expect(CHECKED).toContain('000100');
    },
  );
});
