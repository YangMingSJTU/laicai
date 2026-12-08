import { defineConfig } from '@playwright/test';

// Built dist only. Every request is fulfilled or blocked; no listener,
// webServer, external fetch, database or background process is started.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'fund-profile-offline.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 30_000,
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/fund-profiles-offline-20261019.xml' }],
  ],
  outputDir: '../artifacts/fund-profiles-offline-20261019',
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
