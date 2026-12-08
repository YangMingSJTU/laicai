import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { parseMonitorSnapshot, type MonitorSnapshotV2 } from './monitor-contract';
import { monitorDemo } from './monitor-demo';
import { sampledMonitorFixture } from './monitor-sampling.test-support';
import { MonitorWorkspace } from './MonitorWorkspace';
import { PublicMonitor } from '../public-monitor/PublicMonitor';
import { publicMonitorConfig } from '../public-monitor/config';

const json = (body: unknown) =>
  new Response(JSON.stringify(body), {
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
const config = publicMonitorConfig({
  VITE_LAICAI_PUBLIC_API_ORIGIN: 'https://test-monitor.tailfixture.ts.net',
  VITE_LAICAI_PUBLIC_API_HOST: 'test-monitor.tailfixture.ts.net',
  VITE_LAICAI_PUBLIC_BASE_PATH: '/laicai/',
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('closed five-minute snapshot contract', () => {
  it('keeps the original source/receipt clocks and separates readable snapshots from expired candidates', () => {
    const value = sampledMonitorFixture(Date.now(), 240_000);
    expect(parseMonitorSnapshot(value)).toBe(value);
    expect(value.instruments[0].last_price).toBe('4.012');
    expect(Date.parse(value.fresh_until!)).toBeLessThan(Date.parse(value.checked_at));
    expect(value.alerts[0].active).toBe(false);
    const clocks = {
      quote: value.instruments[0].quote_at,
      received: value.instruments[0].received_at,
      last: value.last_success_at,
      expiry: value.snapshot_expires_at,
    };
    value.checked_at = new Date(Date.parse(value.checked_at) + 60_000).toISOString();
    expect(parseMonitorSnapshot(value)).toBe(value);
    expect({
      quote: value.instruments[0].quote_at,
      received: value.instruments[0].received_at,
      last: value.last_success_at,
      expiry: value.snapshot_expires_at,
    }).toEqual(clocks);
    value.checked_at = new Date(Date.parse(value.checked_at) + 31_000).toISOString();
    expect(() => parseMonitorSnapshot(value)).toThrow('INVALID_RESPONSE');
  });
  it('admits overdue/failed snapshots only without prices or current candidates', () => {
    expect(parseMonitorSnapshot(sampledMonitorFixture(Date.now(), 340_000))).toBeTruthy();
    const failed = sampledMonitorFixture();
    failed.availability = 'unavailable';
    failed.quote_status = 'unavailable';
    failed.fresh_until = null;
    failed.alerts.forEach((alert) => {
      alert.active = false;
    });
    failed.instruments.forEach((item) => {
      item.availability = 'unavailable';
      item.last_price = null;
      item.previous_close = null;
    });
    expect(parseMonitorSnapshot(failed)).toBe(failed);
    failed.alerts[0].active = true;
    expect(() => parseMonitorSnapshot(failed)).toThrow('INVALID_RESPONSE');
  });
  it('admits the original receipt deadline after a repeated quote advances the successful check', () => {
    const value = sampledMonitorFixture(Date.UTC(2026, 10, 24, 2, 5, 31), 331_000);
    value.last_success_at = new Date(Date.parse(value.last_success_at!) + 60_000).toISOString();
    value.next_expected_check_at = new Date(
      Date.parse(value.last_success_at) + 300_000,
    ).toISOString();
    const original = JSON.stringify(value);
    expect(parseMonitorSnapshot(value)).toBe(value);
    value.checked_at = value.snapshot_expires_at!;
    expect(parseMonitorSnapshot(value)).toBe(value);
    value.checked_at = JSON.parse(original).checked_at;
    expect(JSON.stringify(value)).toBe(original);
  });
  it('rejects premature overdue states and does not revive expired prices or candidates', () => {
    const original = sampledMonitorFixture(Date.UTC(2026, 10, 24, 2, 5, 31), 331_000);
    original.last_success_at = new Date(
      Date.parse(original.last_success_at!) + 60_000,
    ).toISOString();
    original.next_expected_check_at = new Date(
      Date.parse(original.last_success_at) + 300_000,
    ).toISOString();
    const edits: ((value: MonitorSnapshotV2) => void)[] = [
      (value) => {
        value.checked_at = new Date(Date.parse(value.snapshot_expires_at!) - 1).toISOString();
      },
      (value) => {
        value.snapshot_expires_at = null;
      },
      (value) => {
        value.instruments[0].last_price = '4.012';
      },
      (value) => {
        value.alerts[0].active = true;
      },
    ];
    for (const edit of edits) {
      const value = structuredClone(original);
      edit(value);
      expect(() => parseMonitorSnapshot(value)).toThrow('INVALID_RESPONSE');
    }
  });
  it('does not extend or relabel the original minute contract', () => {
    const legacy = monitorDemo();
    expect(parseMonitorSnapshot(legacy)).toBe(legacy);
    expect(() => parseMonitorSnapshot({ ...legacy, collection_interval_seconds: 300 })).toThrow(
      'INVALID_RESPONSE',
    );
    legacy.instruments[0].fresh_until = new Date(
      Date.parse(legacy.instruments[0].quote_at) + 300_000,
    ).toISOString();
    expect(() => parseMonitorSnapshot(legacy)).toThrow('INVALID_RESPONSE');
  });
  it('rejects forged sampling plans, moved clocks, extended lifetimes and stale active alerts', () => {
    const edits: ((value: MonitorSnapshotV2) => void)[] = [
      (value) => {
        Object.assign(value, { collection_interval_seconds: 60 });
      },
      (value) => {
        Object.assign(value, { time_policy: 'minute-monitor/v1' });
      },
      (value) => {
        Object.assign(value.instruments[0], { availability: 'ready' });
      },
      (value) => {
        value.next_expected_check_at = value.last_success_at;
      },
      (value) => {
        value.snapshot_expires_at = new Date(
          Date.parse(value.last_success_at!) + 331_000,
        ).toISOString();
      },
      (value) => {
        value.instruments[0].snapshot_expires_at = new Date(
          Date.parse(value.last_success_at!) + 331_000,
        ).toISOString();
      },
      (value) => {
        value.instruments[0].quote_at = new Date(
          Date.parse(value.checked_at) + 1_000,
        ).toISOString();
      },
      (value) => {
        Object.assign(value.alerts[0], { time_policy: 'five-minute-bars/v1' });
      },
      (value) => {
        value.last_success_at = new Date(Date.parse(value.checked_at) + 1_000).toISOString();
      },
    ];
    for (const edit of edits) {
      const value = sampledMonitorFixture();
      edit(value);
      expect(() => parseMonitorSnapshot(value)).toThrow('INVALID_RESPONSE');
    }
    const old = sampledMonitorFixture(Date.now(), 240_000);
    old.alerts[0].active = true;
    expect(() => parseMonitorSnapshot(old)).toThrow('INVALID_RESPONSE');
  });
});

for (const publicRead of [false, true]) {
  it(`${publicRead ? 'public' : 'local'} keeps snapshots between five-minute samples, expires candidates separately and withdraws at the original fixed deadline`, async () => {
    vi.useFakeTimers();
    const start = Date.now();
    const original = sampledMonitorFixture(start);
    const fetcher = vi.fn(async () => {
      const value = structuredClone(original);
      value.checked_at = new Date(Date.now()).toISOString();
      if (Date.now() >= start + 175_000) value.alerts[0].active = false;
      return json(value);
    });
    vi.stubGlobal('fetch', fetcher);
    render(
      publicRead ? (
        <PublicMonitor config={config} />
      ) : (
        <MonitorWorkspace mode="real" onBrowseMarket={vi.fn()} />
      ),
    );
    await act(async () => {});
    expect(screen.getByText('4.012')).toBeInTheDocument();
    expect(screen.getAllByText(/每5分钟检查最新价格/).length).toBeGreaterThan(0);
    if (publicRead) fireEvent.click(screen.getByRole('button', { name: /数据详情/ }));
    expect(
      screen.getByText(publicRead ? '上次成功采集 · 上海' : '上次采集 · 上海'),
    ).toBeInTheDocument();
    expect(screen.getByText('预计下轮 · 上海')).toBeInTheDocument();
    expect(screen.getByText(/本次检查发现越过/)).toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(240_000);
    });
    expect(screen.getByText('4.012')).toBeInTheDocument();
    expect(screen.getAllByText('截至上次采集').length).toBeGreaterThan(0);
    if (publicRead)
      expect(screen.queryByText(/本次检查候选仍在原有效期内/)).not.toBeInTheDocument();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: publicRead ? '更新页面' : '刷新监控' }));
    });
    expect(screen.getByText('4.012')).toBeInTheDocument();
    const before = fetcher.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(90_001);
    });
    expect(screen.queryByText('4.012')).not.toBeInTheDocument();
    // The original 60s poll plus one bounded read at the original 330s expiry.
    expect(fetcher.mock.calls.length - before).toBe(2);
  });
}
