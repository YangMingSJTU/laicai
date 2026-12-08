import { defineConfig } from '@playwright/test';
import original from './playwright.strategy-history-reading.config';

if (
  process.env.LAICAI_STRATEGY_HISTORY_READING_E2E === '1' &&
  process.env.LAICAI_STRATEGY_HISTORY_READING_DIAGNOSTIC !== '1'
)
  throw new Error('Explicit observation-only diagnostic opt-in required');

export default defineConfig({
  ...original,
  testDir: './diagnostics',
  testMatch: 'strategy-history-reading-diagnostic.spec.ts',
});
