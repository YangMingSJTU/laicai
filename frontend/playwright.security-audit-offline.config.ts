import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';
import { OFFLINE_ORIGIN } from './e2e/offline-origin';

const enabled = process.env.LAICAI_SECURITY_AUDIT_E2E === '1';
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
const output = process.env.LAICAI_SECURITY_AUDIT_OUTPUT;
if (
  enabled &&
  (!output ||
    !path.isAbsolute(output) ||
    !path.resolve(output).startsWith(artifacts + path.sep) ||
    (!process.env.TEST_WORKER_INDEX && existsSync(output)))
)
  throw new Error('Fresh owned absolute security-audit output required');

export default defineConfig({
  testDir: './e2e',
  testMatch: 'security-audit-offline.spec.ts',
  outputDir: enabled
    ? path.join(output!, 'browser')
    : '../artifacts/security-audit-offline-disabled',
  workers: 2,
  fullyParallel: false,
  retries: 0,
  forbidOnly: true,
  timeout: 45_000,
  globalTimeout: 240_000,
  expect: { timeout: 6_000 },
  reporter: enabled
    ? [
        ['list'],
        ['json', { outputFile: path.join(output!, 'results.json') }],
        ['junit', { outputFile: path.join(output!, 'junit.xml') }],
      ]
    : [['list']],
  use: {
    baseURL: OFFLINE_ORIGIN,
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
    // Exercise actual native non-overlay scrollbars, not a 305px stand-in.
    launchOptions: {
      ignoreDefaultArgs: ['--hide-scrollbars'],
      args: ['--disable-features=OverlayScrollbar,OverlayScrollbars,FluentOverlayScrollbar'],
    },
  },
  projects: [
    { name: 'desktop', use: { viewport: { width: 1440, height: 900 } } },
    { name: 'tablet', use: { viewport: { width: 1024, height: 768 } } },
    { name: 'mobile', use: { viewport: { width: 390, height: 844 } } },
    { name: 'classic-320', use: { viewport: { width: 320, height: 844 } } },
  ],
  webServer: enabled
    ? {
        command: `"${process.execPath}" node_modules/vite/bin/vite.js preview --host 127.0.0.1 --port ${new URL(OFFLINE_ORIGIN).port} --strictPort`,
        url: OFFLINE_ORIGIN,
        reuseExistingServer: false,
        timeout: 15_000,
        stdout: 'pipe',
        stderr: 'pipe',
      }
    : undefined,
});
