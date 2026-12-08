import { defineConfig } from '@playwright/test';

// Parent-owned, already seeded TEST API. No webServer, database or Worker here.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'registered-bridge-readonly.spec.ts',
  outputDir: '../artifacts/registered-bridge-readonly-20261011',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: 'list',
  timeout: 90_000,
  use: {
    baseURL: 'http://127.0.0.1:8034',
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
    acceptDownloads: true,
  },
});
