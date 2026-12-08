import { defineConfig } from '@playwright/test';

// Only an explicitly isolated helper serves frozen dist on 8020. No Vite.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'corporate-live.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 30_000,
  reporter: 'list',
  use: {
    baseURL: 'http://127.0.0.1:8020',
    browserName: 'chromium',
    viewport: { width: 1440, height: 900 },
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
