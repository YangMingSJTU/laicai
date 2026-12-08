import { defineConfig } from '@playwright/test';

// Connect only to the existing frontend. All business HTTP is strict GET mocks.
// No webServer, process startup, database, seed, acknowledgement or Worker hook.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'valuation-incident.spec.ts',
  outputDir: '../artifacts/valuation-incident-browser-20261016',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  forbidOnly: true,
  timeout: 45_000,
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/valuation-incident-browser-20261016.xml' }],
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
