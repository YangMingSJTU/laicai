import { afterEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '../market/api.test-support';
import { getBacktestReport, getBacktestRuns, getDatasets, type DatasetBasis } from './backtest-api';
import { createBacktestTestService } from './backtest.test-support';
import { exportReleaseReport } from './release-report-export-api';
import { releaseReportExportFixture } from './release-report-export.test-support';

afterEach(() => vi.unstubAllGlobals());
function basisFixture(): DatasetBasis {
  return {
    label: '合成 HTTP 响应 · 冻结依据',
    price_basis: 'unadjusted',
    bar_count: 25,
    captured_from: '2026-10-11T08:00:00.123456Z',
    captured_through: '2026-10-11T08:00:00.124456+00:00',
    unknown_publication_count: 25,
    source_refs: ['https://www.baostock.com/mainContent?file=api.html', 'docs/source-review.md'],
    execution_model: 'daily_open_proxy',
  };
}
describe('historical report identity and financial boundary', () => {
  it('loads only the frozen report identity and interval supplied by a run', async () => {
    const service = createBacktestTestService();
    vi.stubGlobal('fetch', service.fetch);
    expect((await getDatasets(service.dataset.instrument_id)).items).toHaveLength(1);
    expect((await getBacktestReport(service.run)).id).toBe(service.run.report_id);
  });
  it('rejects wrong interval, mode, currency, numeric returns and raw execution bars', async () => {
    const service = createBacktestTestService();
    for (const change of [
      (v: typeof service.report) => {
        v.result.manifest.input.end_at = '2026-08-26T15:00:00Z';
      },
      (v: typeof service.report) => {
        v.data_mode = 'real';
      },
      (v: typeof service.report) => {
        v.result.manifest.input.currency = 'USD';
      },
      (v: typeof service.report) => {
        v.result.manifest.input.instrument_id = 'TEST:FOREIGN';
      },
      (v: typeof service.report) => {
        Object.assign(v.result.strategy_metrics, { interval_return: 0.12 });
      },
      (v: typeof service.report) => {
        v.result.manifest.input.bars = [];
      },
    ]) {
      const value = structuredClone(service.report);
      change(value);
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(value)));
      await expect(getBacktestReport(service.run)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    }
  });
  it.each(['100001', '100000.000000000000001'])(
    'rejects report cash %s that differs from the frozen run, without float rounding',
    async (cash) => {
      const service = createBacktestTestService();
      service.report.result.manifest.input.initial_cash = cash;
      vi.stubGlobal('fetch', service.fetch);
      await expect(getBacktestReport(service.run)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    },
  );
  it.each(['100000.00', '0100000.0000'])(
    'accepts the same frozen cash with an equivalent decimal representation %s',
    async (cash) => {
      const service = createBacktestTestService();
      service.report.result.manifest.input.initial_cash = cash;
      vi.stubGlobal('fetch', service.fetch);
      expect((await getBacktestReport(service.run)).id).toBe(service.report.id);
    },
  );
  it('requires dataset and task enums to be actual strings', async () => {
    const service = createBacktestTestService();
    for (const value of [['assume_after_close'], { value: 'assume_after_close' }, 0, null]) {
      const dataset = { ...service.dataset, availability_policy: value };
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ items: [dataset] })));
      await expect(getDatasets(service.dataset.instrument_id)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    }
    for (const value of [['succeeded'], { value: 'succeeded' }, 0, null]) {
      const run = { ...service.run, status: value };
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ items: [run] })));
      await expect(getBacktestRuns(service.run.release_id, 20)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    }
  });
  it('rejects coerced report status, research quality, policy and trade-side enums', async () => {
    const service = createBacktestTestService();
    for (const change of [
      (v: typeof service.report) => Object.assign(v.result, { status: ['completed'] }),
      (v: typeof service.report) => Object.assign(v.result, { research_quality: ['limited'] }),
      (v: typeof service.report) =>
        Object.assign(v.result.manifest.input, { availability_policy: ['assume_after_close'] }),
      (v: typeof service.report) =>
        Object.assign(v.result.manifest.input, { availability_policy: 'unknown' }),
      (v: typeof service.report) => Object.assign(v.result.strategy_trades[0], { side: ['buy'] }),
    ]) {
      const value = structuredClone(service.report);
      change(value);
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(value)));
      await expect(getBacktestReport(service.run)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    }
  });
  it.each([
    '2026-08-01',
    '2026-08-01T00:00:00',
    '2026-08-01 00:00:00Z',
    '2026-08-01T08:00:00+08:00',
    '2026-02-30T00:00:00Z',
    '2026-08-01T24:00:00Z',
    '2026-08-01T00:00:00.1234567Z',
  ])('rejects a non-contract UTC timestamp %s in dataset, task and report reads', async (stamp) => {
    const service = createBacktestTestService();
    const dataset = { ...service.dataset, start_at: stamp };
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ items: [dataset] })));
    await expect(getDatasets(service.dataset.instrument_id)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
    const run = { ...service.run, updated_at: stamp };
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ items: [run] })));
    await expect(getBacktestRuns(service.run.release_id, 20)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
    const report = { ...service.report, created_at: stamp };
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(report)));
    await expect(getBacktestReport(service.run)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it('also rejects ambiguous nested coverage and report evidence timestamps', async () => {
    const service = createBacktestTestService();
    service.dataset.corporate_action_coverage.ends_at = '2026-08-25';
    vi.stubGlobal('fetch', service.fetch);
    await expect(getDatasets(service.dataset.instrument_id)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
    for (const change of [
      (v: typeof service.report) => {
        v.result.strategy_metrics.as_of = '2026-08-25';
      },
      (v: typeof service.report) => {
        v.result.series[0].known_at = '2026-08-01T00:00:00';
      },
      (v: typeof service.report) => {
        v.result.series[0].strategy.as_of = '2026-08-01T00:00:00';
      },
      (v: typeof service.report) => {
        v.result.strategy_trades[0].confirmed_at = '2026-08-01';
      },
      (v: typeof service.report) => {
        v.result.strategy_account.events[0].booked_at = '2026-08-01';
      },
    ]) {
      const value = structuredClone(service.report);
      change(value);
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(value)));
      await expect(getBacktestReport(service.run)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    }
  });
  it.each(['2026-09-16T10:00:01Z', '2026-09-16T10:00:01.123456+00:00'])(
    'keeps the existing UTC response contract including microseconds %s',
    async (stamp) => {
      const service = createBacktestTestService();
      service.report.created_at = stamp;
      vi.stubGlobal('fetch', service.fetch);
      expect((await getBacktestReport(service.run)).created_at).toBe(stamp);
    },
  );
  it('rejects missing frozen assumptions rather than inventing execution values', async () => {
    const service = createBacktestTestService();
    for (const change of [
      (v: typeof service.dataset) => {
        Object.assign(v, { decision_delay_minutes: undefined });
      },
      (v: typeof service.dataset) => {
        v.rules.slippage_bps = 0;
      },
      (v: typeof service.dataset) => {
        v.corporate_action_coverage.ends_at = 'unknown';
      },
    ]) {
      const value = structuredClone(service.dataset);
      change(value);
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ items: [value] })));
      await expect(getDatasets(service.dataset.instrument_id)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    }
  });
  it.each([undefined, null, '1000000', '1000000.00'])(
    'keeps an optional whole-lot order limit %s readable in datasets and reports',
    async (quantity) => {
      const service = createBacktestTestService();
      if (quantity !== undefined) service.dataset.rules.max_order_quantity = quantity;
      vi.stubGlobal('fetch', service.fetch);
      expect((await getDatasets(service.dataset.instrument_id)).items).toHaveLength(1);
      expect((await getBacktestReport(service.run)).id).toBe(service.report.id);
    },
  );
  it.each(['0', '-100', '100.01', '1000000.00000000000001', 'NaN', 'Infinity', 1000000, []])(
    'rejects a nonpositive, nondecimal or partial-lot order limit %s',
    async (quantity) => {
      const service = createBacktestTestService();
      Object.assign(service.dataset.rules, { max_order_quantity: quantity });
      vi.stubGlobal('fetch', service.fetch);
      await expect(getDatasets(service.dataset.instrument_id)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
      await expect(getBacktestReport(service.run)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    },
  );
  it('checks fractional lot multiples exactly rather than with a floating remainder', async () => {
    const service = createBacktestTestService();
    service.dataset.rules.lot_size = '0.1';
    service.dataset.rules.max_order_quantity = '0.3';
    vi.stubGlobal('fetch', service.fetch);
    expect((await getDatasets(service.dataset.instrument_id)).items).toHaveLength(1);
    expect((await getBacktestReport(service.run)).id).toBe(service.report.id);
  });
  it('reads frozen receipt provenance without treating recent receipt as historical publication', async () => {
    const service = createBacktestTestService();
    service.dataset.basis = basisFixture();
    service.report.dataset_basis = basisFixture();
    vi.stubGlobal('fetch', service.fetch);
    expect((await getDatasets(service.dataset.instrument_id)).items[0].basis).toEqual(
      basisFixture(),
    );
    expect((await getBacktestReport(service.run)).dataset_basis).toEqual(basisFixture());
  });
  it('keeps absent or null historical provenance unknown instead of manufacturing a basis', async () => {
    const service = createBacktestTestService();
    service.dataset.basis = null;
    service.report.dataset_basis = null;
    vi.stubGlobal('fetch', service.fetch);
    expect((await getDatasets(service.dataset.instrument_id)).items[0].basis).toBeNull();
    expect((await getBacktestReport(service.run)).dataset_basis).toBeNull();
  });
  it('accepts an explicitly empty basis only with null receipts and zero unknown publications', async () => {
    const service = createBacktestTestService();
    service.dataset.basis = {
      ...basisFixture(),
      bar_count: 0,
      captured_from: null,
      captured_through: null,
      unknown_publication_count: 0,
      source_refs: [],
    };
    vi.stubGlobal('fetch', service.fetch);
    expect((await getDatasets(service.dataset.instrument_id)).items[0].basis?.bar_count).toBe(0);
  });
  it.each([
    { label: '   ' },
    { price_basis: 'adjusted' },
    { price_basis: ['unadjusted'] },
    { execution_model: ['daily_open_proxy'] },
    { bar_count: -1 },
    { bar_count: 1.5 },
    { unknown_publication_count: 26 },
    { unknown_publication_count: -1 },
    { captured_from: null },
    { captured_through: null },
    { captured_from: '2026-10-11' },
    { captured_from: '2026-10-11T08:00:00.124457Z' },
    { bar_count: 0, unknown_publication_count: 0 },
    { source_refs: ['javascript:alert(1)'] },
    { source_refs: ['http://www.baostock.com/'] },
    { source_refs: ['https://user:password@example.com/'] },
    { source_refs: ['docs/../private.md'] },
    { source_refs: ['docs\\source-review.md'] },
    { source_refs: [''] },
    { source_refs: [42] },
    { bars: [] },
  ])('rejects malformed or unsafe optional provenance %j', async (change) => {
    const service = createBacktestTestService();
    const basis = { ...basisFixture(), ...change };
    Object.assign(service.dataset, { basis });
    Object.assign(service.report, { dataset_basis: basis });
    vi.stubGlobal('fetch', service.fetch);
    await expect(getDatasets(service.dataset.instrument_id)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
    await expect(getBacktestReport(service.run)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it('rejects a frozen report basis with a different bar count from its input manifest', async () => {
    const service = createBacktestTestService();
    service.report.dataset_basis = {
      ...basisFixture(),
      bar_count: 24,
      unknown_publication_count: 24,
    };
    vi.stubGlobal('fetch', service.fetch);
    await expect(getBacktestReport(service.run)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it('keeps an export permission denial explicit without manufacturing a download', async () => {
    const value = releaseReportExportFixture();
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValue(jsonResponse({ detail: { code: 'DERIVED_EXPORT_NOT_ALLOWED' } }, 403)),
    );
    await expect(
      exportReleaseReport(value.release, value.reference, value.report, 'json'),
    ).rejects.toMatchObject({
      code: 'FORBIDDEN',
      status: 403,
    });
  });
});
