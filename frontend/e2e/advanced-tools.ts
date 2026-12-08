import { expect, type Page } from '@playwright/test';

/** Keep legacy research/simulation journeys explicit under the compact navigation. */
export async function openAdvancedTools(page: Page) {
  const tools = page.getByRole('navigation', { name: '主导航' }).locator('details.advanced-tools');
  await expect(tools).toBeVisible();
  if ((await tools.getAttribute('open')) === null) await tools.locator('summary').click();
}
