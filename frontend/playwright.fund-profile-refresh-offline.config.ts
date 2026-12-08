import { defineConfig } from '@playwright/test';

// Current built dist only; every request is fulfilled or blocked. No server,
// Worker, retained database or external source collection is started here.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'fund-profile-refresh-offline.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 30_000,
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/profile-refresh-offline-20261019.xml' }],
  ],
  outputDir: '../artifacts/profile-refresh-offline-20261019',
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
