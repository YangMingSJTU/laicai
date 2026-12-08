import { defineConfig } from '@playwright/test';

// Existing isolated acceptance server only; never starts the user's daily preview.
export default defineConfig({
  testDir: './e2e',
  testIgnore: '**/*-live.spec.ts',
  outputDir: 'test-results/comparison-mock',
  fullyParallel: true,
  forbidOnly: true,
  retries: 0,
  workers: 3,
  reporter: 'list',
  timeout: 30_000,
  use: {
    baseURL: 'http://127.0.0.1:8022',
    browserName: 'chromium',
    viewport: { width: 1440, height: 900 },
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
