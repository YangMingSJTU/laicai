import { defineConfig } from '@playwright/test';
import baseConfig from './playwright.config';

// Regression against an already-running local preview only. Missing service fails;
// never let a smoke test start/restart the daily preview, API or a Worker.
export default defineConfig({
  ...baseConfig,
  webServer: undefined,
  retries: 0,
  forbidOnly: true,
  outputDir: '../artifacts/fund-distributions-browser-regression-20261011',
  reporter: [
    ['list'],
    ['junit', { outputFile: '../artifacts/fund-distributions-browser-regression-20261011.xml' }],
  ],
});
