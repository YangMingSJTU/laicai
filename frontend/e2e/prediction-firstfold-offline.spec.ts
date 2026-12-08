/** Initial-fold regression under the built React app and closed wire fixtures only. */
import { createHash, randomUUID } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Locator, type Page, type Request } from '@playwright/test';
import { predictionNodeFixtures } from './prediction-node-fixtures';

const modules = await predictionNodeFixtures(async () => {
  const [predictions, alerts, attention, monitor, scans] = await Promise.all([
    import('../src/strategies/prediction.test-support'),
    import('../src/platform/alerts-api'),
    import('../src/platform/alerts.test-support'),
    import('../src/platform/incident-monitor.test-support'),
    import('./scan-fixtures'),
  ]);
  return { predictions, alerts, attention, monitor, scans };
});
const ROOT = fileURLToPath(new URL('../../', import.meta.url));
const ORIGIN = 'https://laicai.invalid';
const selected = process.env.LAICAI_PREDICTION_FIRSTFOLD_UI_DIST;
const BUILDS = [
  resolve(ROOT, '.local/prediction-use-review-css-green-dist-20261026'),
  resolve(ROOT, '.local/prediction-firstfold-green-dist-20261026'),
];
if (selected !== undefined && (!selected || !BUILDS.includes(resolve(selected))))
  throw new Error('Exact owned initial-fold regression build required');
const DIST = selected === undefined ? null : resolve(selected);
test.skip(DIST === null, 'Requires an explicit owned initial-fold regression build');
const MIME: Record<string, string> = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
  '.png': 'image/png',
};
const sha = (bytes: Buffer) => createHash('sha256').update(bytes).digest('hex');
const canonical = (value: unknown): string => {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  if (value !== null && typeof value === 'object') {
    const row = value as Record<string, unknown>;
    return `{${Object.keys(row)
      .sort()
      .map((key) => `${JSON.stringify(key)}:${canonical(row[key])}`)
      .join(',')}}`;
  }
  return JSON.stringify(value);
};
const query = (url: URL, expected: Record<string, string>) =>
  [...url.searchParams].length === Object.keys(expected).length &&
  Object.entries(expected).every(
    ([key, value]) => canonical(url.searchParams.getAll(key)) === canonical([value]),
  );

function currentClosedFixture() {
  const fixture = modules.predictions.realPredictionFixture();
  // A separate finite current synthetic cohort; the September TEST seed is untouched.
  fixture.rows = fixture.rows.slice(0, 1);
  fixture.asOf = '2026-10-26T10:00:00.123456+00:00';
  fixture.summary = {
    total: 1,
    matured: 0,
    valid: 0,
    unassessable: 0,
    pending: 1,
    awaiting_evaluation: 0,
    missing: 0,
    anomalous: 0,
    hits: 0,
    hit_rate: null,
    small_sample: true,
    decision_date_groups: 1,
    overlapping_horizons: false,
  };
  return modules.predictions.createPredictionTestService(fixture);
}

async function frame(page: Page, locator: Locator) {
  await locator.evaluate((element) => {
    const header = document.querySelector('.site-header')?.getBoundingClientRect().bottom ?? 0;
    window.scrollTo({
      top: scrollY + element.getBoundingClientRect().top - header - 16,
      behavior: 'instant',
    });
  });
  await page.evaluate(
    () => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))),
  );
}
async function hit(page: Page, locator: Locator, width: number) {
  await expect(locator).toHaveCount(1);
  await expect(locator).toBeVisible();
  await frame(page, locator);
  const value = await locator.evaluate((element) => {
    const r = element.getBoundingClientRect();
    const target = document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2);
    return {
      left: r.left,
      right: r.right,
      top: r.top,
      height: r.height,
      client_width: document.documentElement.clientWidth,
      header_bottom: document.querySelector('.site-header')?.getBoundingClientRect().bottom ?? 0,
      hit: target === element || element.contains(target),
    };
  });
  expect(value.height).toBeGreaterThanOrEqual(44);
  expect(value.client_width).toBe(width);
  expect(value.left).toBeGreaterThanOrEqual(-1);
  expect(value.right).toBeLessThanOrEqual(width + 1);
  expect(value.top).toBeGreaterThanOrEqual(value.header_bottom);
  expect(value.hit).toBe(true);
  return value;
}
function geometry(root: HTMLElement) {
  const visible = (node: Element) => {
    for (let parent = node.parentElement; parent; parent = parent.parentElement) {
      if (parent.tagName !== 'DETAILS' || (parent as HTMLDetailsElement).open) continue;
      const summary = [...parent.children].find((child) => child.tagName === 'SUMMARY');
      if (!summary || !summary.contains(node)) return false;
    }
    const style = getComputedStyle(node);
    return (
      node.getClientRects().length > 0 && style.display !== 'none' && style.visibility !== 'hidden'
    );
  };
  const boxes = [root, ...root.querySelectorAll('*')].filter(visible).map((node) => {
    const r = node.getBoundingClientRect();
    return { left: r.left, right: r.right, client: node.clientWidth, scroll: node.scrollWidth };
  });
  const texts: { left: number; right: number }[] = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    if (!node.textContent?.trim() || !node.parentElement || !visible(node.parentElement)) continue;
    const range = document.createRange();
    range.selectNodeContents(node);
    for (const r of range.getClientRects())
      if (r.width && r.height) texts.push({ left: r.left, right: r.right });
  }
  const controls = [
    ...root.querySelectorAll('.pr-issuance summary,.pr-record summary,.pr-record button'),
  ]
    .filter(visible)
    .map((node) => {
      const r = node.getBoundingClientRect();
      return {
        tag: node.tagName,
        text: node.textContent?.trim(),
        left: r.left,
        right: r.right,
        height: r.height,
      };
    });
  return {
    client_width: document.documentElement.clientWidth,
    scroll_width: document.documentElement.scrollWidth,
    body_client: document.body.clientWidth,
    body_scroll: document.body.scrollWidth,
    boxes,
    texts,
    controls,
  };
}
function checkGeometry(value: Awaited<ReturnType<typeof geometry>>, width: number) {
  expect(value.client_width).toBe(width);
  expect(value.scroll_width).toBeLessThanOrEqual(width + 1);
  expect(value.body_scroll).toBeLessThanOrEqual(value.body_client + 1);
  for (const box of value.boxes) {
    expect(box.left).toBeGreaterThanOrEqual(-1);
    expect(box.right).toBeLessThanOrEqual(width + 1);
    if (box.client > 0) expect(box.scroll).toBeLessThanOrEqual(box.client + 1);
  }
  for (const text of value.texts) {
    expect(text.left).toBeGreaterThanOrEqual(-1);
    expect(text.right).toBeLessThanOrEqual(width + 1);
  }
  for (const control of value.controls) {
    expect(control.height).toBeGreaterThanOrEqual(44);
    expect(control.left).toBeGreaterThanOrEqual(-1);
    expect(control.right).toBeLessThanOrEqual(width + 1);
  }
}

type WireCapture = {
  id: number;
  url: string;
  method: string;
  kind: string;
  planned_sha256: string | null;
  actual_sha256: string | null;
  actual_bytes: number | null;
  status: number | null;
  capture: 'pending' | 'actual_body' | 'failed';
  request_failed: boolean;
};
for (const [name, width, height] of [
  ['wide-1440', 1440, 900],
  ['wide-1280', 1280, 900],
  ['mobile', 390, 844],
  ['narrow-320', 320, 844],
] as const) {
  test(`closed first-fold prediction actual React client${width}`, async ({
    page,
    context,
  }, info) => {
    if (DIST === null) throw new Error('Exact owned initial-fold regression build required');
    test.info().annotations.push({
      type: 'boundary',
      description:
        'Closed synthetic wire fixture; not normal API, issuance, maturity, Worker, or financial-use evidence.',
    });
    await page.setViewportSize({ width, height });
    const service = currentClosedFixture();
    const row = service.rows[0];
    expect(row.use_review).not.toBeNull();
    const review = row.use_review!;
    expect(sha(Buffer.from(canonical(review.payload)))).toBe(review.review_hash);
    const url = `${ORIGIN}/?${new URLSearchParams({ page: 'strategies', prediction_release: service.release.id, prediction_scope: 'formal', prediction_mode: 'real' })}`;
    const releasePath = `/api/v1/strategies/releases/${service.release.id}`;
    const predictionPath = `/api/v1/predictions/releases/${service.release.id}`;
    const assetNames = await readdir(resolve(DIST, 'assets'));
    expect(assetNames.length + 1).toBe(31);
    const rejected: { code: string; method?: string; url?: string }[] = [];
    const errors: string[] = [];
    const captures: WireCapture[] = [];
    const byRequest = new WeakMap<Request, WireCapture>();
    const pending: Promise<void>[] = [];
    const controls: unknown[] = [];
    const geometries: unknown[] = [];
    const snapshots: unknown[] = [];
    let completed = false;
    const cleanup = { attempted: false, event_observed: false, call_returned: false };
    const documentId = randomUUID();
    let initialFold: unknown = null;
    await context.addInitScript(
      ({ id, initial }) =>
        Object.defineProperty(window, '__predictionClosedDocument', {
          value: Object.freeze({ id, initial_url: initial }),
          configurable: false,
        }),
      { id: documentId, initial: url },
    );
    context.on('serviceworker', () => rejected.push({ code: 'SERVICE_WORKER_REJECTED' }));
    page.on('pageerror', () => errors.push('PAGE_ERROR'));
    page.on('download', () => errors.push('UNEXPECTED_DOWNLOAD'));
    page.on('popup', () => errors.push('UNEXPECTED_POPUP'));
    page.on('request', (request) => {
      const capture: WireCapture = {
        id: captures.length + 1,
        url: request.url(),
        method: request.method(),
        kind: 'unclassified',
        planned_sha256: null,
        actual_sha256: null,
        actual_bytes: null,
        status: null,
        capture: 'pending',
        request_failed: false,
      };
      captures.push(capture);
      byRequest.set(request, capture);
      pending.push(
        (async () => {
          await writeFile(
            info.outputPath(`request-headers-${capture.id}.json`),
            JSON.stringify(await request.headersArray()),
            { flag: 'wx' },
          );
        })().catch(() => {
          errors.push('REQUEST_HEADERS_UNCONFIRMED');
        }),
      );
    });
    page.on('requestfailed', (request) => {
      const capture = byRequest.get(request);
      if (capture) {
        capture.request_failed = true;
        capture.capture = 'failed';
      }
      errors.push('REQUEST_FAILED');
    });
    page.on('response', (response) => {
      const capture = byRequest.get(response.request());
      if (!capture) {
        errors.push('UNBOUND_RESPONSE');
        return;
      }
      pending.push(
        (async () => {
          capture.status = response.status();
          const headers = await response.headersArray();
          await writeFile(
            info.outputPath(`response-headers-${capture.id}.json`),
            JSON.stringify(headers),
            { flag: 'wx' },
          );
          const bytes = await response.body();
          await writeFile(info.outputPath(`body-${capture.id}.bin`), bytes, { flag: 'wx' });
          capture.actual_bytes = bytes.length;
          capture.actual_sha256 = sha(bytes);
          expect(capture.status).toBe(200);
          expect(bytes.length).toBeGreaterThan(0);
          expect(capture.actual_sha256).toBe(capture.planned_sha256);
          capture.capture = 'actual_body';
        })().catch(() => {
          capture.capture = 'failed';
          errors.push('ACTUAL_BODY_UNCONFIRMED');
        }),
      );
    });
    const settle = async () => {
      let count = -1;
      while (count !== pending.length) {
        count = pending.length;
        await Promise.all(pending.slice());
      }
      await expect
        .poll(() =>
          captures.every((item) => item.capture === 'actual_body' && !item.request_failed),
        )
        .toBe(true);
      expect(rejected).toEqual([]);
      expect(errors).toEqual([]);
    };
    const counts = () =>
      Object.fromEntries(
        ['release', 'predictions', 'alerts', 'scans', 'monitor'].map((kind) => [
          kind,
          captures.filter((item) => item.kind === kind).length,
        ]),
      );
    await context.routeWebSocket('**/*', (socket) => {
      rejected.push({ code: 'WEBSOCKET_REJECTED' });
      socket.close();
    });
    await context.route('**/*', async (route) => {
      const request = route.request();
      const target = new URL(request.url());
      const capture = byRequest.get(request);
      const reject = async () => {
        rejected.push({
          code: 'OUTSIDE_CLOSED_GET_INVENTORY',
          method: request.method(),
          url: request.url(),
        });
        await route.abort('blockedbyclient');
      };
      if (
        !capture ||
        request.method() !== 'GET' ||
        target.origin !== ORIGIN ||
        target.hash ||
        target.username ||
        target.password
      )
        return reject();
      let bytes: Buffer;
      let contentType = 'application/json';
      if (request.url() === url) {
        capture.kind = 'document';
        bytes = await readFile(resolve(DIST, 'index.html'));
        contentType = 'text/html';
      } else if (
        target.pathname.startsWith('/assets/') &&
        !target.search &&
        assetNames.includes(target.pathname.slice(8))
      ) {
        const relative = target.pathname.slice(1);
        const filename = resolve(DIST, relative);
        if (
          !/^assets\/[A-Za-z0-9._-]+$/.test(relative) ||
          !filename.startsWith(DIST + sep) ||
          !MIME[extname(filename)]
        )
          return reject();
        capture.kind = 'asset';
        bytes = await readFile(filename);
        contentType = MIME[extname(filename)];
      } else if (
        (target.pathname === releasePath && !target.search) ||
        (target.pathname === predictionPath && query(target, { scope: 'formal', limit: '20' }))
      ) {
        capture.kind = target.pathname === releasePath ? 'release' : 'predictions';
        // The shared service covers prediction pages; exact release reads have
        // their own closed fixture, as in the existing focus-component tests.
        const response =
          capture.kind === 'release'
            ? new Response(JSON.stringify(service.release), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              })
            : await service.fetch(request.url(), { method: 'GET' });
        expect(response.status).toBe(200);
        bytes = Buffer.from(await response.arrayBuffer());
      } else {
        const checkedAt = new Date().toISOString();
        let value: unknown;
        if (
          target.pathname === '/api/v1/system/alerts' &&
          query(target, { scope: 'real', status: 'active', limit: '20' })
        ) {
          capture.kind = 'alerts';
          value = {
            scope: 'real',
            checked_at: checkedAt,
            coverage: [...modules.alerts.ALERT_COVERAGE],
            counts: { active: 0, waiting: 0, recovered: 0, closed: 0 },
            attention: modules.attention.testAttention([]),
            filtered_count: 0,
            items: [],
            next_cursor: null,
          };
        } else if (target.pathname === '/api/v1/system/scans' && query(target, { scope: 'real' })) {
          capture.kind = 'scans';
          value = modules.scans.scanFixture('real', checkedAt);
        } else if (
          target.pathname === '/api/v1/system/incident-monitor' &&
          query(target, { scope: 'real' })
        ) {
          capture.kind = 'monitor';
          value = modules.monitor.monitorFixture('real', checkedAt);
        } else return reject();
        bytes = Buffer.from(JSON.stringify(value));
      }
      capture.planned_sha256 = sha(bytes);
      await route.fulfill({
        status: 200,
        contentType,
        headers: { 'cache-control': 'no-store' },
        body: bytes,
      });
    });
    try {
      await page.goto(url, { waitUntil: 'domcontentloaded' });
      const panel = page.getByRole('region', { name: '策略预测记录', exact: true });
      const record = panel.getByRole('article', { name: `预测记录 ${row.id}`, exact: true });
      await expect(record).toBeVisible();
      await expect(panel.getByRole('article')).toHaveCount(1);
      await expect(record).toContainText(
        '当前已复核用途的独立界面夹具；不代表真实发行或到期结果。',
      );
      await settle();
      expect(counts()).toEqual({ release: 1, predictions: 1, alerts: 1, scans: 1, monitor: 1 });
      const before = await page.evaluate(() => ({
        inner: innerWidth,
        client: document.documentElement.clientWidth,
      }));
      if (before.client !== width) {
        expect(before.inner).toBe(width);
        const delta = before.inner - before.client;
        expect(delta).toBeGreaterThan(0);
        await page.setViewportSize({ width: width + delta, height });
      }
      expect(await page.evaluate(() => document.documentElement.clientWidth)).toBe(width);
      const witness = await page.evaluate(() => Reflect.get(window, '__predictionClosedDocument'));
      expect(witness).toEqual({ id: documentId, initial_url: url });
      // No scroll, focus, click, scrollIntoView or helper framing occurs before
      // these actual first-fold readings and the original viewport screenshot.
      const statistics = panel.getByLabel('完整预测快照统计', { exact: true });
      await expect(statistics.locator('dt')).toHaveText([
        '总记录',
        '已成熟',
        '有效可评估',
        '不可评价',
        '命中率',
      ]);
      await expect(statistics.locator('dd')).toHaveText(['1', '0', '0', '0', '—']);
      const maturity = record.getByText('成熟时点（UTC）', { exact: true }).locator('..');
      const maturityText =
        new Date(row.matures_at).toISOString().replace('T', ' ').slice(0, 16) + ' UTC';
      await expect(maturity).toContainText(maturityText);
      const heading = record.locator('.pr-record-heading');
      const date = heading.getByText(row.decision_date, { exact: true });
      const direction = heading.getByText('偏多', { exact: true });
      const status = heading.getByText('尚未成熟', { exact: true });
      const horizon = heading.getByText(
        `${row.start_date} → ${row.end_date} · ${row.target.horizon_sessions} 个交易日`,
        { exact: true },
      );
      const measure = async (locator: Locator) => {
        await expect(locator).toHaveCount(1);
        return locator.evaluate((element) => {
          const r = element.getBoundingClientRect();
          const at = document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2);
          const range = document.createRange();
          range.selectNodeContents(element);
          return {
            text: element.textContent?.trim(),
            left: r.left,
            right: r.right,
            top: r.top,
            bottom: r.bottom,
            width: r.width,
            height: r.height,
            hit: at === element || element.contains(at),
            text_rects: [...range.getClientRects()].map((box) => ({
              left: box.left,
              right: box.right,
              top: box.top,
              bottom: box.bottom,
            })),
          };
        });
      };
      const items = Object.fromEntries(
        await Promise.all(
          [
            ['statistics', statistics],
            ['heading', heading],
            ['date', date],
            ['direction', direction],
            ['status', status],
            ['horizon', horizon],
            ['maturity', maturity],
          ].map(async ([label, locator]) => [label, await measure(locator as Locator)]),
        ),
      );
      const initial = await page.evaluate(() => ({
        scroll_y: scrollY,
        viewport_height: innerHeight,
        client_width: document.documentElement.clientWidth,
        header_bottom: document.querySelector('.site-header')?.getBoundingClientRect().bottom ?? 0,
      }));
      initialFold = { ...initial, items };
      await writeFile(info.outputPath('initial-fold.json'), JSON.stringify(initialFold, null, 2), {
        flag: 'wx',
      });
      const coreBytes = await page.screenshot({
        path: info.outputPath(`firstfold-initial-${width}.png`),
        animations: 'disabled',
      });
      snapshots.push({
        phase: 'initial-no-scroll',
        bytes: coreBytes.length,
        sha256: sha(coreBytes),
      });
      await writeFile(info.outputPath('firstfold-initial.html'), await page.content(), {
        flag: 'wx',
      });
      const core = await panel.evaluate(geometry);
      geometries.push({ phase: 'initial-no-scroll', value: core });
      expect(initial.scroll_y).toBe(0);
      expect(initial.client_width).toBe(width);
      checkGeometry(core, width);
      if (width >= 1280) {
        expect(initial.viewport_height).toBe(900);
        for (const item of Object.values(items)) {
          expect(item.width).toBeGreaterThan(0);
          expect(item.height).toBeGreaterThan(0);
          expect(item.top).toBeGreaterThanOrEqual(initial.header_bottom);
          expect(item.bottom).toBeLessThanOrEqual(initial.viewport_height - 16);
          expect(item.left).toBeGreaterThanOrEqual(-1);
          expect(item.right).toBeLessThanOrEqual(width + 1);
          expect(item.hit).toBe(true);
          for (const text of item.text_rects) {
            expect(text.top).toBeGreaterThanOrEqual(initial.header_bottom);
            expect(text.bottom).toBeLessThanOrEqual(initial.viewport_height - 16);
            expect(text.left).toBeGreaterThanOrEqual(-1);
            expect(text.right).toBeLessThanOrEqual(width + 1);
          }
        }
      }
      // Both wide and narrow layouts retain natural source order: complete
      // cohort statistics, record and its append region, then the manual check.
      const preview = panel.getByRole('region', { name: '当前封存输入核对', exact: true });
      await expect(preview).toHaveCount(1);
      const order = await record.evaluate((element) => {
        const root = element.closest('section[aria-label="策略预测记录"]');
        const target = root?.querySelector('.pi-preview');
        return (
          !!target && !!(element.compareDocumentPosition(target) & Node.DOCUMENT_POSITION_FOLLOWING)
        );
      });
      expect(order).toBe(true);
      const beforeExpansion = counts();
      const outer = record.getByText('展开解释、时点与来源', { exact: true });
      controls.push({ name: 'record', ...(await hit(page, outer, width)) });
      await outer.click();
      await expect(outer.locator('..')).toHaveAttribute('open', '');
      const original = record.getByRole('region', { name: '本条用途复核', exact: true });
      await expect(original).toContainText('本条已冻结用途复核 · 个人本地方向研究');
      const inner = original.getByText('查看完整用途复核与原文回执', { exact: true });
      controls.push({ name: 'review', ...(await hit(page, inner, width)) });
      await inner.click();
      await expect(inner.locator('..')).toHaveAttribute('open', '');
      for (const raw of [
        review.review_hash,
        review.payload.contract,
        review.payload.reviewed_at,
        row.generated_at,
        review.payload.source_id,
        review.payload.source_evidence_hash,
        review.payload.purpose,
        review.payload.basis,
        review.payload.remaining_ambiguity,
      ])
        await expect(original.getByText(raw, { exact: true })).toBeVisible();
      await expect(original).toContainText(
        Object.entries(review.payload.scope)
          .map(([key, value]) => `${key}: ${String(value)}`)
          .join(' · '),
      );
      await expect(original).toContainText('此复核不是官方授权函');
      await expect(original).toContainText(
        '不包含公开托管、再分发、衍生导出、商业使用、下单或模拟执行',
      );
      const receipts = original.getByRole('list', { name: '用途复核原文回执', exact: true });
      await expect(receipts.getByRole('listitem')).toHaveCount(4);
      for (const document of review.payload.documents) {
        const item = receipts
          .getByRole('listitem')
          .filter({ has: page.getByText(document.name, { exact: true }) });
        for (const raw of [
          document.name,
          document.received_at,
          document.sha256,
          `${document.method} · ${document.byte_length} 字节`,
        ])
          await expect(item.getByText(raw, { exact: true })).toBeVisible();
        await expect(item.getByRole('link', { name: document.url, exact: true })).toHaveAttribute(
          'href',
          document.url,
        );
        await expect(item.getByRole('link', { name: document.url, exact: true })).toHaveText(
          document.url,
        );
      }
      for (const label of ['下载本条 JSON', '下载本条 CSV'])
        await expect(record.getByRole('button', { name: label, exact: true })).toBeDisabled();
      await settle();
      expect(counts()).toEqual(beforeExpansion);
      expect(service.calls).toHaveLength(1);
      expect(service.calls[0]).toMatchObject({
        path: predictionPath,
        context: null,
        cursor: null,
        scope: 'formal',
      });
      await frame(page, record);
      const expanded = await panel.evaluate(geometry);
      checkGeometry(expanded, width);
      geometries.push({ phase: 'expanded', value: expanded });
      const expandedBytes = await page.screenshot({
        path: info.outputPath(`closed-expanded-${width}.png`),
        fullPage: true,
        animations: 'disabled',
      });
      snapshots.push({
        phase: 'expanded',
        bytes: expandedBytes.length,
        sha256: sha(expandedBytes),
      });
      await writeFile(info.outputPath('closed-expanded.html'), await page.content(), {
        flag: 'wx',
      });
      await settle();
      expect(counts()).toEqual(beforeExpansion);
      expect(captures.filter((capture) => capture.kind === 'document')).toHaveLength(1);
      expect(page.url()).toBe(url);
      completed = true;
    } finally {
      cleanup.attempted = true;
      context.once('close', () => {
        cleanup.event_observed = true;
      });
      try {
        await context.close();
        cleanup.call_returned = true;
      } finally {
        let count = -1;
        while (count !== pending.length) {
          count = pending.length;
          await Promise.all(pending.slice());
        }
        await writeFile(
          info.outputPath('firstfold-fixture-proof.json'),
          JSON.stringify(
            {
              contract: 'prediction-firstfold-closed-built-react/v1',
              boundary:
                'Closed synthetic fixture only; not normal API, issuance, maturity, Worker or financial permission.',
              name,
              width,
              height,
              completed:
                completed &&
                cleanup.event_observed &&
                cleanup.call_returned &&
                !errors.length &&
                !rejected.length,
              fixture_row_sha256: sha(Buffer.from(canonical(row))),
              fixture_review_hash: review.review_hash,
              counts: counts(),
              document_id: documentId,
              initial_fold: initialFold,
              controls,
              geometries,
              snapshots,
              captures,
              rejected,
              errors,
              cleanup,
            },
            null,
            2,
          ),
          { flag: 'wx' },
        );
      }
    }
    expect(cleanup).toEqual({ attempted: true, event_observed: true, call_returned: true });
    expect(rejected).toEqual([]);
    expect(errors).toEqual([]);
  });
}
