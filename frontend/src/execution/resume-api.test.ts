import { describe, expect, it } from 'vitest';
import { parseAccount, parseResumeCheck } from './accounts-api';
import { accountFixture, resumeFixture } from './accounts.test-support';
describe('resume response trust boundary', () => {
  it('accepts ready and explicit blocked contracts', () => {
    const account = accountFixture();
    expect(parseResumeCheck(resumeFixture(account), account, 'fixture').status).toBe('ready');
    expect(parseResumeCheck(resumeFixture(account, false), account, 'fixture').resume_allowed).toBe(
      false,
    );
  });
  it.each([
    ['account_id', 'other'],
    ['instrument_id', 'TEST:OTHER'],
    ['data_mode', 'real'],
    ['revision', '3'],
    ['revision', 4],
    ['checked_at', '2026-09-20T08:00:00'],
    ['checked_at', '2026-09-20T16:00:00+08:00'],
    ['valid_until', null],
    ['valid_until', '2026-09-20T07:59:59Z'],
    ['resume_allowed', 'true'],
    ['resume_allowed', false],
    ['status', 'passed'],
    ['check_id', 'not-a-hash'],
    ['check_id', null],
    ['first_decision', null],
    ['reasons', [{ category: 'data', code: 'BLOCKED', message: 'No data' }]],
  ])('rejects untrusted ready field %s=%s', (key, value) => {
    const account = accountFixture();
    const report = { ...resumeFixture(account), [key]: value };
    expect(() => parseResumeCheck(report, account, 'fixture')).toThrow();
  });
  it('does not allow fixture checks under real scope', () => {
    const account = accountFixture();
    expect(() => parseResumeCheck(resumeFixture(account), account, 'real')).toThrow();
  });
  it.each([1, 3_600_000])('rejects an expiry %s ms beyond the first close', (offset) => {
    const account = accountFixture();
    const report = resumeFixture(account);
    report.valid_until = new Date(
      Date.parse(report.first_decision!.closes_at) + offset,
    ).toISOString();
    expect(() => parseResumeCheck(report, account, 'fixture')).toThrow();
  });
  it('accepts the current server contract expiring exactly at the first close', () => {
    const account = accountFixture();
    const report = resumeFixture(account);
    report.valid_until = report.first_decision!.closes_at;
    expect(parseResumeCheck(report, account, 'fixture')).toEqual(report);
  });
  it.each(['closes_at', 'window_start', 'window_end', 'opens_at', 'execution_closes_at'])(
    'rejects naive first decision field %s',
    (key) => {
      const account = accountFixture();
      const report = resumeFixture(account);
      Object.assign(report.first_decision!, { [key]: '2026-09-21T07:00:00' });
      expect(() => parseResumeCheck(report, account, 'fixture')).toThrow();
    },
  );
  it('rejects reversed or equal first decision boundaries', () => {
    const account = accountFixture();
    const report = resumeFixture(account);
    report.first_decision!.window_start = report.first_decision!.closes_at;
    expect(() => parseResumeCheck(report, account, 'fixture')).toThrow();
  });
  it.each([
    ['resume_allowed', true],
    ['check_id', 'e'.repeat(64)],
    ['valid_until', '2026-09-20T09:00:00Z'],
    ['first_decision', resumeFixture().first_decision],
    ['reasons', []],
    ['reasons', [{ category: 'account', code: 1, message: 'Blocked' }]],
  ])('rejects blocked contract contradiction %s', (key, value) => {
    const account = accountFixture();
    expect(() =>
      parseResumeCheck({ ...resumeFixture(account, false), [key]: value }, account, 'fixture'),
    ).toThrow();
  });
  it('requires an explicit null schedule and rejects unknown/malformed schedules', () => {
    const account = accountFixture() as unknown as Record<string, unknown>;
    delete account.decision_schedule;
    expect(() => parseAccount(account, 'fixture', 'fixture-account-1')).toThrow();
    account.decision_schedule = { epoch: 'epoch', status: 'online' };
    expect(() => parseAccount(account, 'fixture', 'fixture-account-1')).toThrow();
  });
});
