import { defineConfig } from '@playwright/test';

// Pure built-dist UI fixtures: no HTTP listener, webServer or network fallback.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'monitor-v2-offline.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 30_000,
  reporter: 'list',
  outputDir: '../artifacts/monitor-v2-offline-20261019',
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
