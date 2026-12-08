import { defineConfig } from '@playwright/test';

// Parent-owned isolated API and built assets only. No server, seed or Worker here.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'prediction-real-readonly.spec.ts',
  outputDir: '../artifacts/t22-real-prediction-readonly-20261011',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: 'list',
  timeout: 45_000,
  use: {
    baseURL: 'http://127.0.0.1:8030',
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
