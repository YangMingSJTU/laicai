import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, it } from 'vitest';
import {
  parseStockQuery,
  STOCK_QUERY_ID,
  STOCK_QUERY_SCOPE_HASH,
  type StockQueryPage,
} from './stock-distribution-query-api';
import { queryDigest, queryMetadata } from './stock-distribution-query.test-support';

it.skipIf(process.env.LAICAI_STOCK_DISTRIBUTION_QUERY_CROSSSTACK !== '1')(
  'admits actual owned-PG HTTP pages and independently reconstructs source, proof and cursor digests',
  () => {
    const xml = new DOMParser().parseFromString(
      readFileSync(
        resolve(process.cwd(), '../artifacts/stock-distribution-query-http-pg-20261020.xml'),
        'utf8',
      ),
      'application/xml',
    );
    expect(xml.querySelector('parsererror')).toBeNull();
    for (const suite of xml.querySelectorAll('testsuite'))
      for (const key of ['failures', 'errors', 'skipped'])
        expect(Number(suite.getAttribute(key))).toBe(0);
    const captures = Array.from(
      xml.querySelectorAll('property[name="stock_distribution_query_public_dto"]'),
    ).map(
      (node) =>
        JSON.parse(node.getAttribute('value')!) as {
          path: string;
          query: Record<string, string>;
          payload: unknown;
        },
    );
    expect(captures.length).toBeGreaterThanOrEqual(7);
    const groups = new Map<
      string,
      Map<number, { payload: unknown; query: Record<string, string> }>
    >();
    let empty = 0;
    for (const entry of captures) {
      expect(entry.path).toBe(`/api/v1/instruments/${STOCK_QUERY_ID}/stock-distributions`);
      const raw = entry.payload as StockQueryPage;
      if (raw.data_mode !== 'real') {
        expect(parseStockQuery(raw, STOCK_QUERY_ID).data_mode).toBe('unavailable');
        empty++;
        continue;
      }
      const pages = groups.get(raw.context.receipt_id) ?? new Map();
      pages.set(raw.context.offset, entry);
      groups.set(raw.context.receipt_id, pages);
    }
    expect(empty).toBeGreaterThan(0);
    expect(groups.size).toBeGreaterThanOrEqual(3);
    const snapshots = new Map<string, string>();
    for (const [receiptId, entries] of groups) {
      const ordered = [...entries.values()].sort(
        (a, b) =>
          (a.payload as StockQueryPage).context.offset -
          (b.payload as StockQueryPage).context.offset,
      );
      let previous: StockQueryPage | undefined;
      const pages: StockQueryPage[] = [];
      for (const entry of ordered) {
        const limit = Number(entry.query.limit ?? 5);
        const result = parseStockQuery(
          entry.payload,
          STOCK_QUERY_ID,
          limit,
          previous ? { cursor: entry.query.cursor, previous } : undefined,
        );
        expect(result.data_mode).toBe('real');
        if (result.data_mode !== 'real') throw new Error('Expected full captured page');
        pages.push(result);
        previous = result;
        expect(result.context.query_scope_hash).toBe(STOCK_QUERY_SCOPE_HASH);
        if (result.next_cursor) {
          const cursor = JSON.parse(Buffer.from(result.next_cursor, 'base64url').toString('utf8'));
          const { checksum, ...body } = cursor;
          expect(queryDigest(body)).toBe(checksum);
          expect(body.receipt_id).toBe(receiptId);
          expect(body.offset).toBe(result.context.offset + result.items.length);
        }
      }
      const first = pages[0];
      const rows = pages.flatMap((p) => p.items);
      expect(rows).toHaveLength(first.snapshot.total_reported);
      expect(pages.at(-1)?.next_cursor).toBeNull();
      expect(rows.map((row) => row.position)).toEqual(
        Array.from({ length: rows.length }, (_, i) => i + 1),
      );
      const records = rows.map(({ status, implementation_status, payment_status, ...record }) => {
        expect([status, implementation_status, payment_status]).toEqual([
          'reported',
          'unverified',
          'unverified',
        ]);
        return record;
      });
      const source = {
        contract: first.snapshot.source_contract,
        parser_version: first.snapshot.parser_version,
        instrument_id: first.instrument_id,
        query_scope: first.snapshot.query_scope,
        started_at: first.receipt.started_at,
        completed_at: first.receipt.completed_at,
        total_reported: first.snapshot.total_reported,
        records,
        rounds: first.receipt.rounds.map((round) => ({
          number: round.number,
          pages: round.pages.map((proof) => {
            expect(queryDigest(queryMetadata(proof.page_no, proof.total))).toBe(
              proof.metadata_digest,
            );
            return { ...proof, records: records.slice((proof.page_no - 1) * 5, proof.page_no * 5) };
          }),
        })),
        listing_complete_for_query: true,
        economic_history_complete: 'unverified',
        ttm_coverage: 'unverified',
        ttm_cash_per_share: null,
        ttm_yield: null,
        server_snapshot_atomicity: 'unverified',
      };
      const facts = Object.fromEntries(
        Object.entries(source).filter(
          ([key]) => !['started_at', 'completed_at', 'rounds'].includes(key),
        ),
      );
      const semantic = queryDigest({
        ...facts,
        page_metadata: first.receipt.rounds[0].pages.map((p) => ({
          page_no: p.page_no,
          metadata_digest: p.metadata_digest,
        })),
      });
      expect(semantic).toBe(first.context.snapshot_id);
      expect(queryDigest({ ...source, semantic_digest: semantic })).toBe(receiptId);
      expect(
        queryDigest({
          contract: 'stock-distribution-query-scope/v1',
          instrument_id: STOCK_QUERY_ID,
          source_contract: source.contract,
          parser_version: source.parser_version,
          query_scope: source.query_scope,
        }),
      ).toBe(STOCK_QUERY_SCOPE_HASH);
      const original = JSON.stringify(first.snapshot);
      if (snapshots.has(semantic)) expect(original).toBe(snapshots.get(semantic));
      else snapshots.set(semantic, original);
    }
    expect(snapshots.size).toBeLessThan(groups.size); // unchanged facts really have a distinct later receipt.
  },
);
