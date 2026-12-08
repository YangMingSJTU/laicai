import { defineConfig } from '@playwright/test';

// Synthetic built assets and closed HTTP fixtures only: no listener or API.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'comparison-transitions-offline.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 30_000,
  reporter: 'list',
  outputDir: '../artifacts/comparison-transitions-offline-final2-20261021',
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
