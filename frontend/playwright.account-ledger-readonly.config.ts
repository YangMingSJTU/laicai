import { defineConfig } from '@playwright/test';

// Parent-owned API and built assets. No server, seed or Worker is launched here.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'account-ledger-readonly.spec.ts',
  outputDir: '../artifacts/account-ledger-readonly-20261011',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: 'list',
  timeout: 45_000,
  use: {
    baseURL: 'http://127.0.0.1:8032',
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
    acceptDownloads: true,
  },
});
