import { defineConfig } from '@playwright/test';
import scansConfig from './playwright.system-scans.config';

// Existing frontend only: strict synthetic GETs; no webServer/API/Worker launch.
export default defineConfig({
  ...scansConfig,
  testMatch: [
    'system-alerts.spec.ts',
    'confirmation-alerts.spec.ts',
    'account-job-alerts.spec.ts',
    'extended-alerts.spec.ts',
    'decision-window-alerts.spec.ts',
    'chart-failure-isolation.spec.ts',
  ],
  outputDir: '../artifacts/full-scans-browser-20261016',
  reporter: [['list'], ['junit', { outputFile: '../artifacts/full-scans-browser-20261016.xml' }]],
});
