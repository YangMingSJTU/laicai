import { defineConfig } from '@playwright/test';

// Serve the already-built frontend through the isolated API. Do not start Vite or port 8000.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'confirmation-live.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 30_000,
  reporter: 'list',
  use: {
    baseURL: 'http://127.0.0.1:8017',
    browserName: 'chromium',
    viewport: { width: 1440, height: 900 },
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
