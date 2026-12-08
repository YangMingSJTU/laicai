import { afterEach, describe, expect, it, vi } from 'vitest';
import { bindReleaseBacktestReport, getReleaseBacktestReport } from './release-backtest-report';
import { releaseBacktestFixture } from './release-backtest.test-support';
import { directoryResponse } from './release-directory.test-support';

afterEach(() => vi.unstubAllGlobals());
describe('fixed release to original run and report binding', () => {
  it('does not issue HTTP when already cancelled', async () => {
    const { release, run } = releaseBacktestFixture();
    const controller = new AbortController();
    controller.abort();
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    await expect(getReleaseBacktestReport(release, run, controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
    expect(fetch).not.toHaveBeenCalled();
  });
  it('preserves body-read cancellation instead of classifying it as invalid DTO', async () => {
    const { release, run } = releaseBacktestFixture();
    const controller = new AbortController();
    let reject!: (error: unknown) => void;
    const body = new Promise<never>((_, no) => {
      reject = no;
    });
    const response = directoryResponse({});
    const read = vi.fn(() => body);
    Object.defineProperty(response, 'json', { value: read });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
    const result = getReleaseBacktestReport(release, run, controller.signal);
    await vi.waitFor(() => expect(read).toHaveBeenCalledOnce());
    controller.abort();
    reject(new DOMException('Body cancelled', 'AbortError'));
    await expect(result).rejects.toMatchObject({ name: 'AbortError' });
  });
  it('still rejects an invalid body when no cancellation occurred', async () => {
    const { release, run } = releaseBacktestFixture();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('not-json')));
    await expect(getReleaseBacktestReport(release, run)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it('reads the exact report and matches the frozen strategy, not the latest draft', async () => {
    const { release, run, report } = releaseBacktestFixture();
    const fetch = vi.fn().mockResolvedValue(directoryResponse(report));
    vi.stubGlobal('fetch', fetch);
    expect(await getReleaseBacktestReport(release, run)).toEqual(report);
    expect(fetch).toHaveBeenCalledOnce();
    expect(String(fetch.mock.calls[0][0])).toBe(`/api/v1/backtests/reports/${run.report_id}`);
  });
  it.each([
    'release_id',
    'algorithm_id',
    'code_hash',
    'minimum_history',
    'max_position_weight',
    'min_cash_weight',
    'parameters',
  ])('rejects another frozen strategy %s', (field) => {
    const { release, run, report } = releaseBacktestFixture();
    const strategy = report.result.manifest.input.strategy as Record<string, unknown>;
    strategy[field] =
      field === 'minimum_history'
        ? 21
        : field === 'parameters'
          ? [
              ['slow_period', 21],
              ['fast_period', 5],
            ]
          : 'another';
    expect(() => bindReleaseBacktestReport(report, release, run)).toThrow('INVALID_RESPONSE');
  });
  it.each(['missing strategy', 'duplicate parameter', 'wrong delay', 'wrong input instrument'])(
    'does not substitute a different configuration: %s',
    (caseName) => {
      const { release, run, report } = releaseBacktestFixture();
      const input = report.result.manifest.input;
      if (caseName === 'missing strategy') delete input.strategy;
      else if (caseName === 'wrong delay') input.decision_delay_minutes = 60;
      else if (caseName === 'wrong input instrument') input.instrument_id = 'TEST:OTHER';
      else
        (input.strategy as Record<string, unknown>).parameters = [
          ['fast_period', 5],
          ['fast_period', 5],
        ];
      expect(() => bindReleaseBacktestReport(report, release, run)).toThrow('INVALID_RESPONSE');
    },
  );
  it('matches reordered parameters and equivalent decimal spellings exactly', () => {
    const { release, run, report } = releaseBacktestFixture();
    const strategy = report.result.manifest.input.strategy as Record<string, unknown>;
    strategy.parameters = Object.entries(release.config.parameters).reverse();
    strategy.max_position_weight = '00.9000';
    strategy.min_cash_weight = '0.10000';
    expect(bindReleaseBacktestReport(report, release, run)).toBe(report);
  });
  it.each(['release', 'instrument', 'scope', 'no report'])(
    'rejects an unbound run before issuing HTTP: %s',
    async (caseName) => {
      const { release, run } = releaseBacktestFixture();
      if (caseName === 'release') run.release_id = '20000000-0000-4000-8000-000000000002';
      else if (caseName === 'instrument') run.instrument_id = 'TEST:OTHER';
      else if (caseName === 'scope') run.data_mode = 'real';
      else run.report_id = null;
      const fetch = vi.fn();
      vi.stubGlobal('fetch', fetch);
      await expect(getReleaseBacktestReport(release, run)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
      expect(fetch).not.toHaveBeenCalled();
    },
  );
  it('retains the caller abort rather than admitting a late successful report', async () => {
    const { release, run, report } = releaseBacktestFixture();
    const controller = new AbortController();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        controller.abort();
        return directoryResponse(report);
      }),
    );
    await expect(getReleaseBacktestReport(release, run, controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
  });
});
