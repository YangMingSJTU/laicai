import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from '@playwright/test';

const enabled = process.env.LAICAI_OPERATION_AUDIT_OFFLINE_E2E === '1';
const artifacts = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../artifacts');
const origin = process.env.LAICAI_OPERATION_AUDIT_ORIGIN;
const dist = process.env.LAICAI_OPERATION_AUDIT_DIST;
const output = process.env.LAICAI_OPERATION_AUDIT_OUTPUT;
function owned(value: string | undefined) {
  return !!value && path.isAbsolute(value) && path.resolve(value).startsWith(artifacts + path.sep);
}
if (
  enabled &&
  (!origin ||
    !/^http:\/\/127\.0\.0\.1:41[0-9]{2}$/.test(origin) ||
    !owned(dist) ||
    !/^[A-Za-z0-9_:/\\.-]+$/.test(dist!) ||
    !existsSync(path.join(dist!, 'index.html')) ||
    !owned(output) ||
    (!process.env.TEST_WORKER_INDEX && existsSync(output!)))
)
  throw new Error('Explicit owned dist/origin and fresh absolute operation-audit output required');

export default defineConfig({
  testDir: './e2e',
  testMatch: 'operation-audit-offline.spec.ts',
  outputDir: enabled
    ? path.join(output!, 'browser')
    : '../artifacts/operation-audit-offline-disabled',
  workers: 2,
  fullyParallel: false,
  retries: 0,
  forbidOnly: true,
  timeout: 30_000,
  globalTimeout: 180_000,
  expect: { timeout: 6_000 },
  reporter: enabled
    ? [['list'], ['json', { outputFile: path.join(output!, 'results.json') }]]
    : [['list']],
  use: {
    baseURL: origin ?? 'http://127.0.0.1:4174',
    browserName: 'chromium',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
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
        command: `"${process.execPath}" node_modules/vite/bin/vite.js preview --outDir "${dist}" --host 127.0.0.1 --port ${new URL(origin!).port} --strictPort`,
        url: origin!,
        reuseExistingServer: false,
        timeout: 15_000,
        stdout: 'pipe',
        stderr: 'pipe',
      }
    : undefined,
});
