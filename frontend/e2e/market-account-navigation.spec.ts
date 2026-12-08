import { expect, test, type Page } from '@playwright/test';
import {
  cleanNavigation,
  exactAccountUrl,
  marketAccountUrl,
  navigationRoutes,
  NAV_ACCOUNT,
  NAV_CURRENT,
  NAV_HISTORY,
  NAV_INSTRUMENT,
  NAV_ORIGIN,
  NAV_OTHER,
  NAV_OTHER_CURRENT,
  NAV_RELEASE,
} from './market-account-navigation-fixtures';
import { captureComparisonViewport } from './comparison-screenshots';

const selected = (page: Page) => page.getByRole('region', { name: '所选实验摘要', exact: true });
const comparison = (page: Page) => page.getByRole('region', { name: '收益与基准', exact: true });
const accountCalls = (network: Awaited<ReturnType<typeof navigationRoutes>>) =>
  network.calls.filter((call) => call.path.startsWith('/api/v1/simulations/accounts'));

async function expectExactAccount(page: Page) {
  await expect(page.getByRole('heading', { name: '账户与订单', exact: true })).toBeVisible();
  await expect(page.locator('.sa-summary')).toContainText('账户 A · 精确人民币账本');
  await expect(page.locator('.sa-summary')).toContainText(NAV_INSTRUMENT);
  await expect(page.locator('.sa-summary')).toContainText('CNY');
  await expect(page.locator('.sa-summary')).toContainText('12,345.00');
  await expect(page.locator('.sa-summary')).not.toContainText('98,765.00');
  await expect(page.getByRole('combobox', { name: '查看账户', exact: true })).toHaveValue(
    NAV_ACCOUNT,
  );
  await expect(comparison(page).locator('.ac-report')).toHaveAttribute(
    'data-report-id',
    NAV_CURRENT,
  );
  await expect(comparison(page).locator('.ac-report')).toHaveAttribute(
    'data-range-start',
    '2026-09-20T08:00:00+00:00',
  );
  await expect(comparison(page).getByText('当前固定报告', { exact: true })).toBeVisible();
  const params = new URL(page.url()).searchParams;
  expect(params.get('page')).toBe('simulation');
  expect(params.get('account')).toBe(NAV_ACCOUNT);
  expect(params.get('simulation_scope')).toBe('fixture');
  expect(params.get('account_release')).toBe(NAV_RELEASE);
  expect(params.get('account_instrument')).toBe(NAV_INSTRUMENT);
  expect(params.get('account_from')).toBe('market');
  await expect(page.getByText(/历史报告不会替换/)).toBeVisible();
  await expect(page.getByText(/当前账户/).first()).toBeVisible();
}

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
]) {
  test(`GET-only exact later-page account, independent current report and market round trip ${viewport.width}`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport);
    const network = await navigationRoutes(page);
    const source = new URL(marketAccountUrl({ history: true }), NAV_ORIGIN);
    // A previous account workspace must not contaminate a new market destination.
    source.searchParams.set('account', NAV_OTHER);
    source.searchParams.set('simulation_scope', 'real');
    source.searchParams.set('accounts_context', 'old-account-context');
    await page.goto(source.pathname + source.search);
    const region = selected(page);
    await expect(region.locator('.me-selected')).toHaveAttribute('data-report-id', NAV_HISTORY);
    await expect(region.locator('.me-range')).toHaveAttribute(
      'data-range-start',
      network.data.historical.points[1].as_of,
    );
    const cta = region.getByRole('button', { name: '查看账户账本', exact: true });
    await expect(cta).toBeVisible();
    await captureComparisonViewport(
      page,
      region.locator('.me-heading'),
      info.outputPath(`market-account-${viewport.width}-source.png`),
    );
    await cta.scrollIntoViewIfNeeded();
    const marketScroll = await page.evaluate(() => window.scrollY);
    expect(marketScroll).toBeGreaterThan(100);
    await cta.click();
    await expectExactAccount(page);
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeLessThan(2);
    await expect(page.locator('.sa-summary .sa-metrics dd').first()).toHaveText('12,345.00');
    await expect(page.locator('.sa-summary .sa-metrics dd').first()).toBeInViewport({ ratio: 1 });
    await expect(page.getByText(/已显示 50 个账户/)).toBeVisible();
    await expect(
      page
        .getByRole('combobox', { name: '查看账户', exact: true })
        .locator(`option[value="${NAV_ACCOUNT}"]`),
    ).toHaveText(/直达账户/);
    expect(new URL(page.url()).searchParams.has('accounts_context')).toBe(false);
    expect(new URL(page.url()).searchParams.get('market_experiment_report')).toBe(NAV_HISTORY);
    expect(new URL(page.url()).searchParams.get('market_experiment_start')).toBe(
      network.data.historical.points[1].as_of,
    );
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeLessThan(2);
    await captureComparisonViewport(
      page,
      page.locator('.sa-heading'),
      info.outputPath(`market-account-${viewport.width}-target.png`),
    );
    await captureComparisonViewport(
      page,
      page.locator('.sa-summary'),
      info.outputPath(`market-account-${viewport.width}-summary.png`),
    );
    const rapid = await page.evaluate(async () => {
      const origin = window.scrollY;
      const scroll = (top: number) =>
        new Promise<void>((resolve) => {
          window.addEventListener('scroll', () => resolve(), { once: true });
          window.scrollTo({ top, behavior: 'instant' });
        });
      await scroll(origin + 100);
      const firstAt = performance.now();
      await scroll(origin + 200);
      const result = { elapsed: performance.now() - firstAt, top: window.scrollY };
      // Deliberately traverse immediately, before the 150ms history-state write.
      window.history.back();
      return result;
    });
    expect(rapid.elapsed).toBeLessThan(150);
    const accountScroll = rapid.top;
    expect(accountScroll).toBeGreaterThan(100);
    await expect(selected(page).locator('.me-selected')).toHaveAttribute(
      'data-report-id',
      NAV_HISTORY,
    );
    await expect
      .poll(async () => Math.abs((await page.evaluate(() => window.scrollY)) - marketScroll))
      .toBeLessThan(3);
    await page.goForward();
    await expectExactAccount(page);
    await expect
      .poll(async () => Math.abs((await page.evaluate(() => window.scrollY)) - accountScroll))
      .toBeLessThan(3);
    await page.reload();
    await expectExactAccount(page);
    await page.getByRole('button', { name: '返回市场', exact: true }).click();
    await expect(selected(page).locator('.me-selected')).toHaveAttribute(
      'data-report-id',
      NAV_HISTORY,
    );
    await expect(selected(page).locator('.me-range')).toHaveAttribute(
      'data-range-start',
      network.data.historical.points[1].as_of,
    );
    await expect
      .poll(async () => Math.abs((await page.evaluate(() => window.scrollY)) - marketScroll))
      .toBeLessThan(3);
    await page.screenshot({
      path: info.outputPath(`market-account-${viewport.width}-returned.png`),
      animations: 'disabled',
    });
    await page.goBack();
    await expectExactAccount(page);
    await page.goForward();
    await expect(selected(page).locator('.me-selected')).toHaveAttribute(
      'data-report-id',
      NAV_HISTORY,
    );
    await expect
      .poll(async () => Math.abs((await page.evaluate(() => window.scrollY)) - marketScroll))
      .toBeLessThan(3);
    await page.reload();
    await expect(selected(page).locator('.me-selected')).toHaveAttribute(
      'data-account-id',
      NAV_ACCOUNT,
    );
    await expect(selected(page).locator('.me-range')).toHaveAttribute(
      'data-range-end',
      network.data.historical.end_at,
    );
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    const details = accountCalls(network).filter(
      (call) => call.path !== '/api/v1/simulations/accounts',
    );
    expect(details.length).toBeGreaterThan(0);
    expect(
      details.every((call) => call.path.startsWith(`/api/v1/simulations/accounts/${NAV_ACCOUNT}`)),
    ).toBe(true);
    expect(details.some((call) => call.path.includes(NAV_HISTORY))).toBe(false);
    await selected(page).getByRole('button', { name: '查看账户账本', exact: true }).click();
    await expectExactAccount(page);
    await expect(
      page.getByRole('article', { name: '订单 order-partial', exact: true }),
    ).toContainText('部分成交 · 余量取消');
    await expect(
      page.getByRole('article', { name: '订单 order-pending', exact: true }),
    ).toContainText('待证据确认');
    const ledger = page
      .locator('section.sa-section')
      .filter({ has: page.getByRole('heading', { name: '持仓与账本', exact: true }) });
    await ledger.getByText('展开 2 条账本事实', { exact: true }).click();
    await expect(ledger.locator('.sa-ledger > article')).toHaveCount(2);
    await expect(ledger.locator('.sa-ledger > article').first()).toContainText('fill');
    await expect(ledger.locator('.sa-ledger > article').last()).toContainText('order_accepted');
    await expect(ledger.locator('.sa-ledger')).toContainText('现金 -10,010.00');
    await expect(ledger.locator('.sa-ledger')).toContainText('冻结 5,000.00');
    await captureComparisonViewport(
      page,
      ledger.locator('.sa-ledger'),
      info.outputPath(`market-account-${viewport.width}-ledger.png`),
    );
    const otherAccounts = page.getByRole('link', { name: '其他账户', exact: true });
    await expect(otherAccounts).toHaveAttribute('href', '#simulation-account-picker');
    await otherAccounts.click();
    const picker = page.getByRole('combobox', { name: '查看账户', exact: true });
    await expect(picker).toBeInViewport({ ratio: 1 });
    expect(new URL(page.url()).hash).toBe('#simulation-account-picker');
    await expect
      .poll(() =>
        picker.evaluate((element) => {
          const header = document.querySelector('.site-header')!;
          return element.getBoundingClientRect().top - header.getBoundingClientRect().bottom;
        }),
      )
      .toBeGreaterThanOrEqual(0);
    await picker.selectOption(NAV_OTHER);
    await expect(page.locator('.sa-summary')).toContainText('账户 B · 同发布美元账本');
    await expect(page.locator('.sa-summary')).toContainText('USD');
    await expect(page.locator('.sa-summary')).toContainText('98,765.00');
    await expect(page.locator('.sa-summary')).not.toContainText('12,345.00');
    await expect(comparison(page).locator('.ac-report')).toHaveAttribute(
      'data-report-id',
      NAV_OTHER_CURRENT,
    );
    await expect(page.getByRole('region', { name: '市场所选账户', exact: true })).toHaveCount(0);
    const switched = new URL(page.url()).searchParams;
    expect(switched.get('account')).toBe(NAV_OTHER);
    expect(switched.get('simulation_scope')).toBe('fixture');
    for (const key of ['account_release', 'account_instrument', 'account_from'])
      expect(switched.has(key)).toBe(false);
    await page.reload();
    await expect(page.locator('.sa-summary')).toContainText('账户 B · 同发布美元账本');
    await expect(picker).toHaveValue(NAV_OTHER);
    await expect(page.locator('.sa-summary')).toContainText('98,765.00');
    expect(new URL(page.url()).searchParams.get('account')).toBe(NAV_OTHER);
    cleanNavigation(network);
  });
}

test('GET-only archived target outside the first account page remains directly readable', async ({
  page,
}) => {
  const network = await navigationRoutes(page);
  network.data.selected.archived = true;
  network.data.selected.desired_state = 'paused';
  await page.goto(marketAccountUrl({ archived: true }));
  await expect(selected(page).getByText(/账户已归档/)).toBeVisible();
  await selected(page).getByRole('button', { name: '查看账户账本', exact: true }).click();
  await expectExactAccount(page);
  await expect(page.getByRole('checkbox', { name: '显示已归档', exact: true })).toBeChecked();
  await expect(page.locator('.sa-summary')).toContainText('已归档');
  expect(new URL(page.url()).searchParams.get('include_archived')).toBe('1');
  expect(
    accountCalls(network)
      .filter((call) => call.path === '/api/v1/simulations/accounts')
      .every((call) => new URLSearchParams(call.params).get('include_archived') === 'true'),
  ).toBe(true);
  await page.reload();
  await expectExactAccount(page);
  cleanNavigation(network);
});

test('GET-only account detail is independent of the unavailable account directory', async ({
  page,
}) => {
  const network = await navigationRoutes(page);
  network.behavior.listFailure = true;
  await page.goto(exactAccountUrl());
  await expectExactAccount(page);
  await expect(
    page.getByRole('region', { name: '账户列表', exact: true }).getByRole('alert'),
  ).toBeVisible();
  await expect(page.getByRole('group', { name: '导出账本', exact: true })).toBeVisible();
  cleanNavigation(network);
});

test('GET-only a verified account with a pending comparison still offers its ledger', async ({
  page,
}) => {
  const network = await navigationRoutes(page);
  network.behavior.marketPending = true;
  await page.goto(marketAccountUrl());
  await expect(
    selected(page).getByText('后台当前状态：当前结果待更新', { exact: true }),
  ).toBeVisible();
  await expect(selected(page).locator('.me-selected')).toHaveAttribute('data-report-id', '');
  await selected(page).getByRole('button', { name: '查看账户账本', exact: true }).click();
  await expectExactAccount(page);
  cleanNavigation(network);
});

for (const failure of ['invalid', 'release', 'instrument', 'id', 'mode', 403, 404] as const) {
  test(`GET-only fresh ${failure} account response cannot show another ledger or actions`, async ({
    page,
  }) => {
    const network = await navigationRoutes(page);
    network.behavior.detailFailure = failure;
    await page.goto(exactAccountUrl());
    await expect(page.locator('.sa-workspace').getByRole('alert').last()).toBeVisible();
    await expect(page.locator('.sa-summary')).toHaveCount(0);
    await expect(page.getByRole('region', { name: '账户操作', exact: true })).toHaveCount(0);
    await expect(page.getByRole('group', { name: '导出账本', exact: true })).toHaveCount(0);
    await expect(comparison(page)).toHaveCount(0);
    await expect(page.getByText('PRIVATE_ACCOUNT_NAVIGATION_BODY', { exact: false })).toHaveCount(
      0,
    );
    expect(new URL(page.url()).searchParams.get('account')).toBe(NAV_ACCOUNT);
    const target = accountCalls(network).filter(
      (call) => call.path !== '/api/v1/simulations/accounts',
    );
    expect([...new Set(target.map((call) => call.path))]).toEqual([
      `/api/v1/simulations/accounts/${NAV_ACCOUNT}`,
    ]);
    cleanNavigation(network);
  });
}

test('GET-only a fresh 403 withdraws cached account amounts, ledger and actions', async ({
  page,
}) => {
  const network = await navigationRoutes(page);
  await page.goto(marketAccountUrl({ history: true }));
  await expect(selected(page).locator('.me-selected')).toHaveAttribute(
    'data-report-id',
    NAV_HISTORY,
  );
  await selected(page).getByRole('button', { name: '查看账户账本', exact: true }).click();
  await expectExactAccount(page);
  network.behavior.detailFailure = 403;
  await page.getByRole('button', { name: '刷新账户', exact: true }).click();
  await expect(page.getByText('账户读取失败', { exact: true })).toBeVisible();
  await expect(page.locator('.sa-summary')).toHaveCount(0);
  await expect(page.getByRole('region', { name: '账户操作', exact: true })).toHaveCount(0);
  await expect(page.getByRole('group', { name: '导出账本', exact: true })).toHaveCount(0);
  await expect(page.getByText('12,345.00', { exact: true })).toHaveCount(0);
  await expect(comparison(page)).toHaveCount(0);
  expect(new URL(page.url()).searchParams.get('account')).toBe(NAV_ACCOUNT);
  await page.getByRole('button', { name: '返回市场', exact: true }).click();
  await expect(selected(page).getByRole('alert')).toBeVisible();
  await expect(selected(page).locator('.me-selected')).toHaveCount(0);
  await expect(
    selected(page).getByRole('button', { name: '查看账户账本', exact: true }),
  ).toHaveCount(0);
  expect(new URL(page.url()).searchParams.get('market_experiment_report')).toBe(NAV_HISTORY);
  cleanNavigation(network);
});

test('GET-only applying a market report range does not trigger page-navigation scrolling', async ({
  page,
}) => {
  const network = await navigationRoutes(page);
  await page.goto(marketAccountUrl({ history: true }));
  const region = selected(page);
  await region.getByRole('button', { name: '展开实验详情', exact: true }).click();
  await region
    .getByLabel('实验区间起点', { exact: true })
    .selectOption(network.data.historical.points[2].as_of);
  const apply = region.getByRole('button', { name: '应用已有时点', exact: true });
  await apply.scrollIntoViewIfNeeded();
  const before = await page.evaluate(() => window.scrollY);
  expect(before).toBeGreaterThan(100);
  await apply.click();
  await expect(region.locator('.me-range')).toHaveAttribute(
    'data-range-start',
    network.data.historical.points[2].as_of,
  );
  await expect
    .poll(async () => Math.abs((await page.evaluate(() => window.scrollY)) - before))
    .toBeLessThan(3);
  cleanNavigation(network);
});

test('GET-only fresh market permission failure also withdraws the ledger CTA', async ({ page }) => {
  const network = await navigationRoutes(page);
  await page.goto(marketAccountUrl());
  await expect(
    selected(page).getByRole('button', { name: '查看账户账本', exact: true }),
  ).toBeVisible();
  network.behavior.summaryFailure = true;
  await selected(page).getByRole('button', { name: '重读报告', exact: true }).click();
  await expect(selected(page).getByRole('alert')).toBeVisible();
  await expect(
    selected(page).getByRole('button', { name: '查看账户账本', exact: true }),
  ).toHaveCount(0);
  expect(accountCalls(network)).toEqual([]);
  cleanNavigation(network);
});

for (const invalid of [
  'duplicate-account',
  'missing-release',
  'unknown-focus',
  'scope-mismatch',
] as const) {
  test(`GET-only ${invalid} exact account destination fails locally without reading target APIs`, async ({
    page,
  }) => {
    const network = await navigationRoutes(page);
    const url = new URL(exactAccountUrl(), NAV_ORIGIN);
    if (invalid === 'duplicate-account') url.searchParams.append('account', NAV_OTHER);
    if (invalid === 'missing-release') url.searchParams.delete('account_release');
    if (invalid === 'unknown-focus') url.searchParams.set('account_private', 'not-allowed');
    if (invalid === 'scope-mismatch') url.searchParams.set('simulation_scope', 'real');
    await page.goto(url.pathname + url.search);
    await expect(page.locator('.sa-workspace').getByRole('alert')).toBeVisible();
    await expect(page.locator('.sa-summary')).toHaveCount(0);
    await expect(page.getByRole('group', { name: '导出账本', exact: true })).toHaveCount(0);
    expect(accountCalls(network)).toEqual([]);
    cleanNavigation(network);
  });
}

test('GET-only equal market URLs keep distinct history-entry scroll positions', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1024, height: 768 });
  const network = await navigationRoutes(page);
  const initial = new URL(marketAccountUrl({ history: true }), NAV_ORIGIN);
  // Prepare the canonical observation context before account parameters, just
  // as the normal market round trip does. Otherwise equivalent query values
  // appear in different orders and the supposedly equal URLs are not equal.
  initial.searchParams.set('market_observation_scope', 'fixture');
  initial.searchParams.set('market_observation_instrument', NAV_INSTRUMENT);
  initial.searchParams.set('market_observation_kind', 'fixed');
  initial.searchParams.set('account', NAV_ACCOUNT);
  initial.searchParams.set('simulation_scope', 'fixture');
  await page.goto(initial.pathname + initial.search);
  const region = selected(page);
  await expect(region.locator('.me-selected')).toHaveAttribute('data-report-id', NAV_HISTORY);
  await region.getByRole('button', { name: '展开实验详情', exact: true }).click();
  await expect(region.locator('.comparison-chart canvas').first()).toBeVisible();
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollHeight - innerHeight))
    .toBeGreaterThan(2000);
  const firstMarketHref = page.url();
  const scrollTo = async (top: number) => {
    const actual = await page.evaluate(async (next) => {
      await new Promise<void>((resolve) => {
        window.addEventListener('scroll', () => resolve(), { once: true });
        window.scrollTo({ top: next, behavior: 'instant' });
      });
      return window.scrollY;
    }, top);
    expect(actual).toBe(top);
  };
  await scrollTo(1000);
  // DOM click invokes the actual navigation callback without Playwright first
  // scrolling an offscreen button, which would erase the position under test.
  await region
    .getByRole('button', { name: '查看账户账本', exact: true })
    .evaluate((element) => (element as HTMLButtonElement).click());
  await expectExactAccount(page);
  await scrollTo(500);
  await page
    .getByRole('button', { name: '返回市场', exact: true })
    .evaluate((element) => (element as HTMLButtonElement).click());
  await expect(region.locator('.me-selected')).toHaveAttribute('data-report-id', NAV_HISTORY);
  await expect(page).toHaveURL(firstMarketHref);
  await scrollTo(2000);
  const at = async (top: number) =>
    expect.poll(() => page.evaluate(() => window.scrollY)).toBe(top);
  await page.goBack();
  await expectExactAccount(page);
  await at(500);
  await page.goBack();
  await expect(page).toHaveURL(firstMarketHref);
  await expect(region.locator('.me-selected')).toHaveAttribute('data-report-id', NAV_HISTORY);
  await at(1000);
  await page.goForward();
  await expectExactAccount(page);
  await at(500);
  await page.goForward();
  await expect(page).toHaveURL(firstMarketHref);
  await expect(region.locator('.me-selected')).toHaveAttribute('data-report-id', NAV_HISTORY);
  await at(2000);
  cleanNavigation(network);
});
