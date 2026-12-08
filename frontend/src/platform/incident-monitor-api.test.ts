import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  getIncidentMonitor,
  IncidentMonitorApiError,
  MONITOR_STATES,
  monitorError,
  parseIncidentMonitor,
  type IncidentMonitorStatus,
} from './incident-monitor-api';
import { monitorFixture } from './incident-monitor.test-support';

const CHECKED = '2026-10-16T08:00:00Z',
  PRIVATE = 'PRIVATE_PASSWORD_URL';
const original = globalThis.fetch;
afterEach(() => {
  vi.stubGlobal('fetch', original);
  vi.restoreAllMocks();
});
const sample = (state: IncidentMonitorStatus['state'] = 'recorded') =>
  monitorFixture('fixture', CHECKED, state);
describe('strict current serving API sampling status, not history or business health', () => {
  it.each(['source_outcome', 'delivery_outcome', 'attempt_outcome', 'state'] as const)(
    'rejects JSON arrays and toString-shaped objects in %s without coercion',
    (field) => {
      const text = {
        source_outcome: 'sampled',
        delivery_outcome: 'pending',
        attempt_outcome: 'busy',
        state: 'recorded',
      }[field];
      for (const malformed of [[text], [], {}, { toString: text }, { 0: text, length: 1 }]) {
        for (const state of ['late', 'stopping', 'stopped'] as const) {
          const value = sample(field === 'attempt_outcome' ? 'busy' : 'recorded');
          if (field === 'attempt_outcome') {
            value.state = state;
            Object.assign(value.attempt!, { outcome: malformed });
          } else if (field === 'state') Object.assign(value, { state: malformed });
          else Object.assign(value.last_commit!, { [field]: malformed });
          // Roundtrip JSON: no executable custom object or toString function.
          expect(() => parseIncidentMonitor(JSON.parse(JSON.stringify(value)), 'fixture')).toThrow(
            'INVALID_RESPONSE',
          );
        }
      }
    },
  );
  it.each([
    ['sampled', 'no_pending', 'recorded'],
    ['sampled', 'pending', 'delivery_pending'],
    ['unavailable', 'no_pending', 'source_unavailable'],
    ['unavailable', 'pending', 'source_unavailable'],
  ] as const)(
    'keeps %s sampling and %s delivery independent with primary %s',
    (source, delivery, state) => {
      const value = sample(state);
      value.last_commit!.source_outcome = source;
      value.last_commit!.delivery_outcome = delivery;
      expect(parseIncidentMonitor(value, 'fixture')).toBe(value);
      for (const wrong of ['recorded', 'delivery_pending', 'source_unavailable'] as const) {
        if (wrong === state) continue;
        const invalid = structuredClone(value);
        invalid.state = invalid.attempt!.outcome = wrong;
        expect(() => parseIncidentMonitor(invalid, 'fixture')).toThrow('INVALID_RESPONSE');
      }
    },
  );
  it('rejects v1 instead of silently inferring a delivery outcome', () => {
    const value = { ...sample(), contract: 'platform-incident-monitor/v1' };
    expect(() => parseIncidentMonitor(value, 'fixture')).toThrow('INVALID_RESPONSE');
  });
  it.each([undefined, null, true, 0, '', 'complete', 'PRIVATE'])(
    'rejects missing, coerced or unknown delivery outcome %s',
    (delivery) => {
      const value = sample();
      Object.assign(value.last_commit!, { delivery_outcome: delivery });
      if (delivery === undefined) Reflect.deleteProperty(value.last_commit!, 'delivery_outcome');
      expect(() => parseIncidentMonitor(value, 'fixture')).toThrow('INVALID_RESPONSE');
    },
  );
  it('does not accept global or other-scope merged delivery counts', () => {
    const value = sample('delivery_pending');
    Object.assign(value.last_commit!, { consumed: 100, fixture_count: 98, real_count: 2 });
    expect(() => parseIncidentMonitor(value, 'fixture')).toThrow('INVALID_RESPONSE');
  });
  it.each(MONITOR_STATES)('accepts exact %s with its original call phase', (state) => {
    const value = sample(state);
    expect(parseIncidentMonitor(value, 'fixture')).toEqual(value);
  });
  it('accepts executor rejection without inventing actual entry', () => {
    const value = sample('failed');
    value.attempt!.started_at = null;
    expect(parseIncidentMonitor(value, 'fixture').attempt!.started_at).toBeNull();
  });
  it('keeps an older commit separate from a later busy call', () => {
    const value = sample('busy');
    value.last_commit = {
      cycle: 1,
      source_checked_at: '2026-10-16T07:58:30Z',
      confirmed_at: '2026-10-16T07:59:00Z',
      source_outcome: 'sampled',
      delivery_outcome: 'no_pending',
    };
    expect(parseIncidentMonitor(value, 'fixture').last_commit!.cycle).toBe(1);
  });
  it('allows a later serving API context to replace the old process without inheriting history', () => {
    const value = sample('starting');
    value.observer_context = 'a'.repeat(64);
    expect(parseIncidentMonitor(value, 'fixture')).toMatchObject({
      state: 'starting',
      last_commit: null,
      history_complete: false,
    });
  });
  const mutations: [string, (v: IncidentMonitorStatus) => void][] = [
    [
      'wrong authority',
      (v) => {
        v.authority = 'global' as 'serving_api';
      },
    ],
    [
      'other scope',
      (v) => {
        v.scope = 'real';
      },
    ],
    [
      'unknown context',
      (v) => {
        v.observer_context = PRIVATE;
      },
    ],
    [
      'pretend complete history',
      (v) => {
        v.history_complete = true as false;
      },
    ],
    [
      'integer instead of false',
      (v) => {
        v.history_complete = 0 as unknown as false;
      },
    ],
    [
      'false instead of config bool',
      (v) => {
        v.enabled = 0 as unknown as boolean;
      },
    ],
    [
      'wrong interval',
      (v) => {
        v.interval_seconds = 30 as 60;
      },
    ],
    [
      'wrong stale period',
      (v) => {
        v.stale_after_seconds = 60 as 180;
      },
    ],
    [
      'future initialization',
      (v) => {
        v.process_started_at = '2026-10-16T08:00:00.000001Z';
      },
    ],
    [
      'naive API clock',
      (v) => {
        v.checked_at = '2026-10-16T08:00:00';
      },
    ],
    [
      'offset source clock',
      (v) => {
        v.attempt!.queued_at = '2026-10-16T15:59:30+08:00';
      },
    ],
    [
      'bad date',
      (v) => {
        v.checked_at = '2026-02-30T08:00:00Z';
      },
    ],
    [
      'zero lifetime',
      (v) => {
        v.valid_until = v.checked_at;
      },
    ],
    [
      'overlong lifetime',
      (v) => {
        v.valid_until = '2026-10-16T08:01:00.000001Z';
      },
    ],
    [
      'unknown state',
      (v) => {
        v.state = PRIVATE as IncidentMonitorStatus['state'];
      },
    ],
    [
      'disabled with evidence',
      (v) => {
        v.enabled = false;
        v.state = 'disabled';
      },
    ],
    [
      'enabled disabled',
      (v) => {
        v.state = 'disabled';
      },
    ],
    [
      'starting borrows commit',
      (v) => {
        v.state = 'starting';
      },
    ],
    [
      'running borrows return',
      (v) => {
        v.state = 'running';
      },
    ],
    [
      'missing attempt',
      (v) => {
        v.attempt = null;
      },
    ],
    [
      'unsafe cycle',
      (v) => {
        v.attempt!.cycle = Number.MAX_SAFE_INTEGER + 1;
      },
    ],
    [
      'boolean cycle',
      (v) => {
        v.attempt!.cycle = true as unknown as number;
      },
    ],
    [
      'unknown attempt phase',
      (v) => {
        v.attempt!.outcome = PRIVATE as 'recorded';
      },
    ],
    [
      'before process initialization',
      (v) => {
        v.attempt!.queued_at = '2026-10-16T07:57:59Z';
      },
    ],
    [
      'future enqueue',
      (v) => {
        v.attempt!.queued_at = '2026-10-16T08:00:00.000001Z';
      },
    ],
    [
      'entry before enqueue',
      (v) => {
        v.attempt!.started_at = '2026-10-16T07:59:20Z';
      },
    ],
    [
      'return before entry',
      (v) => {
        v.attempt!.finished_at = '2026-10-16T07:59:29Z';
      },
    ],
    [
      'future return',
      (v) => {
        v.attempt!.finished_at = '2026-10-16T08:00:00.000001Z';
      },
    ],
    [
      'queued has entry',
      (v) => {
        v.attempt!.outcome = 'queued';
        v.state = 'queued';
        v.last_commit = null;
      },
    ],
    [
      'running has return',
      (v) => {
        v.attempt!.outcome = 'running';
        v.state = 'running';
        v.last_commit = null;
      },
    ],
    [
      'recorded without entry',
      (v) => {
        v.attempt!.started_at = null;
      },
    ],
    [
      'recorded without return',
      (v) => {
        v.attempt!.finished_at = null;
      },
    ],
    [
      'recorded without commit',
      (v) => {
        v.last_commit = null;
      },
    ],
    [
      'future commit cycle',
      (v) => {
        v.last_commit!.cycle = 3;
      },
    ],
    [
      'older commit cannot support current recorded',
      (v) => {
        v.last_commit!.cycle = 1;
      },
    ],
    [
      'future sample',
      (v) => {
        v.last_commit!.source_checked_at = '2026-10-16T08:00:00.000001Z';
      },
    ],
    [
      'commit before sample',
      (v) => {
        v.last_commit!.confirmed_at = '2026-10-16T07:59:39Z';
      },
    ],
    [
      'commit not actual return',
      (v) => {
        v.last_commit!.confirmed_at = '2026-10-16T07:59:56Z';
      },
    ],
    [
      'sample predates executor',
      (v) => {
        v.last_commit!.source_checked_at = '2026-10-16T07:59:30Z';
      },
    ],
    [
      'unknown source outcome',
      (v) => {
        v.last_commit!.source_outcome = PRIVATE as 'sampled';
      },
    ],
    [
      'recorded not sampled',
      (v) => {
        v.last_commit!.source_outcome = 'unavailable';
      },
    ],
  ];
  it.each(mutations)('rejects %s without raw diagnostics', (_name, change) => {
    const value = sample();
    change(value);
    expect(() => parseIncidentMonitor(value, 'fixture')).toThrow('INVALID_RESPONSE');
  });
  it.each(['top', 'attempt', 'commit'] as const)(
    'rejects extra %s fields rather than expose private payloads',
    (location) => {
      const value = sample();
      Object.assign(
        location === 'top' ? value : location === 'attempt' ? value.attempt! : value.last_commit!,
        { private: PRIVATE },
      );
      expect(() => parseIncidentMonitor(value, 'fixture')).toThrow('INVALID_RESPONSE');
    },
  );
  it('cuts positive lifetime at the remaining UTC stale boundary with microsecond precision', () => {
    const value = sample('queued');
    value.process_started_at = '2026-10-16T07:00:00Z';
    value.attempt!.queued_at = '2026-10-16T07:57:00.000001Z';
    value.valid_until = '2026-10-16T08:00:00.000001Z';
    expect(parseIncidentMonitor(value, 'fixture')).toEqual(value);
    value.valid_until = '2026-10-16T08:00:00.000002Z';
    expect(() => parseIncidentMonitor(value, 'fixture')).toThrow('INVALID_RESPONSE');
    value.valid_until = '2026-10-16T08:01:00Z';
    value.state = 'late';
    expect(parseIncidentMonitor(value, 'fixture').attempt!.outcome).toBe('queued');
  });
  it('cannot expose a positive state at the exact 180-second boundary', () => {
    const value = sample('starting');
    value.process_started_at = '2026-10-16T07:57:00Z';
    expect(() => parseIncidentMonitor(value, 'fixture')).toThrow('INVALID_RESPONSE');
    value.state = 'late';
    expect(parseIncidentMonitor(value, 'fixture').state).toBe('late');
  });
  it('stopping may contain a completed call but stopped cannot pretend a live executor ended', () => {
    const value = sample();
    value.state = 'stopping';
    expect(parseIncidentMonitor(value, 'fixture').attempt!.outcome).toBe('recorded');
    const stopped = sample('running');
    stopped.state = 'stopped';
    expect(() => parseIncidentMonitor(stopped, 'fixture')).toThrow('INVALID_RESPONSE');
  });
  it('uses strict GET/no-store, no body and request-start monotonic validity', async () => {
    const signal = new AbortController().signal;
    vi.spyOn(performance, 'now').mockReturnValue(50);
    const fetch = vi.fn(async () => new Response(JSON.stringify(sample())));
    vi.stubGlobal('fetch', fetch);
    const result = await getIncidentMonitor('fixture', signal);
    expect(result.expiresAtMonotonic).toBe(60050);
    expect(fetch).toHaveBeenCalledWith('/api/v1/system/incident-monitor?scope=fixture', {
      method: 'GET',
      cache: 'no-store',
      headers: { Accept: 'application/json' },
      signal,
    });
  });
  it.each([403, 404, 503])(
    'ignores private HTML in %s without echo or JSON assumptions',
    async (status) => {
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => new Response(`<html>${PRIVATE}</html>`, { status })),
      );
      const error = await getIncidentMonitor('fixture').catch((error) => error);
      expect(error).toBeInstanceOf(IncidentMonitorApiError);
      expect(error.status).toBe(status);
      expect(monitorError(error)).not.toContain(PRIVATE);
    },
  );
  it.each(['html', 'wrong-scope'])('rejects malformed 200 %s', async (mode) => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(mode === 'html' ? PRIVATE : JSON.stringify({ ...sample(), scope: 'real' })),
      ),
    );
    await expect(getIncidentMonitor('fixture')).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it('ignores an aborted old refusal and an aborted decoded success', async () => {
    const controller = new AbortController();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        controller.abort();
        return new Response(PRIVATE, { status: 403 });
      }),
    );
    await expect(getIncidentMonitor('fixture', controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
    const decoded = new AbortController();
    const reply = new Response(JSON.stringify(sample()));
    vi.spyOn(reply, 'json').mockImplementation(async () => {
      decoded.abort();
      return sample();
    });
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => reply),
    );
    await expect(getIncidentMonitor('fixture', decoded.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
  });
});
