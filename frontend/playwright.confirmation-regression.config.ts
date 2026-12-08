import { defineConfig } from '@playwright/test';
import scansConfig from './playwright.system-scans.config';

// Existing frontend, strict GET fixtures only; no service or database hooks.
export default defineConfig({
  ...scansConfig,
  outputDir: '../artifacts/confirmation-alerts-regression-20261016',
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/confirmation-alerts-regression-20261016.xml' }],
  ],
});
