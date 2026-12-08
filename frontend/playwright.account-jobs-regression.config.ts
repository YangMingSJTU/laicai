import { defineConfig } from '@playwright/test';
import scansConfig from './playwright.system-scans.config';

// Only strict GET fixture suites on the existing frontend; no live API hooks.
export default defineConfig({
  ...scansConfig,
  testMatch: [
    'account-job-alerts.spec.ts',
    'system-alerts.spec.ts',
    'confirmation-alerts.spec.ts',
    'chart-failure-isolation.spec.ts',
  ],
  outputDir: '../artifacts/account-job-alerts-browser-accepted-20261016',
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/account-job-alerts-browser-accepted-20261016.xml' }],
  ],
});
