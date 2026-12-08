import { readFile } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test';
import {
  marketStrategyChoice,
  marketStrategyDirectory,
  marketStrategyHistory,
  marketStrategySummary,
  MARKET_STRATEGY_NOW,
} from '../src/market/market-strategy.test-support';
import { configFixture } from '../src/strategies/strategy.test-support';
import {
  observationFixture,
  observationIdentity,
} from '../src/strategies/observation.test-support';
import {
  cleanNavigation,
  marketAccountUrl,
  navigationRoutes,
  NAV_ACCOUNT,
  NAV_HISTORY,
  NAV_INSTRUMENT,
  NAV_RELEASE,
} from './market-account-navigation-fixtures';

const ORIGIN = 'https://laicai.invalid';
const DIST = fileURLToPath(new URL('../dist/', import.meta.url));
const ROOT = '/api/v1/market-strategies';
const mime: Record<string, string> = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
  '.png': 'image/png',
};
function models() {
  return Array.from({ length: 23 }, (_, index) => {
    const value = marketStrategySummary(
      `12000000-0000-4000-8000-${String(index + 1).padStart(12, '0')}`,
      NAV_INSTRUMENT,
    );
    const release = value.release;
    const algorithm = index === 0 ? 'price-momentum' : 'dual-ma';
    release.config = {
      ...configFixture(algorithm),
      instrument_ids: [NAV_INSTRUMENT],
      name: index === 0 ? '动量观察 · 冻结发布' : `双均线观察 ${index + 1}`,
    };
    const row = value.runtime.latest_observation!;
    Object.assign(row, observationIdentity(release));
    row.metrics = observationFixture(release).metrics;
    row.inputs.sample_count = release.config.minimum_history;
    row.explanation = '明确合成输入用于界面验收；只观察已完成日线，不代表账户订单或未来收益。';
    Object.assign(value.runtime, observationIdentity(release));
    return value;
  }).reverse();
}
async function fixture(page: Page) {
  await page.clock.install({ time: new Date(MARKET_STRATEGY_NOW) });
  const existing = await navigationRoutes(page, ORIGIN);
  const summaries = models(),
    chosen = summaries.at(-1)!;
  const source = chosen.runtime.latest_observation!;
  const history = Array.from({ length: 23 }, (_, index) => {
    const row = structuredClone(source);
    if (index) {
      const day = new Date(`${source.decision_date}T00:00:00Z`);
      day.setUTCDate(day.getUTCDate() - index);
      row.decision_date = day.toISOString().slice(0, 10);
      row.id = String(index + 9000).padStart(64, '0');
      row.inputs.cutoff = `${row.decision_date}T07:00:00Z`;
      row.generated_at = `${row.decision_date}T10:31:00Z`;
      row.recorded_at = `${row.decision_date}T10:31:01Z`;
      day.setUTCDate(day.getUTCDate() + 1);
      row.valid_until = `${day.toISOString().slice(0, 10)}T07:00:00Z`;
    }
    return row;
  });
  const behavior = { failure: null as null | 403 | 404 | 503 | 'bad200', archived: false };
  const calls: { path: string; params: [string, string][] }[] = [];
  const rejected: string[] = [];
  await page.route('**/*', async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    if (url.origin !== ORIGIN || request.method() !== 'GET') {
      rejected.push(`${request.method()} ${url.pathname}`);
      await route.abort('blockedbyclient');
      return;
    }
    if (!url.pathname.startsWith('/api/')) {
      if (url.pathname === '/favicon.ico') {
        await route.fulfill({ status: 204, body: '' });
        return;
      }
      const relative = url.pathname === '/' ? 'index.html' : url.pathname.slice(1),
        path = resolve(DIST, relative);
      if (
        !(relative === 'index.html' || /^assets\/[A-Za-z0-9._-]+$/.test(relative)) ||
        !path.startsWith(`${resolve(DIST)}${sep}`) ||
        !mime[extname(path)]
      ) {
        rejected.push(`asset ${url.pathname}`);
        await route.abort('blockedbyclient');
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: mime[extname(path)],
        body: await readFile(path),
      });
      return;
    }
    if (url.pathname === `/api/v1/strategies/releases/${chosen.release.id}`) {
      expect([...url.searchParams]).toEqual([]);
      await route.fulfill({ json: chosen.release });
      return;
    }
    if (!url.pathname.startsWith(ROOT)) {
      // This delegates only API requests to the earlier closed JSON dispatcher.
      // All assets are fulfilled above; its asset-only continue is unreachable.
      await route.fallback();
      return;
    }
    calls.push({ path: url.pathname, params: [...url.searchParams] });
    expect(url.searchParams.getAll('instrument_id')).toEqual([NAV_INSTRUMENT]);
    expect(url.searchParams.getAll('scope')).toEqual(['fixture']);
    expect(
      [...url.searchParams.keys()].every((key) =>
        ['instrument_id', 'scope', 'include_archived', 'limit', 'context', 'cursor'].includes(key),
      ),
    ).toBe(true);
    for (const key of url.searchParams.keys()) expect(url.searchParams.getAll(key)).toHaveLength(1);
    const archived = url.searchParams.get('include_archived') === 'true';
    let body: unknown;
    if (url.pathname === ROOT) {
      const cursor = url.searchParams.get('cursor');
      expect(url.searchParams.get('limit')).toBe('20');
      if (cursor) expect(url.searchParams.get('context')).toBe('directory-context-1');
      const members = summaries.map(marketStrategyChoice);
      body = {
        ...marketStrategyDirectory(cursor ? members.slice(20) : members.slice(0, 20), chosen),
        include_archived: archived,
        total_count: 23,
        next_cursor: cursor ? null : 'directory-page-2',
      };
    } else {
      const match = /^\/api\/v1\/market-strategies\/([^/]+)(\/observations)?$/.exec(url.pathname);
      const summary = summaries.find((item) => item.release.id === match?.[1]);
      expect(summary).toBeDefined();
      if (summary!.release.id === chosen.release.id && behavior.failure) {
        if (typeof behavior.failure === 'number') {
          await route.fulfill({
            status: behavior.failure,
            contentType: 'text/html',
            body: 'PRIVATE_STRATEGY_REFUSAL',
          });
          return;
        }
        await route.fulfill({
          json: { ...summary, runtime: { ...summary!.runtime, worker_status: ['online'] } },
        });
        return;
      }
      if (behavior.archived && summary!.release.id === chosen.release.id && !archived) {
        await route.fulfill({
          status: 403,
          json: { detail: { code: 'STRATEGY_RELEASE_ARCHIVED' } },
        });
        return;
      }
      if (match?.[2]) {
        const cursor = url.searchParams.get('cursor');
        expect(url.searchParams.get('limit')).toBe('20');
        const rows =
          summary!.release.id === chosen.release.id
            ? history
            : [summary!.runtime.latest_observation!];
        const page = marketStrategyHistory(summary, cursor ? rows.slice(20) : rows.slice(0, 20));
        body = {
          ...page,
          include_archived: archived,
          total_count: rows.length,
          next_cursor: cursor || rows.length <= 20 ? null : 'history-page-2',
        };
      } else
        body = {
          ...summary!,
          include_archived: archived,
          release: {
            ...summary!.release,
            archived: behavior.archived,
            lifecycle: { ...summary!.release.lifecycle, archived: behavior.archived },
          },
        };
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(body),
    });
  });
  return { existing, chosen, summaries, behavior, calls, rejected };
}
function sourceUrl(releaseId?: string, archived = false) {
  const url = new URL(marketAccountUrl({ history: true }), ORIGIN);
  url.searchParams.set('market_observation_scope', 'fixture');
  url.searchParams.set('market_observation_instrument', NAV_INSTRUMENT);
  url.searchParams.set('market_observation_kind', releaseId ? 'release' : 'fixed');
  if (releaseId) {
    url.searchParams.set('market_observation_release', releaseId);
    url.searchParams.set('market_observation_archived', String(archived));
  }
  return url.href;
}
const card = (page: Page) =>
  page.getByRole('complementary', { name: '所选注册策略观察', exact: true });
const records = (page: Page) => page.getByRole('region', { name: '所选策略观察记录', exact: true });
const experiment = (page: Page) => page.getByRole('region', { name: '所选实验摘要', exact: true });
async function fixedReport(page: Page) {
  await expect(experiment(page).locator('.me-selected')).toHaveAttribute(
    'data-report-id',
    NAV_HISTORY,
  );
  const params = new URL(page.url()).searchParams;
  expect(params.get('market_experiment_account')).toBe(NAV_ACCOUNT);
  expect(params.get('market_experiment_release')).toBe(NAV_RELEASE);
  expect(params.get('market_experiment_report')).toBe(NAV_HISTORY);
  expect(params.get('market_experiment_start')).toBeTruthy();
  expect(params.get('market_experiment_end')).toBeTruthy();
}
async function shot(page: Page, anchor: Locator, info: TestInfo, name: string) {
  await anchor.evaluate((element) => {
    const header = document.querySelector('.site-header')?.getBoundingClientRect().height ?? 104;
    window.scrollTo({
      top: scrollY + element.getBoundingClientRect().top - header - 14,
      behavior: 'instant',
    });
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1,
    ),
  ).toBe(true);
  await page.screenshot({ path: info.outputPath(name), animations: 'disabled' });
}
function clean(state: Awaited<ReturnType<typeof fixture>>) {
  cleanNavigation(state.existing);
  expect(state.rejected).toEqual([]);
}

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
])
  test(`offline selected registered strategy, inline history and fixed experiment isolation ${viewport.width}`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport);
    const state = await fixture(page);
    await page.goto(sourceUrl());
    await fixedReport(page);
    const picker = page.getByRole('combobox', { name: '选择市场策略', exact: true });
    await expect(picker).toHaveValue('fixed');
    expect(state.calls).toEqual([]);
    const report = await experiment(page).locator('.me-range').getAttribute('data-range-start');
    await picker.focus();
    await expect(page.getByText('已载入 20 / 23 个注册发布')).toBeVisible();
    expect(await picker.locator(`option[value="${state.chosen.release.id}"]`).count()).toBe(0);
    await page.getByRole('button', { name: '加载更多策略', exact: true }).click();
    await expect(page.getByText('已载入 23 / 23 个注册发布')).toBeVisible();
    await picker.selectOption(state.chosen.release.id);
    await expect(
      card(page).getByRole('heading', { name: state.chosen.release.config.name, exact: true }),
    ).toBeVisible();
    await expect(card(page)).toContainText('区间价格变化');
    await expect(card(page)).not.toContainText('短均线');
    await expect(card(page)).toContainText('当前有效观察');
    await expect(card(page)).toContainText('记录有效至');
    await shot(page, card(page), info, `market-strategy-${viewport.width}-core.png`);
    await fixedReport(page);
    expect(await experiment(page).locator('.me-range').getAttribute('data-range-start')).toBe(
      report,
    );
    const history = records(page);
    await expect(history.locator('.msc-records > li')).toHaveCount(3);
    await history.locator('.msc-records > li').first().locator('summary').click();
    await expect(
      history
        .getByText('明确合成输入用于界面验收；只观察已完成日线，不代表账户订单或未来收益。')
        .first(),
    ).toBeVisible();
    await shot(page, history, info, `market-strategy-${viewport.width}-history.png`);
    await history.getByRole('button', { name: '展开已读取的其余 17 条', exact: true }).click();
    await history.getByRole('button', { name: '再加载 20 条所选观察', exact: true }).click();
    await expect(history.locator('.msc-records > li')).toHaveCount(23);
    await shot(page, experiment(page), info, `market-strategy-${viewport.width}-experiment.png`);
    // Back/Forward of the strategy-choice entry is distinct from the existing
    // explicit return button, which intentionally creates a market navigation.
    await page.goBack();
    await expect(picker).toHaveValue('fixed');
    await page.goForward();
    await expect(picker).toHaveValue(state.chosen.release.id);
    await fixedReport(page);
    // Back/Forward restores the remembered disclosure; verify it without toggling it closed.
    await expect(history.locator('.msc-records > li').first().locator('details')).toHaveAttribute(
      'open',
      '',
    );
    await card(page).getByRole('button', { name: '查看此发布策略', exact: true }).click();
    await expect(
      page.getByRole('heading', { name: state.chosen.release.config.name, exact: true }),
    ).toBeVisible();
    expect(new URL(page.url()).searchParams.get('release')).toBe(state.chosen.release.id);
    await page.getByRole('button', { name: '返回上一页', exact: true }).click();
    await fixedReport(page);
    await expect(history.locator('.msc-records > li').first().locator('details')).toHaveAttribute(
      'open',
      '',
    );
    await fixedReport(page);
    clean(state);
  });

for (const failure of [403, 404, 'bad200'] as const)
  test(`offline ${failure} withdraws selected output and history without replacing fixed report`, async ({
    page,
  }) => {
    const state = await fixture(page);
    await page.goto(sourceUrl(state.chosen.release.id));
    await expect(card(page)).toContainText('当前有效观察');
    await expect(records(page).locator('.msc-records > li')).toHaveCount(3);
    expect(state.calls.filter((call) => call.path === ROOT)).toHaveLength(0);
    state.behavior.failure = failure;
    await card(page).getByRole('button', { name: '刷新所选观察', exact: true }).click();
    await expect(card(page).getByRole('alert')).toBeVisible();
    await expect(card(page)).not.toContainText('当前有效观察');
    await expect(records(page).locator('.msc-records > li')).toHaveCount(0);
    state.behavior.failure = 503;
    await card(page).getByRole('button', { name: '重新核对策略', exact: true }).click();
    await expect(card(page).getByRole('alert')).toBeVisible();
    await expect(records(page).locator('.msc-records > li')).toHaveCount(0);
    await fixedReport(page);
    clean(state);
  });
test('offline archived direct release requires an explicit archived choice', async ({ page }) => {
  const state = await fixture(page);
  state.behavior.archived = true;
  await page.goto(sourceUrl(state.chosen.release.id));
  await expect(card(page).getByRole('alert')).toBeVisible();
  await page.goto(sourceUrl(state.chosen.release.id, true));
  await expect(card(page)).toContainText('已归档');
  await expect(records(page).locator('.msc-records > li')).toHaveCount(3);
  await fixedReport(page);
  clean(state);
});
