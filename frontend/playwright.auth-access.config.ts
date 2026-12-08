import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const output = process.env.LAICAI_AUTH_ACCESS_OUTPUT;
const enabled = process.env.LAICAI_AUTH_ACCESS_E2E === '1';
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
if (
  enabled &&
  (!output || !path.isAbsolute(output) || !path.resolve(output).startsWith(artifacts + path.sep))
)
  throw new Error('ACCESS_ACCEPTANCE_OUTPUT_REQUIRED');

export default defineConfig({
  testDir: './e2e',
  testMatch: 'auth-access-live.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 30_000,
  globalTimeout: 60_000,
  outputDir: enabled ? output! : '../artifacts/auth-access-browser-disabled',
  reporter: enabled ? [['./e2e/auth-access-reporter.cjs']] : [['list']],
  use: {
    baseURL: 'http://127.0.0.1:8047',
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    trace: 'off',
    video: 'off',
    screenshot: 'off',
  },
  projects: [
    { name: 'desktop', use: { viewport: { width: 1440, height: 900 } } },
    { name: 'tablet', use: { viewport: { width: 1024, height: 900 } } },
    { name: 'mobile', use: { viewport: { width: 390, height: 844 } } },
    { name: 'narrow', use: { viewport: { width: 320, height: 720 } } },
  ],
});
