import { defineConfig } from '@playwright/test';
import scansConfig from './playwright.system-scans.config';

// Existing frontend only. All five suites refuse unmocked APIs and mutations.
export default defineConfig({
  ...scansConfig,
  testMatch: [
    'account-job-alerts.spec.ts',
    'system-alerts.spec.ts',
    'confirmation-alerts.spec.ts',
    'chart-failure-isolation.spec.ts',
    'extended-alerts.spec.ts',
  ],
  outputDir: '../artifacts/decision-window-browser-regression-20261016',
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/decision-window-browser-regression-20261016.xml' }],
  ],
});
