import { defineConfig } from '@playwright/test';
import scansConfig from './playwright.system-scans.config';

// Existing loopback frontend, strict GET fixtures, no API/Worker startup.
export default defineConfig({
  ...scansConfig,
  testMatch: [
    'account-job-alerts.spec.ts',
    'system-alerts.spec.ts',
    'confirmation-alerts.spec.ts',
    'chart-failure-isolation.spec.ts',
  ],
  outputDir: '../artifacts/extended-alerts-browser-regression-20261016',
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/extended-alerts-browser-regression-20261016.xml' }],
  ],
});
