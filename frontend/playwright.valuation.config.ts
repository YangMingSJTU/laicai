import { defineConfig } from '@playwright/test';

// Dedicated opt-in real API serves frozen dist. No Vite or normal service port.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'valuation-live.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 30_000,
  reporter: 'list',
  use: {
    baseURL: 'http://127.0.0.1:8019',
    browserName: 'chromium',
    viewport: { width: 1440, height: 900 },
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
