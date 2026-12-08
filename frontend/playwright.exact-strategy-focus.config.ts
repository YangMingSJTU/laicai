import { defineConfig } from '@playwright/test';

// Existing local preview only: no webServer, seed, Worker or database hooks.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'exact-strategy-focus.spec.ts',
  outputDir: '../artifacts/exact-strategy-focus-browser-20261016',
  workers: 1,
  fullyParallel: false,
  retries: 0,
  forbidOnly: true,
  timeout: 45_000,
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/exact-strategy-focus-browser-20261016.xml' }],
  ],
  use: {
    baseURL: 'http://127.0.0.1:5173',
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
