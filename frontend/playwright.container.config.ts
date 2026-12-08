import { defineConfig } from '@playwright/test';

// Externally started, isolated Compose project. This suite owns no service process.
export default defineConfig({
  testDir: './e2e',
  testMatch: ['container-live.spec.ts'],
  outputDir: 'artifacts/t02-container20261002/browser-results',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  forbidOnly: true,
  timeout: 45_000,
  reporter: [
    ['list'],
    ['json', { outputFile: 'artifacts/t02-container20261002/browser-report.json' }],
  ],
  use: {
    baseURL: 'http://127.0.0.1:8024',
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
