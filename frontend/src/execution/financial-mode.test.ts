/** Synthetic wire admission tests; no real-source or account-creation claim. */
import { describe, expect, it } from 'vitest';
import { accountFixture, accountList, resumeFixture } from './accounts.test-support';
import { accountScopeMatches, parseAccount, parseAccounts, parseResumeCheck } from './accounts-api';
import { benchmarkReport } from './benchmark-test-support';
import { parseBenchmark } from './benchmark-api';
import { corporateReport } from './corporate-test-support';
import { parseCorporateActions } from './corporate-api';
import { valuationReport, valuationPage } from './valuation.test-support';
import { parseValuationReports } from './valuation-api';
import { decisionHistory } from './decisions.test-support';
import { parseDecisions } from './decisions-api';
import { comparisonReport, comparisonPairId } from './comparison.test-support';
import { parseComparisonReport } from './comparison-api';
import type { AccountDetail, AccountScope } from './accounts-api';

function account(scope: AccountScope): AccountDetail {
  const value = accountFixture();
  if (scope === 'real') {
    value.data_mode = scope;
    value.instrument_id = 'XSHG:510300';
    for (const row of [...value.positions, ...value.orders])
      row.instrument_id = value.instrument_id;
    for (const row of value.events) if (row.instrument_id) row.instrument_id = value.instrument_id;
  }
  return value;
}

describe('current account mode admission', () => {
  it.each(['real', 'fixture'] as const)(
    'reads matching %s metadata without granting creation',
    (scope) => {
      const value = account(scope);
      expect(accountScopeMatches(value, scope)).toBe(true);
      expect(parseAccount(value, scope, value.id)).toBe(value);
      expect(parseAccounts(accountList([value], scope), scope).simulation_enabled).toBe(false);
      const check = { ...resumeFixture(value), data_mode: scope };
      expect(parseResumeCheck(check, value, scope)).toBe(check);
    },
  );
  it.each(['real', 'fixture'] as const)('admits all matching %s financial readers', (scope) => {
    const value = account(scope);
    const benchmark = { ...benchmarkReport(value), data_mode: scope };
    const corporate = { ...corporateReport(value), data_mode: scope };
    const report = { ...valuationReport(value), data_mode: scope };
    const valuation = { ...valuationPage(value, [report]), data_mode: scope };
    const decisions = { ...decisionHistory(value), data_mode: scope };
    const comparison = { ...comparisonReport(value), data_mode: scope };
    expect(parseBenchmark(benchmark, value, scope)).toBe(benchmark);
    expect(parseCorporateActions(corporate, value, scope)).toBe(corporate);
    expect(parseValuationReports(valuation, value, scope)).toBe(valuation);
    expect(parseDecisions(decisions, value, scope)).toBe(decisions);
    expect(parseComparisonReport(comparison, value, scope, comparisonPairId)).toBe(comparison);
    const other = scope === 'real' ? 'fixture' : 'real';
    for (const read of [
      () => parseBenchmark(benchmark, value, other),
      () => parseCorporateActions(corporate, value, other),
      () => parseValuationReports(valuation, value, other),
      () => parseDecisions(decisions, value, other),
      () => parseComparisonReport(comparison, value, other, comparisonPairId),
    ])
      expect(read).toThrow();
  });
  it.each(['real', 'fixture'] as const)(
    'rejects a forged %s identity even with matching mode',
    (scope) => {
      const value = account(scope);
      value.instrument_id = scope === 'real' ? 'TEST:ACCOUNT' : 'XSHG:510300';
      expect(accountScopeMatches(value, scope)).toBe(false);
      expect(() =>
        parseBenchmark({ ...benchmarkReport(value), data_mode: scope }, value, scope),
      ).toThrow();
      expect(() =>
        parseDecisions({ ...decisionHistory(value), data_mode: scope }, value, scope),
      ).toThrow();
      expect(() =>
        parseResumeCheck({ ...resumeFixture(value), data_mode: scope }, value, scope),
      ).toThrow();
    },
  );
  it('keeps a new experiment created with zero orders and no decision window', () => {
    const value = account('fixture');
    value.desired_state = 'created';
    value.order_count = 0;
    value.orders = [];
    value.positions = [];
    value.events = [];
    value.source_context = [];
    value.revision = 0;
    value.cash = value.available_cash = value.initial_cash;
    value.frozen_cash = value.fees = '0';
    expect(parseAccount(value, 'fixture', value.id).desired_state).toBe('created');
    const original = account('fixture');
    original.desired_state = 'created';
    expect(() => parseAccount(original, 'fixture', original.id)).toThrow();
  });
});
