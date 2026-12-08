import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, it } from 'vitest';
import type { Release } from '../strategies/api';
import {
  parseMarketStrategyDirectory,
  parseMarketStrategyHistory,
  parseMarketStrategySummary,
  type MarketStrategyPageOptions,
} from './market-strategy-api';

// Opt-in verification of actual normal-writer PG/ASGI responses, not UI fixtures.
// The dedicated backend suite captures public DTOs only in JUnit properties.
it.skipIf(process.env.LAICAI_MARKET_STRATEGY_CROSSSTACK !== '1')(
  'parses captured real PostgreSQL market-strategy DTOs with the production frontend boundary',
  () => {
    const source = readFileSync(
      resolve(
        process.cwd(),
        '../artifacts/market-strategy-selection-owned-pg-final-v2-20261019.xml',
      ),
      'utf8',
    );
    const xml = new DOMParser().parseFromString(source, 'application/xml');
    expect(xml.querySelector('parsererror')).toBeNull();
    const records = Array.from(
      xml.querySelectorAll('property[name="market_strategy_public_dto"]'),
    ).map(
      (node) =>
        JSON.parse(node.getAttribute('value')!) as {
          path: string;
          query: Record<string, string>;
          payload: unknown;
        },
    );
    expect(records.length).toBeGreaterThanOrEqual(20);
    const releases = new Map<string, Release>();
    const counts = { directory: 0, summary: 0, history: 0 };
    const options = (query: Record<string, string>): MarketStrategyPageOptions => ({
      instrumentId: query.instrument_id,
      scope: query.scope as 'real' | 'fixture',
      includeArchived: query.include_archived === 'true',
      ...(query.limit === undefined ? {} : { limit: Number(query.limit) }),
      ...(query.context === undefined ? {} : { context: query.context }),
      ...(query.cursor === undefined ? {} : { cursor: query.cursor }),
    });
    for (const record of records) {
      const match = /^\/api\/v1\/market-strategies\/([^/]+)$/.exec(record.path);
      if (!match) continue;
      const parsed = parseMarketStrategySummary(record.payload, {
        ...options(record.query),
        releaseId: match[1],
      });
      releases.set(parsed.release.id, parsed.release);
      counts.summary++;
    }
    for (const record of records) {
      if (record.path === '/api/v1/market-strategies') {
        parseMarketStrategyDirectory(record.payload, options(record.query));
        counts.directory++;
        continue;
      }
      const match = /^\/api\/v1\/market-strategies\/([^/]+)\/observations$/.exec(record.path);
      if (!match) continue;
      const release = releases.get(match[1]);
      expect(release, 'Captured history must have a real, exact release summary').toBeDefined();
      parseMarketStrategyHistory(
        record.payload,
        { ...options(record.query), releaseId: match[1] },
        release!,
      );
      counts.history++;
    }
    expect(counts.directory).toBeGreaterThanOrEqual(5);
    expect(counts.summary).toBeGreaterThanOrEqual(8);
    expect(counts.history).toBeGreaterThanOrEqual(5);
  },
);
