import { defineConfig } from '@playwright/test';

// Explicit external TEST-only read server; never start Vite, a worker, or the normal API.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'comparison-live.spec.ts',
  outputDir: 'test-results/comparison-live',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 45_000,
  reporter: 'list',
  use: {
    baseURL: 'http://127.0.0.1:8022',
    browserName: 'chromium',
    viewport: { width: 1440, height: 900 },
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
    acceptDownloads: true,
  },
});
