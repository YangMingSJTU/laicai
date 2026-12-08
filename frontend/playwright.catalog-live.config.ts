import { defineConfig } from '@playwright/test';

// This suite owns only a finite, isolated API on 8031; no Vite or Worker startup.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'catalog-live.spec.ts',
  outputDir: '../artifacts/t23-catalog-live-20261011',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: 'list',
  timeout: 45_000,
  use: {
    baseURL: 'http://127.0.0.1:8031',
    browserName: 'chromium',
    viewport: { width: 1440, height: 900 },
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
