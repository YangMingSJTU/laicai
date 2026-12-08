import { defineConfig } from '@playwright/test';

// Existing frontend only. No webServer, API/Worker start, seed or database hooks.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'incident-monitor.spec.ts',
  outputDir: '../artifacts/incident-monitor-browser-20261016',
  workers: 1,
  fullyParallel: false,
  retries: 0,
  forbidOnly: true,
  timeout: 45_000,
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/incident-monitor-browser-20261016.xml' }],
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
