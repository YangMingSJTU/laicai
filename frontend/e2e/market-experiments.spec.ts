import { expect, test, type Page } from '@playwright/test';
import { accountFixture } from '../src/execution/accounts.test-support';
import { comparisonRangeReport, comparisonReport } from '../src/execution/comparison.test-support';
import type { ComparisonRange, ComparisonReport } from '../src/execution/comparison-api';
import { decimalText } from '../src/execution/account-format';
import { returnText } from '../src/execution/comparison-format';
import { jsonResponse } from '../src/market/api.test-support';
import { createPublishedTestService, publishedFixture } from '../src/market/published.test-support';
import type {
  MarketExperimentChoice,
  MarketExperimentDirectory,
  MarketExperimentReports,
  MarketExperimentSummary,
} from '../src/market/market-experiment-api';
import { ALERT_COVERAGE } from '../src/platform/alerts-api';
import { testAttention } from '../src/platform/alerts.test-support';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { draftFixture, releaseFixture } from '../src/strategies/strategy.test-support';
import { captureComparisonViewport } from './comparison-screenshots';
import { scanFixture } from './scan-fixtures';

// Actual application + closed synthetic GET contracts. No backend connection,
// seed, background process, financial write, provider call or live-data claim.
const ORIGIN =
  process.env.LAICAI_EXPERIMENT_READING_E2E === '1'
    ? 'http://127.0.0.1:4174'
    : 'http://127.0.0.1:5173';
const INSTRUMENT = 'TEST:MARKET_EXPERIMENT';
const CHECKED = '2026-10-19T08:00:00.000001Z';
const ACCOUNT = '30000000-0000-4000-8000-000000000001';
const SECOND = '30000000-0000-4000-8000-000000000021';
const ARCHIVED = '30000000-0000-4000-8000-000000000022';
const RELEASE = '10000000-0000-4000-8000-000000000001';
const RELEASE_B = '10000000-0000-4000-8000-000000000002';
const CURRENT = 'a'.repeat(64);
const LATEST = 'b'.repeat(64);
const marketUrl = '/?page=market';
type Failure = null | 403 | 404 | 'invalid200';
const targetUrl = (accountId = ACCOUNT, releaseId = RELEASE, archived = false) => {
  const url = new URL(marketUrl, ORIGIN);
  for (const [key, value] of Object.entries({
    scope: 'fixture',
    instrument: INSTRUMENT,
    account: accountId,
    release: releaseId,
    archived: String(archived),
  }))
    url.searchParams.set(`market_experiment_${key}`, value);
  return url.pathname + url.search;
};

function fixtures() {
  const market = publishedFixture(INSTRUMENT, 'd'.repeat(64));
  const choices: MarketExperimentChoice[] = [];
  for (let index = 22; index >= 1; index--) {
    const id = `30000000-0000-4000-8000-${String(index).padStart(12, '0')}`;
    const account = accountFixture(id);
    choices.push({
      account_id: id,
      name:
        id === ACCOUNT
          ? '原发布 A · 所选组合实验'
          : id === SECOND
            ? '原发布 B · 独立美元实验'
            : id === ARCHIVED
              ? '原发布 A · 已归档实验'
              : `原发布 A · 独立实验 ${index}`,
      instrument_id: INSTRUMENT,
      scope: 'fixture',
      currency: id === SECOND ? 'USD' : 'CNY',
      created_at: account.created_at,
      archived: id === ARCHIVED,
      release_archived: false,
      release: {
        ...account.strategy_release,
        id:
          id === ACCOUNT
            ? RELEASE
            : id === SECOND
              ? RELEASE_B
              : `10000000-0000-4000-8000-${String(index + 100).padStart(12, '0')}`,
      },
    });
  }
  const release = releaseFixture(draftFixture());
  release.id = RELEASE;
  release.config.instrument_ids = [INSTRUMENT];
  release.config.name = choices.find((choice) => choice.account_id === ACCOUNT)!.name;
  release.strategy_version_id = `strategy:${release.draft_id}:v${release.version}`;
  release.instance.release_id = RELEASE;
  release.lifecycle.release_id = RELEASE;
  // The original release is exactly the account's frozen release, not a draft.
  for (const choice of choices.filter((choice) => choice.release.id === RELEASE)) {
    choice.release.published_at = release.published_at;
    choice.release.config_hash = release.config_hash;
    choice.release.code_hash = release.code_hash;
  }
  function fullReport(accountId: string, reportId = CURRENT) {
    const choice = choices.find((item) => item.account_id === accountId)!;
    const account = accountFixture(accountId);
    account.instrument_id = INSTRUMENT;
    account.currency = choice.currency;
    return comparisonReport(account, {
      reportId,
      kind: reportId === LATEST ? 'end_gap' : 'complete',
    });
  }
  return { market, choices, release, fullReport };
}

async function routes(page: Page) {
  const data = fixtures();
  const market = createPublishedTestService([data.market]);
  const calls: { path: string; method: string; params: [string, string][] }[] = [];
  const rejected: string[] = [],
    errors: string[] = [];
  const behavior = {
    summaryFailure: null as Failure,
    pending: false,
    emptyDirectory: false,
    corruptSecondPage: false,
    failMarket: false,
    heldAccount: null as string | null,
    heldStarted: false,
    heldFinished: false,
    releaseHeld: () => {},
  };
  const marketPaths = new Set([
    '/api/v1/market-categories',
    '/api/v1/instruments',
    '/api/v1/watchlist',
    '/api/v1/research/collection-status',
    '/api/v1/research/runs',
    ...['overview', 'bars', 'profile', 'distributions', 'observations'].map(
      (suffix) => `/api/v1/instruments/${INSTRUMENT}/${suffix}`,
    ),
  ]);
  page.on('pageerror', (error) => errors.push(error.message));
  await page.addInitScript(() => sessionStorage.setItem('laicai.mode', JSON.stringify('real')));
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    const path = decodeURIComponent(url.pathname);
    const api = path === '/api' || path.startsWith('/api/');
    if (!api && url.origin === ORIGIN && request.method() === 'GET') {
      await route.continue();
      return;
    }
    if (url.origin !== ORIGIN || request.method() !== 'GET' || !api) {
      rejected.push(`${request.method()} ${path}`);
      await route.abort('blockedbyclient');
      return;
    }
    calls.push({ path, method: request.method(), params: [...url.searchParams] });
    let response: Response;
    if (path === '/api/v1/system/incident-monitor' || path === '/api/v1/system/scans') {
      expect([...url.searchParams.keys()]).toEqual(['scope']);
      const scope = url.searchParams.get('scope');
      expect(['real', 'fixture']).toContain(scope);
      response = jsonResponse(
        path.endsWith('/scans')
          ? scanFixture(scope as 'real' | 'fixture', CHECKED)
          : monitorFixture(scope as 'real' | 'fixture', CHECKED),
      );
    } else if (path === '/api/v1/system/alerts') {
      expect([...url.searchParams.keys()]).toEqual(['scope', 'status', 'limit']);
      const scope = url.searchParams.get('scope');
      expect(['real', 'fixture']).toContain(scope);
      expect(url.searchParams.get('status')).toBe('active');
      expect(url.searchParams.get('limit')).toBe('20');
      response = jsonResponse({
        scope,
        checked_at: CHECKED,
        coverage: [...ALERT_COVERAGE],
        counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
        attention: testAttention([]),
        filtered_count: 0,
        items: [],
        next_cursor: null,
      });
    } else if (path.startsWith('/api/v1/market-experiments')) {
      const suffix = path.slice('/api/v1/market-experiments'.length);
      const isDirectory = suffix === '';
      const isReports = /^\/[a-f0-9-]{36}\/reports$/.test(suffix);
      const isSummary = /^\/[a-f0-9-]{36}$/.test(suffix);
      const allowed = isDirectory
        ? ['instrument_id', 'scope', 'include_archived', 'limit', 'context', 'cursor']
        : isReports
          ? [
              'instrument_id',
              'scope',
              'include_archived',
              'release_id',
              'limit',
              'context',
              'cursor',
            ]
          : [
              'instrument_id',
              'scope',
              'include_archived',
              'release_id',
              'report_id',
              'start_at',
              'end_at',
            ];
      expect(isDirectory || isReports || isSummary).toBe(true);
      expect([...url.searchParams.keys()].every((key) => allowed.includes(key))).toBe(true);
      expect(
        [...url.searchParams.keys()].every((key) => url.searchParams.getAll(key).length === 1),
      ).toBe(true);
      expect(url.searchParams.get('instrument_id')).toBe(INSTRUMENT);
      expect(url.searchParams.get('scope')).toBe('fixture');
      const archived = url.searchParams.get('include_archived') === 'true';
      expect(['true', 'false']).toContain(url.searchParams.get('include_archived'));
      const context = isDirectory ? `directory-${archived}` : `reports-${suffix.split('/')[1]}`;
      if (url.searchParams.has('context')) expect(url.searchParams.get('context')).toBe(context);
      if (isDirectory) {
        expect(url.searchParams.get('limit')).toBe('20');
        const choices = behavior.emptyDirectory
          ? []
          : data.choices.filter((choice) => archived || !choice.archived);
        const offset = url.searchParams.has('cursor') ? 20 : 0;
        if (offset) expect(url.searchParams.get('cursor')).toBe('directory-next');
        const items = choices.slice(offset, offset + 20);
        if (offset && behavior.corruptSecondPage) items[0] = structuredClone(choices[0]);
        response = jsonResponse({
          contract: 'market-experiment-directory/v1',
          scope: 'fixture',
          instrument_id: INSTRUMENT,
          include_archived: archived,
          checked_at: CHECKED,
          simulation_enabled: false,
          items,
          total_count: choices.length,
          context,
          next_cursor: offset + 20 < choices.length ? 'directory-next' : null,
        } satisfies MarketExperimentDirectory);
      } else {
        const accountId = suffix.split('/')[1];
        const choice = data.choices.find((item) => item.account_id === accountId)!;
        expect(choice).toBeDefined();
        expect(url.searchParams.get('release_id')).toBe(choice.release.id);
        if (choice.archived) expect(archived).toBe(true);
        if (isReports) {
          expect(url.searchParams.get('limit')).toBe('20');
          const reports = [data.fullReport(accountId, LATEST), data.fullReport(accountId)];
          response = jsonResponse({
            contract: 'market-experiment-reports/v1',
            scope: 'fixture',
            instrument_id: INSTRUMENT,
            account_id: accountId,
            release_id: choice.release.id,
            pair_id: reports[0].pair_id,
            checked_at: CHECKED,
            items: reports.map(
              ({ report_id, start_at, end_at, known_at, published_at, status }) => ({
                report_id,
                start_at,
                end_at,
                known_at,
                published_at,
                status,
              }),
            ),
            total_count: reports.length,
            context,
            next_cursor: null,
          } satisfies MarketExperimentReports);
        } else {
          if (behavior.heldAccount === accountId) {
            behavior.heldStarted = true;
            await new Promise<void>((resolve) => {
              behavior.releaseHeld = resolve;
            });
          }
          const explicitId = url.searchParams.get('report_id');
          const full = data.fullReport(accountId, explicitId ?? CURRENT);
          let report: ComparisonReport | null = behavior.pending && !explicitId ? null : full;
          const start = url.searchParams.get('start_at'),
            end = url.searchParams.get('end_at');
          expect((start === null) === (end === null)).toBe(true);
          if (start !== null && end !== null) {
            expect(explicitId).not.toBeNull();
            report = comparisonRangeReport(full, { start_at: start, end_at: end });
          }
          const account = accountFixture(accountId);
          const value: MarketExperimentSummary = {
            contract: 'market-experiment-summary/v1',
            scope: 'fixture',
            instrument_id: INSTRUMENT,
            checked_at: CHECKED,
            account: {
              ...choice,
              initial_cash: account.initial_cash,
              binding_hash: account.binding_hash,
              revision: 3,
              state_hash: account.state_hash,
            },
            pair_id: full.pair_id,
            current_status: behavior.pending ? 'pending' : 'ready',
            current_report_id: behavior.pending ? null : CURRENT,
            report_selection: explicitId ? 'fixed' : 'current',
            report,
            max_drawdown: {
              basis: 'selected_report_points',
              strategy: report?.status === 'complete' ? '0' : null,
              benchmark: report?.status === 'complete' ? '0' : null,
              reasons: !report
                ? ['REPORT_UNAVAILABLE']
                : report.status === 'complete'
                  ? []
                  : ['REPORT_POINTS_INCOMPLETE'],
            },
            missing_reason: report ? null : 'COMPARISON_PENDING',
          };
          response = behavior.summaryFailure
            ? new Response('PRIVATE_REFUSAL_RESPONSE', {
                status: behavior.summaryFailure === 'invalid200' ? 200 : behavior.summaryFailure,
              })
            : jsonResponse(value);
        }
      }
    } else if (path === `/api/v1/strategies/releases/${RELEASE}`) {
      expect([...url.searchParams]).toEqual([]);
      response = jsonResponse(data.release);
    } else if (marketPaths.has(path)) {
      expect(
        [...url.searchParams.keys()].every((key) =>
          ['q', 'category_id', 'view_context', 'interval', 'limit'].includes(key),
        ),
      ).toBe(true);
      response =
        behavior.failMarket && path.endsWith('/overview')
          ? jsonResponse({ detail: { code: 'TEST_MARKET_UNAVAILABLE' } }, 503)
          : await market.fetch(request.url());
    } else {
      rejected.push(`${request.method()} ${path}`);
      await route.abort('blockedbyclient');
      return;
    }
    await route.fulfill({
      status: response.status,
      headers: Object.fromEntries(response.headers),
      body: Buffer.from(await response.arrayBuffer()),
    });
    if (behavior.heldStarted && !behavior.heldFinished && path.endsWith(`/${behavior.heldAccount}`))
      behavior.heldFinished = true;
  });
  return { data, behavior, calls, rejected, errors };
}
function clean(network: Awaited<ReturnType<typeof routes>>) {
  expect(network.rejected).toEqual([]);
  expect(network.errors).toEqual([]);
  expect(network.calls.every((call) => call.method === 'GET')).toBe(true);
  expect(
    network.calls.some((call) =>
      /\/simulations|\/drafts|\/templates|\/instances|\/backtests|\/predictions|\/export|\/resume|\/state|\/visibility|\/acknowledgements/.test(
        call.path,
      ),
    ),
  ).toBe(false);
}
const panel = (page: Page) => page.getByRole('region', { name: '所选实验摘要', exact: true });
async function chooseLast(page: Page) {
  const region = panel(page);
  await region.getByRole('button', { name: /^(选择实验|更换实验)$/ }).click();
  await expect(region.getByText('已载入 20 / 21 个可见实验')).toBeVisible();
  await region.getByRole('button', { name: '加载更多实验', exact: true }).click();
  await expect(region.getByText('已载入 21 / 21 个可见实验')).toBeVisible();
  await region.getByRole('button', { name: /原发布 A · 所选组合实验/ }).click();
  await expect(region.locator('.me-selected')).toHaveAttribute('data-account-id', ACCOUNT);
  return region;
}

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`GET-only explicit later-page experiment, same-report range and inline details ${viewport.width}`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport);
    const network = await routes(page);
    await page.goto(marketUrl);
    await expect(panel(page).getByText('尚未选择实验', { exact: true })).toBeVisible();
    expect(network.calls.some((call) => call.path.startsWith('/api/v1/market-experiments'))).toBe(
      false,
    );
    const region = await chooseLast(page);
    await expect(region.getByText('当前固定报告', { exact: true })).toBeVisible();
    await expect(region.getByText('1.0600', { exact: true })).toBeVisible();
    expect(new URL(page.url()).searchParams.get('market_experiment_account')).toBe(ACCOUNT);
    expect(new URL(page.url()).searchParams.has('market_experiment_report')).toBe(false);
    await expect(page.locator('.asset-name-row h1')).toContainText(INSTRUMENT);
    const marketLayout = await page.locator('.published-market').evaluate((element) => ({
      contentWidth: element.clientWidth,
      trackWidth: Number.parseFloat(getComputedStyle(element).gridTemplateColumns),
      scrollWidth: element.scrollWidth,
    }));
    expect(marketLayout.trackWidth).toBeLessThanOrEqual(marketLayout.contentWidth + 1);
    expect(marketLayout.scrollWidth).toBeLessThanOrEqual(marketLayout.contentWidth + 1);
    await captureComparisonViewport(
      page,
      region.locator('.me-heading'),
      info.outputPath(`market-experiment-${viewport.width}-summary.png`),
    );
    await region.getByRole('button', { name: '展开实验详情', exact: true }).click();
    await expect(region.locator('.comparison-chart canvas').first()).toBeVisible();
    const full = network.data.fullReport(ACCOUNT);
    const range: ComparisonRange = { start_at: full.points[1].as_of, end_at: full.end_at };
    await region.getByLabel('实验区间起点', { exact: true }).selectOption(range.start_at);
    await region.getByLabel('实验区间终点', { exact: true }).selectOption(range.end_at);
    await region.getByRole('button', { name: '应用已有时点', exact: true }).click();
    await expect(region.locator('.me-range')).toHaveAttribute('data-range-start', range.start_at);
    await expect(region.locator('.me-range')).toHaveAttribute('data-range-end', range.end_at);
    const clipped = comparisonRangeReport(full, range);
    await expect(region.locator('.me-primary-metric strong')).toHaveText(
      returnText(clipped.summary.strategy.period_return),
    );
    await expect(region.getByRole('img', { name: /固定报告净值对比/ })).toHaveAttribute(
      'aria-label',
      expect.stringContaining(CURRENT),
    );
    expect(new URL(page.url()).searchParams.get('market_experiment_report')).toBe(CURRENT);
    await captureComparisonViewport(
      page,
      region.locator('.me-range-tools'),
      info.outputPath(`market-experiment-${viewport.width}-details.png`),
    );
    await region.getByText('冻结发布与报告引用', { exact: true }).click();
    await expect(
      region.locator('.me-provenance').getByText(CURRENT, { exact: true }).first(),
    ).toBeVisible();
    await captureComparisonViewport(
      page,
      region.locator('.me-provenance'),
      info.outputPath(`market-experiment-${viewport.width}-provenance.png`),
    );
    await page.reload();
    await expect(panel(page).locator('.me-range')).toHaveAttribute(
      'data-range-start',
      range.start_at,
    );
    clean(network);
  });
}

test('GET-only archive visibility is explicit, and no account is automatically selected', async ({
  page,
}) => {
  const network = await routes(page);
  await page.goto(marketUrl);
  const region = panel(page);
  await region.getByRole('button', { name: '选择实验', exact: true }).click();
  await expect(region.getByRole('button', { name: /原发布 A · 已归档实验/ })).toHaveCount(0);
  await region.getByRole('checkbox', { name: '包含已归档实验' }).check();
  await region.getByRole('button', { name: /原发布 A · 已归档实验/ }).click();
  await expect(region.locator('.me-selected')).toHaveAttribute('data-account-id', ARCHIVED);
  await expect(region.getByText(/账户已归档/)).toBeVisible();
  expect(new URL(page.url()).searchParams.get('market_experiment_archived')).toBe('true');
  clean(network);
});

test('GET-only browser Back restores the original unselected market entry, not a future saved account', async ({
  page,
}) => {
  const network = await routes(page);
  await page.goto(marketUrl);
  await expect(panel(page).getByText('尚未选择实验', { exact: true })).toBeVisible();
  await expect
    .poll(() => new URL(page.url()).searchParams.get('market_experiment_instrument'))
    .toBe(INSTRUMENT);
  const initial = page.url();
  expect(new URL(initial).searchParams.has('market_experiment_account')).toBe(false);
  await chooseLast(page);
  await expect(panel(page).locator('.me-selected')).toHaveAttribute('data-account-id', ACCOUNT);
  await page.goBack();
  await expect(page).toHaveURL(initial);
  await expect(panel(page).getByText('尚未选择实验', { exact: true })).toBeVisible();
  await expect(panel(page).locator('.me-selected')).toHaveCount(0);
  await page.reload();
  await expect(panel(page).getByText('尚未选择实验', { exact: true })).toBeVisible();
  expect(new URL(page.url()).searchParams.has('market_experiment_account')).toBe(false);
  clean(network);
});

test('GET-only individually valid duplicate later page withdraws the whole experiment family', async ({
  page,
}) => {
  const network = await routes(page);
  network.behavior.corruptSecondPage = true;
  await page.goto(targetUrl());
  const region = panel(page);
  await expect(region.locator('.me-selected')).toHaveAttribute('data-account-id', ACCOUNT);
  await region.getByRole('button', { name: '更换实验', exact: true }).click();
  await expect(region.getByText('已载入 20 / 21 个可见实验')).toBeVisible();
  await region.getByRole('button', { name: '加载更多实验', exact: true }).click();
  await expect(region.getByRole('alert').first()).toBeVisible();
  await expect(region.locator('.me-selected')).toHaveCount(0);
  await expect(region.getByRole('button', { name: /原发布 B · 独立美元实验/ })).toHaveCount(0);
  expect(new URL(page.url()).searchParams.get('market_experiment_account')).toBe(ACCOUNT);
  clean(network);
});

test('GET-only reused current differs from latest history; pending has no implicit fallback', async ({
  page,
}) => {
  const network = await routes(page);
  await page.goto(targetUrl());
  const region = panel(page);
  await expect(region.locator('.me-selected')).toHaveAttribute('data-report-id', CURRENT);
  await region.getByRole('button', { name: '展开实验详情', exact: true }).click();
  await expect(
    region.getByRole('button', { name: new RegExp(`报告 ${LATEST.slice(0, 12)}`) }),
  ).toBeVisible();
  expect(new URL(page.url()).searchParams.has('market_experiment_report')).toBe(false);
  network.behavior.pending = true;
  await region.getByRole('button', { name: '重读报告', exact: true }).click();
  await expect(region.getByText('后台当前状态：当前结果待更新', { exact: true })).toBeVisible();
  await expect(region.locator('.me-selected')).toHaveAttribute('data-report-id', '');
  await expect(region.getByText('1.0600', { exact: true })).toHaveCount(0);
  await expect(region.locator('.me-primary-metric dd')).toHaveText('—');
  await region.getByRole('button', { name: new RegExp(`报告 ${CURRENT.slice(0, 12)}`) }).click();
  await expect(region.getByText('固定历史报告 · 非当前结果', { exact: true })).toBeVisible();
  await expect(region.locator('.me-selected')).toHaveAttribute('data-report-id', CURRENT);
  await expect(region.getByText('后台当前状态：当前结果待更新', { exact: true })).toBeVisible();
  clean(network);
});

for (const failure of [403, 'invalid200'] as const)
  test(`GET-only ${failure} withdrawal removes selected identity and values without choosing another account`, async ({
    page,
  }) => {
    const network = await routes(page);
    await page.goto(targetUrl());
    const region = panel(page);
    await expect(region.locator('.me-selected')).toHaveAttribute('data-report-id', CURRENT);
    network.behavior.summaryFailure = failure;
    await region.getByRole('button', { name: '重读报告', exact: true }).click();
    await expect(region.getByRole('alert')).toBeVisible();
    await expect(region.locator('.me-selected')).toHaveCount(0);
    await expect(region.getByText('1.0600', { exact: true })).toHaveCount(0);
    expect(new URL(page.url()).searchParams.get('market_experiment_account')).toBe(ACCOUNT);
    await expect(
      page.getByRole('heading', { name: network.data.market.instrument.name, level: 1 }),
    ).toBeVisible();
    expect(network.calls.some((call) => call.path === `/api/v1/market-experiments/${SECOND}`)).toBe(
      false,
    );
    clean(network);
  });

test('GET-only exact strategy return, refresh and Back preserve selected market experiment', async ({
  page,
}) => {
  const network = await routes(page);
  await page.goto(targetUrl());
  const region = panel(page);
  await expect(region.locator('.me-selected')).toHaveAttribute('data-account-id', ACCOUNT);
  await region.getByRole('button', { name: '查看注册策略', exact: true }).click();
  const heading = page.getByRole('heading', { name: network.data.release.config.name, level: 1 });
  await expect(heading).toBeVisible();
  expect(new URL(page.url()).searchParams.get('release')).toBe(RELEASE);
  expect(new URL(page.url()).searchParams.get('strategy_from')).toBe('market');
  await page.reload();
  await expect(heading).toBeVisible();
  await page.getByRole('button', { name: '返回上一页', exact: true }).click();
  await expect(panel(page).locator('.me-selected')).toHaveAttribute('data-account-id', ACCOUNT);
  expect(new URL(page.url()).searchParams.get('market_experiment_release')).toBe(RELEASE);
  await page.goBack();
  await expect(heading).toBeVisible();
  await page.goForward();
  await expect(panel(page).locator('.me-selected')).toHaveAttribute('data-account-id', ACCOUNT);
  await page.reload();
  await expect(panel(page).locator('.me-selected')).toHaveAttribute('data-account-id', ACCOUNT);
  clean(network);
});

test('GET-only late old-account completion cannot revive identity or mix CNY and USD', async ({
  page,
}) => {
  const network = await routes(page);
  network.behavior.heldAccount = ACCOUNT;
  await page.goto(targetUrl());
  await expect.poll(() => network.behavior.heldStarted).toBe(true);
  const region = panel(page);
  await region.getByRole('button', { name: '更换实验', exact: true }).click();
  await region.getByRole('button', { name: /原发布 B · 独立美元实验/ }).click();
  await expect(region.locator('.me-selected')).toHaveAttribute('data-account-id', SECOND);
  await expect(region.locator('.me-selected-heading')).toContainText('USD');
  network.behavior.releaseHeld();
  await expect.poll(() => network.behavior.heldFinished).toBe(true);
  await expect(region.locator('.me-selected')).toHaveAttribute('data-account-id', SECOND);
  await expect(region.locator('.me-selected-heading')).not.toContainText('CNY');
  expect(new URL(page.url()).searchParams.get('market_experiment_account')).toBe(SECOND);
  clean(network);
});

test('GET-only empty directory disables creation, and market failure does not hide independently selected reports', async ({
  page,
}) => {
  const network = await routes(page);
  network.behavior.emptyDirectory = true;
  await page.goto(marketUrl);
  await panel(page).getByRole('button', { name: '选择实验', exact: true }).click();
  await expect(panel(page).getByRole('button', { name: '创建实验（未开放）' })).toBeDisabled();
  expect(network.calls.some((call) => /^\/api\/v1\/market-experiments\/.+/.test(call.path))).toBe(
    false,
  );
  network.behavior.failMarket = true;
  await page.goto(targetUrl());
  await expect(panel(page).locator('.me-selected')).toHaveAttribute('data-report-id', CURRENT);
  await expect(panel(page).getByText(decimalText('1.06', 4), { exact: true })).toBeVisible();
  clean(network);
});
