import { defineConfig } from '@playwright/test';

// Opt-in against the retained, already running read-only TEST preview only.
// No webServer, setup hook, database driver, seed operation or Worker.
export default defineConfig({
  testDir: './e2e',
  testMatch: 'current-chain-readonly.spec.ts',
  outputDir: '../artifacts/current-account-chain-readonly-20261011',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  forbidOnly: true,
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/current-account-chain-readonly-20261011.xml' }],
  ],
  timeout: 60_000,
  use: {
    baseURL: 'http://127.0.0.1:8037',
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
});
