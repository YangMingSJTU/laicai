import { defineConfig } from '@playwright/test';

// Attach only to the existing frontend. No webServer, API, seed or Worker hooks.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'decision-window-alerts.spec.ts',
  outputDir: '../artifacts/decision-window-alerts-browser-20261016',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  forbidOnly: true,
  timeout: 45_000,
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/decision-window-alerts-browser-20261016.xml' }],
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
