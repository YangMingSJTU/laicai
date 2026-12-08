import { defineConfig } from '@playwright/test';

// Existing frontend only. No webServer, API, Worker, or process startup hooks.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'system-alerts.spec.ts',
  outputDir: '../artifacts/system-alerts-browser-20261012',
  fullyParallel: false,
  forbidOnly: true,
  retries: 0,
  workers: 1,
  timeout: 45_000,
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/system-alerts-browser-20261012.xml' }],
  ],
  use: {
    baseURL: 'http://127.0.0.1:5173',
    browserName: 'chromium',
    viewport: { width: 1440, height: 900 },
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
