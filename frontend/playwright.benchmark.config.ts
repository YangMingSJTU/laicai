import { defineConfig } from '@playwright/test';

// An explicit TEST-only helper serves frozen dist; never launch Vite or the normal API.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'benchmark-live.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 30_000,
  reporter: 'list',
  use: {
    baseURL: 'http://127.0.0.1:8021',
    browserName: 'chromium',
    viewport: { width: 1440, height: 900 },
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
