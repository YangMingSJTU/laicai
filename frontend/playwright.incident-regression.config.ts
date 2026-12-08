import { defineConfig } from '@playwright/test';
import fullScansConfig from './playwright.full-scans.config';

// Reuse the existing fifty strict GET-only cases; never start a service or
// overwrite an earlier full-scans report, trace directory or screenshot set.
export default defineConfig({
  ...fullScansConfig,
  outputDir: '../artifacts/incident-regression-browser-20261016',
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/incident-regression-browser-20261016.xml' }],
  ],
});
