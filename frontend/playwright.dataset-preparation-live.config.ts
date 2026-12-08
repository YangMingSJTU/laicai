import { existsSync, lstatSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const enabled = process.env.LAICAI_DATASET_PREPARATION_LIVE_E2E === '1';
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
const output = process.env.LAICAI_DATASET_PREPARATION_BROWSER_OUTPUT;
const manifest = process.env.LAICAI_DATASET_PREPARATION_BROWSER_MANIFEST;
if (
  enabled &&
  (process.env.LAICAI_E2E_DATABASE_ISOLATED !== '1' ||
    !output ||
    !manifest ||
    [output, manifest].some(
      (value) => !path.isAbsolute(value) || !path.resolve(value).startsWith(artifacts + path.sep),
    ) ||
    !existsSync(manifest) ||
    !lstatSync(manifest).isFile() ||
    lstatSync(manifest).isSymbolicLink() ||
    (!process.env.TEST_WORKER_INDEX && existsSync(output)))
)
  throw new Error('Owned TEST manifest and fresh dataset-preparation output required');

export default defineConfig({
  testDir: './e2e',
  testMatch: 'dataset-preparation-live.spec.ts',
  outputDir: enabled
    ? path.join(output!, 'browser')
    : '../artifacts/dataset-preparation-live-disabled',
  workers: 1,
  fullyParallel: false,
  retries: 0,
  forbidOnly: true,
  timeout: 30_000,
  expect: { timeout: 6_000 },
  reporter: enabled
    ? [
        ['list'],
        ['json', { outputFile: path.join(output!, 'results.json') }],
        ['junit', { outputFile: path.join(output!, 'junit.xml') }],
      ]
    : [['list']],
  use: {
    baseURL: 'http://127.0.0.1:8053',
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    // Trace's extra network observer reproducibly loses this streamed fetch
    // body on the current browser. Original HTTP bytes and PNGs remain required.
    trace: 'off',
  },
  projects: [
    { name: 'desktop', use: { viewport: { width: 1440, height: 900 } } },
    { name: 'tablet', use: { viewport: { width: 1024, height: 768 } } },
    { name: 'mobile', use: { viewport: { width: 390, height: 844 } } },
    { name: 'narrow-320', use: { viewport: { width: 320, height: 844 } } },
  ],
});
