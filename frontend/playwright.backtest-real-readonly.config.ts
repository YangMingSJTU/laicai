import { defineConfig } from '@playwright/test';

// The parent owns this isolated real-input API and its already-built UI.
// Never start a server, Worker or fixture from this read-only acceptance suite.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'backtest-real-readonly.spec.ts',
  outputDir: '../artifacts/t14-real-backtest-readonly-20261011',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: 'list',
  timeout: 45_000,
  use: {
    baseURL: 'http://127.0.0.1:8030',
    browserName: 'chromium',
    viewport: { width: 1440, height: 900 },
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
