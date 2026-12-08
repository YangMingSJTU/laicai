import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';
import previous from './playwright.market-strategy-offline.config';

const enabled = process.env.LAICAI_STRATEGY_HISTORY_LEGACY_E2E === '1';
const output = process.env.LAICAI_STRATEGY_HISTORY_LEGACY_OUTPUT;
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
if (
  !enabled ||
  !output ||
  !path.isAbsolute(output) ||
  !path.resolve(output).startsWith(artifacts + path.sep) ||
  (!process.env.TEST_WORKER_INDEX && existsSync(output))
)
  throw new Error('Explicit opt-in and fresh owned absolute strategy legacy output required');

// Keep the original closed .invalid fixture and every individual timeout/assertion.
// Only the unique artifact destination and structured reporters differ.
export default defineConfig({
  ...previous,
  outputDir: path.join(output, 'browser'),
  globalTimeout: 410_000,
  forbidOnly: true,
  reporter: [
    ['list'],
    ['json', { outputFile: path.join(output, 'results.json') }],
    ['junit', { outputFile: path.join(output, 'junit.xml') }],
  ],
});
