import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test';
import {
  cashRefreshBrowserFixture,
  TARGET,
  type CashRefreshScenario,
} from './fund-cash-refresh.fixtures';

test.skip(
  process.env.LAICAI_FUND_CASH_REFRESH_E2E !== '1',
  'Explicit closed cash-refresh browser opt-in required',
);
test.use({ serviceWorkers: 'block' });

const panel = (page: Page) => page.getByRole('region', { name: '近12月现金分配率', exact: true });
const status = (page: Page) => page.getByRole('status', { name: '来源核查状态', exact: true });
const card = (page: Page) => page.locator('.fcy-refresh');
const metric = (page: Page) => page.locator('.fcy-quote-stat dd');

async function belowHeader(target: Locator) {
  await target.evaluate((node) => {
    const header = document.querySelector('.site-header')!.getBoundingClientRect();
    scrollTo({
      top: scrollY + node.getBoundingClientRect().top - header.bottom - 16,
      behavior: 'instant',
    });
  });
  await target
    .page()
    .evaluate(
      () =>
        new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        ),
    );
}

async function geometry(page: Page, withdrawn = false) {
  const result = await panel(page).evaluate((root) => {
    const nodes = [...root.querySelectorAll('summary, button, p, dt, dd, code, time')].filter(
      (node) => {
        const box = node.getBoundingClientRect();
        return box.width > 0 && box.height > 0;
      },
    );
    return {
      client_width: document.documentElement.clientWidth,
      scroll_width: document.documentElement.scrollWidth,
      nested_scroll: [...root.querySelectorAll('*')]
        .filter((node) => {
          const style = getComputedStyle(node);
          return (
            ['auto', 'scroll'].includes(style.overflowY) &&
            node.scrollHeight > node.clientHeight + 1
          );
        })
        .map((node) => node.tagName),
      rectangles: nodes.map((node) => {
        const box = node.getBoundingClientRect(),
          range = document.createRange();
        range.selectNodeContents(node);
        return {
          tag: node.tagName,
          text: node.textContent,
          left: box.left,
          right: box.right,
          height: box.height,
          text_rects: [...range.getClientRects()].map((rect) => ({
            left: rect.left,
            right: rect.right,
          })),
        };
      }),
    };
  });
  expect(result.scroll_width).toBeLessThanOrEqual(result.client_width);
  expect(result.nested_scroll).toEqual([]);
  if (withdrawn) expect(result.rectangles).toHaveLength(3);
  else expect(result.rectangles.length).toBeGreaterThan(3);
  for (const row of result.rectangles) {
    expect(row.left).toBeGreaterThanOrEqual(-1);
    expect(row.right).toBeLessThanOrEqual(result.client_width + 1);
    if (['SUMMARY', 'BUTTON'].includes(row.tag)) expect(row.height).toBeGreaterThanOrEqual(44);
    for (const rect of row.text_rects) {
      expect(rect.left).toBeGreaterThanOrEqual(-1);
      expect(rect.right).toBeLessThanOrEqual(result.client_width + 1);
    }
  }
  return result;
}

async function capture(page: Page, info: TestInfo, name: string, fullPage = false) {
  const file = info.outputPath(`${name}.png`);
  await page.screenshot({ path: file, fullPage });
  await info.attach(name, { path: file, contentType: 'image/png' });
}

async function recoveryPairs(record: Locator, consumed: boolean) {
  const headings = ['原核查标识与开始', ...(consumed ? ['恢复许可使用时间与新核查'] : [])];
  const pairs = [];
  for (const heading of headings) {
    const term = record.getByText(heading, { exact: true });
    await expect(term).toHaveCount(1);
    const pair = await term.evaluate((node) => {
      const definition = node.nextElementSibling;
      if (node.tagName !== 'DT' || definition?.tagName !== 'DD')
        throw new Error('Recovery paired definition missing');
      return [...definition.querySelectorAll(':scope > code, :scope > time')].map((child) => {
        const box = child.getBoundingClientRect();
        return {
          tag: child.tagName,
          text: child.textContent,
          top: box.top,
          bottom: box.bottom,
          width: box.width,
          height: box.height,
        };
      });
    });
    expect(pair.map((child) => child.tag)).toEqual(
      heading === '原核查标识与开始' ? ['CODE', 'TIME'] : ['TIME', 'CODE'],
    );
    for (const child of pair) {
      expect(child.width).toBeGreaterThan(0);
      expect(child.height).toBeGreaterThan(0);
    }
    expect(
      pair[1].top,
      `${heading}: identifier and time need separate natural lines`,
    ).toBeGreaterThanOrEqual(pair[0].bottom + 3);
    pairs.push({ heading, children: pair });
  }
  return pairs;
}

test('synthetic scheduled source: same-page plan and 503 never withdraw the independent rate', async ({
  page,
}, info) => {
  const fixture = await cashRefreshBrowserFixture(page, 'scheduled', info),
    observations: unknown[] = [];
  let completed = false;
  try {
    await page.goto(TARGET, { waitUntil: 'domcontentloaded' });
    await expect(metric(page)).toHaveText('2.46%');
    await expect(page.locator('.primary-price strong')).toHaveText('5.000');
    await expect(status(page)).toContainText('现金分配来源按计划核查');
    await expect(card(page).locator('details')).not.toHaveAttribute('open', '');
    await belowHeader(panel(page));
    observations.push({ stage: 'compact', geometry: await geometry(page) });
    await capture(page, info, 'scheduled-compact');
    await card(page).getByText('展开来源核查记录与计划', { exact: true }).click();
    const record = card(page);
    for (const stamp of [
      fixture.value.refresh.last_attempt_at,
      fixture.value.refresh.last_finished_at,
      fixture.value.refresh.last_success_at,
      fixture.value.refresh.next_attempt_at,
    ])
      expect(await record.locator(`time[datetime="${stamp}"]`).count()).toBeGreaterThan(0);
    await expect(record).toContainText('2026/10/24 00:05:00');
    await expect(
      record.getByText(fixture.value.refresh.snapshot_id!, { exact: true }),
    ).toBeVisible();
    await expect(
      record.getByText(fixture.value.refresh.receipt_id!, { exact: true }),
    ).toBeVisible();
    await expect(record).toContainText('此处只读取本机记录，不触发外部采集');
    await expect(record).toContainText('来源核查成功不代表分配率已经重新计算');
    expect(fixture.reads('fund-cash-refresh')).toHaveLength(1);
    await belowHeader(record);
    observations.push({ stage: 'expanded', geometry: await geometry(page) });
    await capture(page, info, 'scheduled-expanded');
    fixture.state.status = 503;
    await record.getByRole('button', { name: '重新读取核查状态', exact: true }).click();
    await expect(status(page)).toContainText('来源核查状态待确认');
    await expect(record).not.toContainText('现金分配来源按计划核查');
    await expect(record.locator('code')).toHaveCount(0);
    await expect(metric(page)).toHaveText('2.46%');
    expect(fixture.reads('cash-yield')).toHaveLength(1);
    expect(fixture.reads('fund-cash-refresh').map((row) => row.status)).toEqual([200, 503]);
    observations.push({ stage: 'status503-rate-independent', geometry: await geometry(page) });
    completed = true;
  } finally {
    await fixture.finish(info, completed, observations);
  }
});

test('synthetic unresolved source: null hold has no retry and explicit 403 withdraws only cash evidence', async ({
  page,
}, info) => {
  const fixture = await cashRefreshBrowserFixture(page, 'unconfirmed', info),
    observations: unknown[] = [];
  let completed = false;
  try {
    await page.goto(TARGET, { waitUntil: 'domcontentloaded' });
    await expect(metric(page)).toHaveText('2.46%');
    await expect(status(page)).toContainText('上次来源核查未确认，自动重试已暂停');
    expect(fixture.value.refresh.next_attempt_at).toBeNull();
    expect(fixture.value.refresh.last_finished_at).toBeNull();
    await card(page).getByText('展开来源核查记录与计划', { exact: true }).click();
    await expect(card(page)).toContainText('上次尝试尚无确认结果，未安排自动重试');
    await expect(
      card(page).getByRole('button', { name: /重试采集|强制采集|解除阻断/ }),
    ).toHaveCount(0);
    expect(fixture.reads('fund-cash-refresh')).toHaveLength(1);
    await card(page).getByRole('button', { name: '重新读取核查状态', exact: true }).click();
    await expect.poll(() => fixture.reads('fund-cash-refresh').length).toBe(2);
    await expect(status(page)).toContainText('自动重试已暂停');
    await belowHeader(card(page));
    observations.push({ stage: 'unresolved-null-hold', geometry: await geometry(page) });
    await capture(page, info, 'unresolved-null-hold');
    const profile = page.getByRole('region', { name: '基金资料', exact: true });
    await expect(profile.locator('.fund-profile-summary')).toBeVisible();
    await expect(page.locator('.fund-distribution-records > li')).toHaveCount(1);
    fixture.state.status = 403;
    await card(page).getByRole('button', { name: '重新读取核查状态', exact: true }).click();
    await expect(metric(page)).toHaveText('—');
    await expect(card(page)).toHaveCount(0);
    await expect(panel(page).locator('.fcy-evidence')).toHaveCount(0);
    for (const anchor of [
      fixture.value.refresh.snapshot_id,
      fixture.value.refresh.receipt_id,
      fixture.value.cash.source!.snapshot_id,
      fixture.value.cash.source!.receipt_id,
    ])
      await expect(panel(page).getByText(anchor!, { exact: true })).toHaveCount(0);
    await expect(page.getByRole('status', { name: '分配率核验状态', exact: true })).toHaveText(
      '展示依据已撤回，旧比例已撤下',
    );
    await expect(profile.locator('.fund-profile-summary')).toBeVisible();
    await expect(page.locator('.fund-distribution-records > li')).toHaveCount(1);
    expect(fixture.reads('profile')).toHaveLength(1);
    expect(fixture.reads('distributions')).toHaveLength(1);
    expect(fixture.reads('cash-yield')).toHaveLength(1);
    expect(fixture.reads('fund-cash-refresh').map((row) => row.status)).toEqual([200, 200, 403]);
    observations.push({ stage: 'withdrawn-cash-only', geometry: await geometry(page, true) });
    completed = true;
  } finally {
    await fixture.finish(info, completed, observations);
  }
});

const recoveryCases = [
  ['recovery-scheduled', '已登记未来核查计划'],
  ['recovery-due', '计划时点已到，待后台核验'],
  ['recovery-consumed', '已按恢复许可开始新核查'],
] as const;

for (const [scenario, label] of recoveryCases) {
  test(`synthetic ${scenario}: original unknown and independent intent stay on the same page`, async ({
    page,
  }, info) => {
    const fixture = await cashRefreshBrowserFixture(
        page,
        scenario satisfies CashRefreshScenario,
        info,
      ),
      observations: unknown[] = [];
    let completed = false;
    try {
      await page.goto(TARGET, { waitUntil: 'domcontentloaded' });
      await expect(metric(page)).toHaveText('2.46%');
      await expect(page.locator('.primary-price strong')).toHaveText('5.000');
      const record = card(page),
        summary = record.locator('[aria-label="恢复计划"]'),
        original = record.locator('[aria-label="原核查结果"]'),
        recovery = fixture.value.refresh.recovery!;
      await expect(summary).toContainText(label);
      await expect(summary).toBeVisible();
      await expect(original).toHaveText('原核查结果仍未确认');
      await expect(original).toBeVisible();
      await expect(record.locator('details')).not.toHaveAttribute('open', '');
      expect(fixture.value.refresh.outcome).toBe('in_progress');
      expect(fixture.value.refresh.last_finished_at).toBeNull();
      expect(fixture.value.refresh.next_attempt_at).toBeNull();
      const planDay =
        recovery.state === 'scheduled'
          ? '2026/10/24 00:05:00'
          : recovery.state === 'consumed'
            ? '2026/10/23 13:59:10'
            : '2026/10/23 00:05:00';
      await expect(summary).toContainText(planDay);
      const entry = page.url();
      const initialReads = Object.fromEntries(
        ['overview', 'cash-yield', 'profile', 'distributions', 'bars'].map((suffix) => [
          suffix,
          fixture.reads(suffix).length,
        ]),
      );
      expect(fixture.reads('fund-cash-refresh')).toHaveLength(1);
      await belowHeader(record);
      observations.push({ stage: `${scenario}-compact`, geometry: await geometry(page) });
      await capture(page, info, `${scenario}-compact`);
      await record.getByText('展开来源核查记录与计划', { exact: true }).click();
      await expect(record.locator('details')).toHaveAttribute('open', '');
      for (const identifier of new Set(
        [
          recovery.request_id,
          recovery.original_attempt_id,
          recovery.new_attempt_id,
          fixture.value.refresh.current_attempt_id,
        ].filter((value): value is string => value !== null),
      )) {
        const rows = record.getByText(identifier, { exact: true });
        expect(await rows.count()).toBeGreaterThan(0);
        for (const row of await rows.all()) await expect(row).toBeVisible();
      }
      for (const stamp of [
        recovery.original_attempt_at,
        recovery.approved_at,
        recovery.next_attempt_at,
        recovery.consumed_at,
      ].filter((value): value is string => value !== null))
        expect(await record.locator(`time[datetime="${stamp}"]`).count()).toBeGreaterThan(0);
      await expect(record.getByRole('button', { name: /强制|采集|解除|恢复|重试/ })).toHaveCount(0);
      await expect(record).toContainText('此处只读取本机记录，不触发外部采集');
      if (recovery.state === 'consumed') {
        expect(fixture.value.refresh.current_attempt_id).toBe(recovery.new_attempt_id);
        expect(fixture.value.refresh.last_attempt_at).toBe(recovery.consumed_at);
        await expect(status(page)).toContainText('正在核查现金分配来源');
      } else {
        expect(fixture.value.refresh.current_attempt_id).toBe(recovery.original_attempt_id);
        expect(recovery.consumed_at).toBeNull();
        expect(recovery.new_attempt_id).toBeNull();
      }
      expect(fixture.reads('fund-cash-refresh')).toHaveLength(1);
      await expect(metric(page)).toHaveText('2.46%');
      await belowHeader(record);
      observations.push({
        stage: `${scenario}-expanded`,
        geometry: await geometry(page),
        paired_fields: await recoveryPairs(record, recovery.state === 'consumed'),
      });
      await capture(page, info, `${scenario}-expanded-full-page`, true);
      if (recovery.state === 'scheduled') {
        fixture.value.refresh.collection_enabled = false;
        fixture.value.refresh.state = 'disabled';
        await record.getByRole('button', { name: '重新读取核查状态', exact: true }).click();
        await expect(status(page)).toContainText('本接口来源核查配置关闭');
        await expect(summary).toContainText(label);
        await expect(original).toHaveText('原核查结果仍未确认');
        await expect(metric(page)).toHaveText('2.46%');
        expect(fixture.reads('fund-cash-refresh')).toHaveLength(2);
        observations.push({
          stage: 'scheduled-configuration-off-not-withdrawal',
          geometry: await geometry(page),
        });
      }
      for (const [suffix, count] of Object.entries(initialReads))
        expect(fixture.reads(suffix)).toHaveLength(count);
      await expect(page).toHaveURL(entry);
      completed = true;
    } finally {
      await fixture.finish(info, completed, observations);
    }
  });
}
