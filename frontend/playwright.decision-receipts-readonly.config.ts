import { defineConfig } from '@playwright/test';

// Explicitly opt-in, GET-only checks against the already running isolated preview.
// No webServer, seed hook, process startup, database connection or Worker.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'decision-receipts-readonly.spec.ts',
  outputDir: '../artifacts/decision-receipts-readonly-20261011',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  forbidOnly: true,
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/decision-receipts-readonly-20261011.xml' }],
  ],
  timeout: 45_000,
  use: {
    baseURL: 'http://127.0.0.1:8036',
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
