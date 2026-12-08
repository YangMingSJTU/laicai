import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { parseMonitorSnapshot, type MonitorSnapshotV3 } from './monitor-contract';
import { clockSkewFixture } from './monitor-clock-skew.test-support';
import { sampledMonitorFixture } from './monitor-sampling.test-support';
import { monitorDemo } from './monitor-demo';
import { useMonitor } from './use-monitor';
import { usePublicMonitor } from '../public-monitor/use-public-monitor';
import { publicMonitorConfig } from '../public-monitor/config';
import { PublicMonitor } from '../public-monitor/PublicMonitor';
import { MonitorWorkspace } from './MonitorWorkspace';

const config = publicMonitorConfig({
  VITE_LAICAI_PUBLIC_API_ORIGIN: 'https://test-monitor.tailfixture.ts.net',
  VITE_LAICAI_PUBLIC_API_HOST: 'test-monitor.tailfixture.ts.net',
  VITE_LAICAI_PUBLIC_BASE_PATH: '/laicai/',
});
const json = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), {
    status,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
function failed(value: MonitorSnapshotV3) {
  value.availability = 'unavailable';
  value.quote_status = 'unavailable';
  value.last_error_code = 'INTRADAY_SOURCE_CLOCK_INVALID';
  value.fresh_until = null;
  value.instruments.forEach((row) => {
    row.availability = 'unavailable';
    row.last_price = null;
    row.previous_close = null;
    row.reason = 'INTRADAY_UNAVAILABLE';
  });
  value.alerts.forEach((row) => {
    row.active = false;
  });
  return value;
}

describe('v3 original clock and independent history admission', () => {
  it('admits inclusive 60 seconds without moving clocks or extending 180/330 deadlines', () => {
    for (const ahead of [4400, 60_000]) {
      const value = clockSkewFixture(Date.now(), 0, ahead);
      const original = JSON.stringify(value);
      expect(parseMonitorSnapshot(value)).toEqual(value);
      expect(JSON.stringify(value)).toBe(original);
      expect(
        Date.parse(value.instruments[0].fresh_until) - Date.parse(value.instruments[0].received_at),
      ).toBe(180_000);
      expect(
        Date.parse(value.alerts[0].valid_until) - Date.parse(value.alerts[0].triggered_at),
      ).toBe(180_000);
    }
  });
  it('rejects beyond 60s, false policies and extended candidate or quote lifetimes', () => {
    expect(() => parseMonitorSnapshot(clockSkewFixture(Date.now(), 0, 60_001))).toThrow();
    const bad: MonitorSnapshotV3[] = [];
    let value = clockSkewFixture();
    value.instruments[0].clock_policy = 'strict-source-clock/v1';
    bad.push(value);
    value = clockSkewFixture();
    value.alerts[0].time_policy = 'five-minute-snapshot/v1';
    bad.push(value);
    value = clockSkewFixture();
    value.alerts[0].valid_until = new Date(
      Date.parse(value.alerts[0].quote_at) + 180_000,
    ).toISOString();
    bad.push(value);
    value = clockSkewFixture();
    value.instruments[0].fresh_until = new Date(
      Date.parse(value.instruments[0].quote_at) + 180_000,
    ).toISOString();
    bad.push(value);
    value = clockSkewFixture();
    value.snapshot_expires_at = new Date(
      Date.parse(value.last_success_at!) + 331_000,
    ).toISOString();
    bad.push(value);
    for (const item of bad) expect(() => parseMonitorSnapshot(item)).toThrow();
  });
  it('keeps v1/v2 strict and admits old strict-clock facts projected in v3', () => {
    for (const value of [monitorDemo(), sampledMonitorFixture()]) {
      value.instruments[0].quote_at = new Date(
        Date.parse(value.instruments[0].received_at) + 1,
      ).toISOString();
      expect(() => parseMonitorSnapshot(value)).toThrow();
    }
    const original = sampledMonitorFixture();
    const legacy: MonitorSnapshotV3 = {
      ...original,
      contract: 'intraday-monitor/v3',
      time_policy: 'five-minute-snapshot-skew60/v1',
      max_future_skew_seconds: 60,
      instruments: original.instruments.map((row) => ({
        ...row,
        clock_policy: 'strict-source-clock/v1',
        last_known_quote: null,
      })),
    };
    expect(parseMonitorSnapshot(legacy)).toEqual(legacy);
  });
  it('does not bind a future-source-clock event to a rule updated after its original receipt', () => {
    const now = Date.now();
    const value = clockSkewFixture(now);
    value.checked_at = new Date(now + 2_000).toISOString();
    value.rules[0].updated_at = new Date(now + 1_000).toISOString();
    expect(() => parseMonitorSnapshot(value)).toThrow();
  });
  it('admits only original same-source history, rejecting denied, invalid or forged data', () => {
    expect(parseMonitorSnapshot(failed(clockSkewFixture()))).toBeTruthy();
    for (const reason of ['INTRADAY_SOURCE_DENIED', 'INTRADAY_SOURCE_INVALID']) {
      const value = failed(clockSkewFixture());
      value.last_error_code = reason;
      expect(() => parseMonitorSnapshot(value)).toThrow();
      value.instruments.forEach((row) => (row.last_known_quote = null));
      expect(parseMonitorSnapshot(value)).toBeTruthy();
    }
    const value = failed(clockSkewFixture());
    value.instruments[0].last_known_quote!.source_id = 'OTHER';
    expect(() => parseMonitorSnapshot(value)).toThrow();
    const extended = failed(clockSkewFixture());
    extended.instruments[0].last_known_quote!.snapshot_expires_at = new Date(
      Date.parse(extended.instruments[0].received_at) + 331_000,
    ).toISOString();
    expect(() => parseMonitorSnapshot(extended)).toThrow();
  });
});

function LocalProbe() {
  const read = useMonitor('real');
  return (
    <output>{read.error ? 'failed' : (read.response?.instruments[0]?.last_price ?? 'none')}</output>
  );
}
function PublicProbe() {
  const read = usePublicMonitor(config);
  return (
    <output>{read.error ? 'failed' : (read.response?.instruments[0]?.last_price ?? 'none')}</output>
  );
}
for (const [surface, Probe] of [
  ['local', LocalProbe],
  ['public', PublicProbe],
] as const) {
  it(surface + ' reads once at the snapshot deadline before the next regular poll', async () => {
    vi.useFakeTimers();
    const initial = clockSkewFixture(Date.now(), 329_500);
    const replacement = clockSkewFixture(Date.now() + 501);
    replacement.instruments[0].last_price = '5.012';
    replacement.instruments[0].last_known_quote!.price = '5.012';
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(json(initial))
      .mockResolvedValueOnce(json(replacement));
    vi.stubGlobal('fetch', fetcher);
    render(<Probe />);
    await act(async () => {});
    expect(fetcher).toHaveBeenCalledTimes(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(501);
    });
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(screen.getByText('5.012')).toBeVisible();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
  it(
    surface +
      ' does not loop on an unchanged expired snapshot or repeat after a failed expiry read',
    async () => {
      vi.useFakeTimers();
      const value = clockSkewFixture(Date.now(), 329_500);
      const fetcher = vi.fn(async () => json(value));
      vi.stubGlobal('fetch', fetcher);
      render(<Probe />);
      await act(async () => {});
      await act(async () => {
        await vi.advanceTimersByTimeAsync(20_000);
      });
      expect(fetcher).toHaveBeenCalledTimes(2);
    },
  );
  it(surface + ' bounds the one expiry read at ten seconds and cancels its signal', async () => {
    vi.useFakeTimers();
    let signal: AbortSignal | undefined;
    const fetcher = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(json(clockSkewFixture(Date.now(), 329_500)))
      .mockImplementationOnce((_input, init) => {
        signal = init?.signal ?? undefined;
        return new Promise(() => {});
      });
    vi.stubGlobal('fetch', fetcher);
    render(<Probe />);
    await act(async () => {});
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_501);
    });
    expect(signal?.aborted).toBe(true);
    expect(screen.getByText('failed')).toBeVisible();
    expect(fetcher).toHaveBeenCalledTimes(2);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
  it(surface + ' has no global cancellation when another reader unmounts', async () => {
    vi.useFakeTimers();
    const value = clockSkewFixture(Date.now(), 329_500);
    const signals: AbortSignal[] = [];
    const fetcher = vi.fn<typeof fetch>(async (_input, init) => {
      signals.push(init!.signal!);
      return json(value);
    });
    vi.stubGlobal('fetch', fetcher);
    const view = render(
      <>
        <Probe key="first" />
        <Probe key="second" />
      </>,
    );
    await act(async () => {});
    expect(fetcher).toHaveBeenCalledTimes(2);
    view.rerender(<Probe key="second" />);
    expect(signals[1].aborted).toBe(false);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(501);
    });
    expect(fetcher).toHaveBeenCalledTimes(3);
  });
}

for (const surface of ['local', 'public'] as const) {
  it(
    surface +
      ' labels server-admitted history without current change/candidates and clears it after HTTP403',
    async () => {
      const fetcher = vi.fn(async () => json(failed(clockSkewFixture())));
      vi.stubGlobal('fetch', fetcher);
      const view = render(
        surface === 'local' ? (
          <MonitorWorkspace mode="real" onBrowseMarket={vi.fn()} />
        ) : (
          <PublicMonitor config={config} />
        ),
      );
      await screen.findByText('4.012');
      expect(screen.getAllByText('历史报价 · 当前未更新')).toHaveLength(2);
      expect(view.container.querySelectorAll('[data-history-quote="true"]')).toHaveLength(2);
      expect(view.container.querySelector('[data-active="true"]')).toBeNull();
      expect(screen.queryByText('+0.65%')).not.toBeInTheDocument();
      fetcher.mockResolvedValueOnce(json({ detail: 'forbidden' }, 403));
      await act(async () => {
        fireEvent.click(
          screen.getByRole('button', { name: surface === 'local' ? '刷新监控' : '更新页面' }),
        );
      });
      expect(screen.queryByText('4.012')).not.toBeInTheDocument();
      expect(view.container.querySelector('[data-history-quote="true"]')).toBeNull();
    },
  );
}
