import { expect, type Locator, type Page } from '@playwright/test';

/** Capture the document from its real origin, preserving sticky and fixed UI. */
export async function captureComparisonPage(page: Page, path: string): Promise<void> {
  await page.evaluate(() => window.scrollTo({ left: 0, top: 0, behavior: 'instant' }));
  await expect
    .poll(() =>
      page.evaluate(async () => {
        const header = document.querySelector('.site-header');
        if (!header) throw new Error('Comparison screenshot requires the real site header');
        const before = {
          x: window.scrollX,
          y: window.scrollY,
          height: document.documentElement.scrollHeight,
          headerTop: header.getBoundingClientRect().top,
        };
        // Scroll/layout reads update before Chromium necessarily commits its composited frame.
        // Wait through two actual rendering opportunities, without hiding or restyling the UI.
        await new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        );
        const headerRect = header.getBoundingClientRect();
        const hit = document.elementFromPoint(headerRect.width / 2, headerRect.top + 12);
        return {
          scrollX: window.scrollX,
          scrollY: window.scrollY,
          headerPinned: Math.abs(headerRect.top) <= 1 && headerRect.height > 0,
          headerUnobscured: hit !== null && header.contains(hit),
          stableFrame:
            before.x === window.scrollX &&
            before.y === window.scrollY &&
            before.height === document.documentElement.scrollHeight &&
            Math.abs(before.headerTop - headerRect.top) <= 1,
          noHorizontalOverflow: document.documentElement.scrollWidth <= window.innerWidth,
        };
      }),
    )
    .toEqual({
      scrollX: 0,
      scrollY: 0,
      headerPinned: true,
      headerUnobscured: true,
      stableFrame: true,
      noHorizontalOverflow: true,
    });
  await page.screenshot({ path, fullPage: true, animations: 'disabled' });
}

/** Capture an actual viewport after scrolling a section below the live header. */
export async function captureComparisonViewport(
  page: Page,
  target: Locator,
  path: string,
): Promise<void> {
  await expect(target).toBeVisible();
  await target.evaluate((element) => {
    const header = document.querySelector('.site-header');
    if (!header) throw new Error('Comparison screenshot requires the real site header');
    const headerHeight = header.getBoundingClientRect().height;
    window.scrollTo({
      left: 0,
      top: Math.max(0, window.scrollY + element.getBoundingClientRect().top - headerHeight - 16),
      behavior: 'instant',
    });
  });
  await expect
    .poll(() =>
      target.evaluate(async (element) => {
        const header = document.querySelector('.site-header');
        if (!header) throw new Error('Comparison screenshot requires the real site header');
        const beforeRect = element.getBoundingClientRect();
        const before = {
          x: window.scrollX,
          y: window.scrollY,
          height: document.documentElement.scrollHeight,
          headerTop: header.getBoundingClientRect().top,
          top: beforeRect.top,
          left: beforeRect.left,
          width: beforeRect.width,
          targetHeight: beforeRect.height,
        };
        await new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        );
        const headerRect = header.getBoundingClientRect();
        const rect = element.getBoundingClientRect();
        const x = rect.left + rect.width / 2;
        const y = rect.top + Math.min(12, rect.height / 2);
        const hit = document.elementFromPoint(x, y);
        const headerHit = document.elementFromPoint(
          headerRect.left + headerRect.width / 2,
          headerRect.top + Math.min(12, headerRect.height / 2),
        );
        return {
          headerPinned: Math.abs(headerRect.top) <= 1 && headerRect.height > 0,
          headerUnobscured: headerHit !== null && header.contains(headerHit),
          stableFrame:
            before.x === window.scrollX &&
            before.y === window.scrollY &&
            before.height === document.documentElement.scrollHeight &&
            Math.abs(before.headerTop - headerRect.top) <= 1 &&
            Math.abs(before.top - rect.top) <= 1 &&
            Math.abs(before.left - rect.left) <= 1 &&
            Math.abs(before.width - rect.width) <= 1 &&
            Math.abs(before.targetHeight - rect.height) <= 1,
          clearOfHeader: rect.top >= headerRect.bottom,
          topInsideViewport:
            rect.width > 0 &&
            rect.height > 0 &&
            rect.top >= 0 &&
            x >= 0 &&
            x < window.innerWidth &&
            y < window.innerHeight,
          topUnobscured: hit !== null && element.contains(hit),
          noHorizontalOverflow: document.documentElement.scrollWidth <= window.innerWidth,
        };
      }),
    )
    .toEqual({
      headerPinned: true,
      headerUnobscured: true,
      stableFrame: true,
      clearOfHeader: true,
      topInsideViewport: true,
      topUnobscured: true,
      noHorizontalOverflow: true,
    });
  await page.screenshot({ path, fullPage: false, animations: 'disabled' });
}
