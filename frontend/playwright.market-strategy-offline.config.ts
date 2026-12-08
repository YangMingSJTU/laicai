import { defineConfig } from '@playwright/test';

// Pure built-dist fixtures. Every asset is fulfilled before the closed API
// fixture dispatcher; there is no webServer, listening API or network fallback.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'market-strategy-offline.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 30_000,
  reporter: 'list',
  outputDir: '../artifacts/market-strategy-offline-20261019',
  use: {
    baseURL: 'https://laicai.invalid',
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
