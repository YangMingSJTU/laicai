import { defineConfig } from '@playwright/test';

// No webServer and no listener: every navigation, asset and API is fulfilled by
// the spec. This is a synthetic UI check, not live API/service acceptance.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'task-transitions-offline.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 30_000,
  reporter: 'list',
  outputDir: '../artifacts/task-transitions-offline-20261019',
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
