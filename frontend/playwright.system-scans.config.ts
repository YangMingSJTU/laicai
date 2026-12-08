import { defineConfig } from '@playwright/test';

// Existing frontend with strict GET fixtures only; never start API or Worker.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'system-alerts.spec.ts',
  outputDir: '../artifacts/system-scans-browser-accepted-20261013',
  fullyParallel: false,
  forbidOnly: true,
  retries: 0,
  workers: 1,
  timeout: 45_000,
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/system-scans-browser-accepted-20261013.xml' }],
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
