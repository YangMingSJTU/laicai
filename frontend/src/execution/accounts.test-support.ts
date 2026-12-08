import type { AccountDetail, AccountItem, AccountList, ResumeCheck } from './accounts-api';
import { decisionHistory } from './decisions.test-support';
export function accountFixture(id = 'fixture-account-1'): AccountDetail {
  const at = '2026-09-20T08:00:00+00:00';
  return {
    id,
    release_id: 'fixture-release',
    strategy_release: {
      id: 'fixture-release',
      version: 1,
      algorithm_id: 'dual-ma',
      published_at: '2026-09-19T08:00:00Z',
      config_hash: '1'.repeat(64),
      code_hash: '2'.repeat(64),
    },
    instrument_id: 'TEST:ACCOUNT',
    name: '趋势观察 · 隔离验收',
    currency: 'CNY',
    data_mode: 'fixture',
    desired_state: 'running',
    archived: false,
    health: 'ready',
    reason_code: null,
    revision: 3,
    cash: '89990',
    available_cash: '84990',
    frozen_cash: '5000',
    order_count: 2,
    initial_cash: '100000',
    created_at: at,
    processed_at: at,
    checked_at: at,
    binding_hash: 'a'.repeat(64),
    state_hash: 'b'.repeat(64),
    fees: '10',
    valuation: null,
    decision_schedule: null,
    limitations: ['TEST 夹具仅用于工程验收。', '完整估值尚未开放，不展示净值或收益。'],
    rules: {
      currency: 'CNY',
      lot_size: '100',
      tick_size: '0.01',
      buy_fee_rate: '0.001',
      sell_fee_rate: '0.001',
      minimum_fee: '5',
      buy_tax_rate: '0',
      sell_tax_rate: '0',
      slippage_bps: '0',
      money_quantum: '0.01',
      participation: '0.1',
      cash_buffer: '1000',
      cutoff_minutes: 15,
    },
    positions: [{ instrument_id: 'TEST:ACCOUNT', quantity: '1000', cost: '10010' }],
    orders: [
      {
        id: 'order-partial',
        intent_id: 'intent-one',
        instrument_id: 'TEST:ACCOUNT',
        side: 'buy',
        quantity: '2000',
        cash_budget: '20020',
        status: 'partial_cancelled',
        decision_at: at,
        submitted_at: at,
        cutoff_at: at,
        opens_at: at,
        confirmation_due_at: at,
        filled_quantity: '1000',
        cancelled_quantity: '1000',
        reason: 'budget_or_liquidity_limit',
        execution_price: '10',
        confirmed_at: at,
        commission: '10',
        tax: '0',
        liquidity_cap: '1000',
        can_cancel: false,
        confirmation: {
          status: 'succeeded',
          reason_code: null,
          attempt: 1,
          next_attempt_at: null,
          updated_at: at,
        },
      },
      {
        id: 'order-pending',
        intent_id: 'intent-two',
        instrument_id: 'TEST:ACCOUNT',
        side: 'buy',
        quantity: '400',
        cash_budget: '5000',
        status: 'pending',
        decision_at: at,
        submitted_at: at,
        cutoff_at: at,
        opens_at: at,
        confirmation_due_at: at,
        filled_quantity: '0',
        cancelled_quantity: '0',
        reason: 'missing_open_evidence',
        execution_price: null,
        confirmed_at: null,
        commission: '0',
        tax: '0',
        liquidity_cap: '1000',
        can_cancel: false,
        confirmation: {
          status: 'waiting_evidence',
          reason_code: 'EVIDENCE_MISSING',
          attempt: 2,
          next_attempt_at: at,
          updated_at: at,
        },
      },
    ],
    events: [
      {
        event_id: 'fill-one',
        kind: 'fill',
        effective_at: at,
        booked_at: at,
        instrument_id: 'TEST:ACCOUNT',
        cash: '-10010',
        frozen: '-20020',
        quantity: '1000',
        cost: '10010',
        commission: '10',
        tax: '0',
        reason: 'budget_or_liquidity_limit',
      },
      {
        event_id: 'reserve-two',
        kind: 'order_accepted',
        effective_at: at,
        booked_at: at,
        instrument_id: '',
        cash: '0',
        frozen: '5000',
        quantity: '0',
        cost: '0',
        commission: '0',
        tax: '0',
        reason: '',
      },
    ],
    source_context: [
      {
        order_id: 'order-partial',
        snapshot_id: 'c'.repeat(64),
        calendar_id: 'd'.repeat(64),
        observation_id: 'fixture-market-observation',
        source_observed_at: at,
        decision_generated_at: at,
        input_cutoff: at,
        target_weight: '0.9',
        registered_observation: null,
      },
    ],
  };
}
export function registeredAccountFixture(id = 'fixture-account-1'): AccountDetail {
  const account = accountFixture(id);
  account.created_at = '2026-09-20T07:59:00Z';
  account.source_context[0].registered_observation = {
    id: '6'.repeat(64),
    run_id: '00000000-0000-4000-8000-000000000017',
    attempt: 2,
    instance_revision: 17,
    input_hash: '3'.repeat(64),
    result_hash: '4'.repeat(64),
    contract_hash: '5'.repeat(64),
    generated_at: '2026-09-20T07:59:59.123456Z',
    recorded_at: '2026-09-20T07:59:59.123457Z',
    valid_until: '2026-09-20T08:05:00Z',
  };
  return account;
}
export function resumeFixture(account = accountFixture(), ready = true): ResumeCheck {
  return {
    account_id: account.id,
    instrument_id: account.instrument_id,
    data_mode: 'fixture',
    revision: account.revision!,
    checked_at: '2026-09-20T08:00:00Z',
    valid_until: ready ? '2026-09-20T08:05:00Z' : null,
    status: ready ? 'ready' : 'blocked',
    resume_allowed: ready,
    check_id: ready ? 'e'.repeat(64) : null,
    reasons: ready
      ? []
      : [
          {
            category: 'account',
            code: 'RESUME_ACCOUNT_UNSETTLED',
            message: '有未确认订单或未解决问题，原有冻结资金继续保留。',
          },
        ],
    first_decision: ready
      ? {
          closes_at: '2026-09-21T07:00:00Z',
          window_start: '2026-09-21T07:05:00Z',
          window_end: '2026-09-21T08:00:00Z',
          opens_at: '2026-09-22T01:30:00Z',
          execution_closes_at: '2026-09-22T07:00:00Z',
        }
      : null,
  };
}
export function accountList(
  items: AccountItem[] = [accountFixture()],
  scope: 'real' | 'fixture' = 'fixture',
): AccountList {
  return {
    data_mode: scope,
    simulation_enabled: false,
    context: 'fixture-account-list-context',
    context_id: 'c'.repeat(64),
    next_cursor: null,
    membership: 'fixed-current-balances',
    items,
    has_more: false,
  };
}
export function ledgerFixture(account = accountFixture()) {
  const fields = [
    'id',
    'release_id',
    'instrument_id',
    'name',
    'currency',
    'data_mode',
    'revision',
    'created_at',
    'processed_at',
    'initial_cash',
    'desired_state',
    'archived',
    'state_hash',
    'binding_hash',
  ] as const;
  return {
    contract: 'account-ledger-export/v1',
    export_kind: 'account-ledger-statement',
    ledger_id: 'e'.repeat(64),
    account: {
      role: 'strategy',
      ...Object.fromEntries(fields.map((field) => [field, account[field]])),
    },
    balances: {
      cash: account.cash,
      frozen_cash: account.frozen_cash,
      available_cash: account.available_cash,
      trading_fees: account.fees,
      realized_pnl: '0',
      positions: structuredClone(account.positions),
      receivables: [],
      payables: [],
    },
    orders: account.orders.map((entry) =>
      Object.fromEntries(
        Object.entries(entry).filter(
          ([field]) => field !== 'can_cancel' && field !== 'confirmation',
        ),
      ),
    ),
    events: account.events.map((entry, index) => ({
      claim_id: '',
      receivable: '0',
      payable: '0',
      realized_pnl: '0',
      ...entry,
      sequence: index + 1,
    })),
    facts: Array.from({ length: account.revision ?? 0 }, (_, index) => ({
      id: (index + 1).toString(16).padStart(64, '0'),
      sequence: index + 1,
      operation: 'submit',
      processed_at: account.processed_at,
      event_id: null,
      payload_hash: 'f'.repeat(64),
      previous_hash: index === 0 ? '0'.repeat(64) : 'b'.repeat(64),
      result_hash: account.state_hash,
    })),
    source_refs: [],
    notes: ['TEST 合成验收数据；仅为对账文件，不含原始行情，不是可恢复数据库备份。'],
  };
}
export function ledgerResponse(account = accountFixture(), format: 'json' | 'csv' = 'json') {
  const statement = ledgerFixture(account);
  const headers = {
    'Content-Type': format === 'json' ? 'application/json' : 'text/csv;charset=utf-8',
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    'Content-Disposition': `attachment; filename="account-ledger.${format}"`,
    'X-Laicai-Account-Id': account.id,
    'X-Laicai-Account-Revision': String(account.revision),
    'X-Laicai-State-Hash': account.state_hash,
    'X-Laicai-Binding-Hash': account.binding_hash,
    'X-Laicai-Data-Mode': account.data_mode,
    'X-Laicai-Currency': account.currency,
    'X-Laicai-Ledger-Id': statement.ledger_id,
  };
  const csv = [
    'contract,export_kind,ledger_id,account_id,account_currency,account_data_mode,account_revision,record_type,sequence,event_id,kind,cash,frozen,quantity',
    ...statement.events.map((event) =>
      [
        statement.contract,
        statement.export_kind,
        statement.ledger_id,
        account.id,
        account.currency,
        account.data_mode,
        account.revision,
        'event',
        event.sequence,
        event.event_id,
        event.kind,
        event.cash,
        event.frozen,
        event.quantity,
      ].join(','),
    ),
  ].join('\r\n');
  return new Response(format === 'json' ? JSON.stringify(statement) : `\uFEFF${csv}\r\n`, {
    headers,
  });
}
const response = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });
export function accountService(items = [accountFixture()]) {
  const state = {
    items,
    failList: false,
    failDetail: false,
    conflict: false,
    pending: null as Promise<void> | null,
    checkPending: null as Promise<void> | null,
    failResumeCheck: false,
    resumeCheck: null as ResumeCheck | null,
    exportStatus: 200,
    exportPending: null as Promise<void> | null,
  };
  const contexts = new Map<string, { scope: string; archived: boolean; ids: string[] }>();
  let contextSequence = 0;
  const calls: { url: string; method: string; body: Record<string, unknown> | null }[] = [];
  return {
    state,
    calls,
    fetch: async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://localhost');
      const method = init?.method ?? 'GET';
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : null;
      calls.push({ url: url.toString(), method, body });
      const scope = url.searchParams.get('scope') === 'fixture' ? 'fixture' : 'real';
      const suffix = url.pathname.split('/accounts')[1];
      if (suffix === '') {
        if (state.failList) return response({}, 503);
        const archived = url.searchParams.get('include_archived') === 'true';
        const eligible =
          scope === 'real' ? [] : state.items.filter((entry) => !entry.archived || archived);
        let context = url.searchParams.get('context');
        if (!context) {
          context = `fixture-list-${++contextSequence}`;
          contexts.set(context, { scope, archived, ids: eligible.map((entry) => entry.id) });
        }
        const frozen = contexts.get(context);
        if (!frozen || frozen.scope !== scope || frozen.archived !== archived)
          return response({ detail: { code: 'INVALID_ACCOUNT_LIST_CONTEXT' } }, 422);
        if (frozen.ids.some((id) => !eligible.some((entry) => entry.id === id)))
          return response({ detail: { code: 'ACCOUNT_LIST_CONTEXT_CHANGED' } }, 409);
        const cursor = url.searchParams.get('cursor');
        if (cursor && !/^offset-\d+$/.test(cursor))
          return response({ detail: { code: 'INVALID_ACCOUNT_LIST_CURSOR' } }, 422);
        const offset = cursor ? Number(cursor.slice(7)) : 0;
        const limit = Number(url.searchParams.get('limit') ?? '50');
        const selected = frozen.ids
          .slice(offset, offset + limit)
          .map((id) => eligible.find((entry) => entry.id === id)!);
        const more = offset + selected.length < frozen.ids.length;
        return response({
          ...accountList(selected, scope),
          context,
          context_id: context.replace(/\D/g, '').padStart(64, '0'),
          has_more: more,
          next_cursor: more ? `offset-${offset + selected.length}` : null,
        });
      }
      const id = suffix?.split('/')[1];
      const account = state.items.find((item) => item.id === id);
      if (!account) return response({}, 404);
      if (state.failDetail) return response({}, 503);
      if (method === 'GET' && suffix === `/${id}/decisions`)
        return response(decisionHistory(account));
      if (method === 'GET' && suffix === `/${id}/export`) {
        if (state.exportPending) await state.exportPending;
        if (scope !== 'fixture') return response({}, 403);
        if (state.exportStatus !== 200) return response({}, state.exportStatus);
        if (url.searchParams.get('expected_revision') !== String(account.revision))
          return response({}, 409);
        return ledgerResponse(account, url.searchParams.get('format') === 'csv' ? 'csv' : 'json');
      }
      if (method === 'GET' && suffix === `/${id}/benchmark`)
        return response({
          contract: 'account-benchmark/v1',
          strategy_account_id: account.id,
          instrument_id: account.instrument_id,
          currency: account.currency,
          data_mode: scope,
          current_revision: account.revision,
          current_state_hash: account.state_hash,
          checked_at: account.checked_at,
          status: 'not_configured',
          pair: null,
        });
      if (method === 'GET' && suffix.endsWith('/corporate-actions'))
        return response({
          contract: 'account-corporate-actions/v1',
          account_id: account.id,
          instrument_id: account.instrument_id,
          data_mode: scope,
          currency: account.currency,
          account_revision: account.revision,
          account_state_hash: account.state_hash,
          checked_at: null,
          coverage: {
            status: 'unknown',
            covered_from: null,
            covered_through: null,
            reason_code: 'COVERAGE_UNPROVEN',
          },
          job: null,
          totals: {
            receivables: '0',
            payables: '0',
            gross_dividend_accrued: '0',
            dividend_tax_accrued: '0',
            net_dividend_paid: '0',
            dividend_tax_paid: '0',
          },
          items: [],
        });
      if (method === 'GET' && suffix.endsWith('/valuation-reports'))
        return response({
          account_id: account.id,
          instrument_id: account.instrument_id,
          data_mode: scope,
          currency: account.currency,
          current_revision: account.revision,
          latest_report_id: null,
          has_more: false,
          next_cursor: null,
          items: [],
          job: null,
        });
      if (method === 'GET' && suffix.endsWith('/resume-check')) {
        const report =
          state.resumeCheck ??
          resumeFixture(
            account,
            (account.desired_state === 'paused' || account.desired_state === 'created') &&
              !account.archived &&
              !account.orders.some((o) => ['accepted', 'pending'].includes(o.status)),
          );
        if (state.checkPending) await state.checkPending;
        return state.failResumeCheck ? response({}, 503) : response(report);
      }
      if (method === 'GET')
        return response(suffix === `/${id}` ? account : {}, suffix === `/${id}` ? 200 : 404);
      if (state.pending) await state.pending;
      if (state.conflict) return response({}, 409);
      if (suffix.endsWith('/resume')) {
        const report =
          state.resumeCheck ??
          resumeFixture(
            account,
            (account.desired_state === 'paused' || account.desired_state === 'created') &&
              !account.archived &&
              !account.orders.some((o) => ['accepted', 'pending'].includes(o.status)),
          );
        if (
          report.status !== 'ready' ||
          body?.check_id !== report.check_id ||
          body?.expected_revision !== account.revision ||
          body?.confirmed !== true ||
          (account.desired_state !== 'paused' && account.desired_state !== 'created') ||
          account.archived
        )
          return response({}, 409);
        account.desired_state = 'running';
        const first = report.first_decision!;
        account.decision_schedule = {
          epoch: 'fixture-decision-epoch',
          status: 'waiting',
          reason_code: null,
          successor_reason_code: null,
          decision_close: first.closes_at,
          window_start: first.window_start,
          window_end: first.window_end,
          opens_at: first.opens_at,
          last_checked_at: null,
          next_check_at: first.window_start,
          order_id: null,
        };
      }
      if (
        suffix.endsWith('/visibility') &&
        body?.archived === true &&
        account.desired_state === 'running'
      )
        return response({ detail: { code: 'PAUSE_OR_STOP_BEFORE_ARCHIVE' } }, 409);
      if (suffix.endsWith('/state')) account.desired_state = body?.state as 'paused' | 'stopped';
      if (suffix.endsWith('/visibility')) account.archived = body?.archived as boolean;
      if (suffix.endsWith('/cancel')) {
        const order = account.orders.find((order) => order.id === suffix.split('/')[3]);
        if (order) {
          order.status = 'cancelled';
          order.can_cancel = false;
          order.cancelled_quantity = order.quantity;
        }
      }
      account.revision = (account.revision ?? 0) + 1;
      return response(account);
    },
  };
}
