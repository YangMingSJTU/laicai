/** Original owned-PG ASGI bytes, not live TCP, browser or Worker evidence. */
import { createHash } from 'node:crypto';
import { lstatSync, readFileSync, realpathSync } from 'node:fs';
import { isAbsolute, relative, resolve } from 'node:path';
import { expect, it } from 'vitest';
import { FUND_CASH_YIELD_ID } from './fund-cash-yield-api';
import { parseFundCashRefresh } from './fund-cash-refresh-api';

it.skipIf(process.env.LAICAI_FUND_CASH_REFRESH_CROSSSTACK !== '1')(
  'admits all eight original owned-PG ASGI states without changing their clocks or identities',
  () => {
    const supplied = process.env.LAICAI_FUND_CASH_REFRESH_CAPTURE;
    expect(typeof supplied).toBe('string');
    expect(isAbsolute(supplied!)).toBe(true);
    const root = realpathSync(resolve(process.cwd(), '../artifacts'));
    const output = realpathSync(supplied!);
    expect(lstatSync(supplied!).isSymbolicLink()).toBe(false);
    expect(isAbsolute(relative(root, output))).toBe(false);
    expect(relative(root, output)).toMatch(/^fund-cash-recovery-pg-[a-f0-9]{32}$/);
    const read = (phase: string, name: string) => {
      const directory = resolve(output, phase),
        file = resolve(directory, name);
      expect(lstatSync(directory).isSymbolicLink()).toBe(false);
      expect(lstatSync(file).isSymbolicLink()).toBe(false);
      expect(realpathSync(file)).toBe(file);
      const bytes = readFileSync(file);
      expect(bytes.length).toBeGreaterThan(0);
      expect(bytes.length).toBeLessThanOrEqual(256 * 1024);
      return bytes;
    };
    const phases = [
      'empty',
      'pending',
      'unconfirmed',
      'scheduled',
      'disabled-near-next',
      'due',
      'consumed-success',
      'later-ordinary',
    ];
    const values = phases.map((phase) => {
      const bytes = read(phase, 'response.body');
      const stage = JSON.parse(read(phase, 'stage.json').toString('utf8'));
      expect(stage).toMatchObject({
        contract: 'fund-cash-recovery-asgi-stage/v1',
        phase,
        transport: 'in-process-asgi',
        tcp: false,
        worker: false,
        source_child: false,
        status_code: 200,
        complete_database_fingerprint_unchanged: true,
        body_bytes: bytes.length,
        body_sha256: createHash('sha256').update(bytes).digest('hex'),
      });
      const headers = JSON.parse(read(phase, 'response-headers.json').toString('utf8'));
      expect(headers).toContainEqual(['cache-control', 'no-store']);
      const before = JSON.parse(read(phase, 'before.json').toString('utf8'));
      const after = JSON.parse(read(phase, 'after.json').toString('utf8'));
      expect(after).toEqual(before);
      const raw = JSON.parse(bytes.toString('utf8'));
      const value = parseFundCashRefresh(raw, FUND_CASH_YIELD_ID);
      expect(value).toBe(raw);
      expect(Date.parse(value.checked_at)).toBe(Date.parse(stage.synthetic_checked_at));
      expect(value.collection_enabled).toBe(stage.collection_enabled);
      expect(createHash('sha256').update(read(phase, 'response.body')).digest('hex')).toBe(
        stage.body_sha256,
      );
      return value;
    });
    expect(values.map((value) => [value.state, value.recovery?.state ?? null])).toEqual([
      ['not_recorded', null],
      ['in_progress', null],
      ['unconfirmed', null],
      ['unconfirmed', 'scheduled'],
      ['disabled', 'scheduled'],
      ['unconfirmed', 'due'],
      ['scheduled', 'consumed'],
      ['scheduled', 'consumed'],
    ]);
    expect(values[4].expires_at).toBe(values[4].recovery!.next_attempt_at);
    expect(values[6].recovery).toEqual(values[7].recovery);
    expect(values[6].current_attempt_id).toBe(values[6].recovery!.new_attempt_id);
    expect(values[7].current_attempt_id).not.toBe(values[6].current_attempt_id);
    expect(values[7].current_attempt_id).not.toBe(values[6].recovery!.original_attempt_id);
    expect(
      values
        .slice(1, 6)
        .every((value) => value.last_finished_at === null && value.next_attempt_at === null),
    ).toBe(true);
  },
);
