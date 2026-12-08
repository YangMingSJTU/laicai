export type MonitorMode = 'demo' | 'real';
export type MonitorSide = 'buy' | 'sell';
export type MonitorDirection = 'cross_above' | 'cross_below';
export type MonitorInstrumentV1 = {
  instrument_id: string;
  name: string;
  last_price: string | null;
  previous_close: string | null;
  quote_at: string;
  received_at: string;
  fresh_until: string;
  availability: 'ready' | 'stale' | 'closed' | 'unavailable';
  reason: string | null;
};
export type MonitorRule = {
  id: string;
  version: number;
  instrument_id: string;
  side: MonitorSide;
  direction: MonitorDirection;
  threshold: string;
  enabled: boolean;
  created_at: string;
  updated_at: string;
};
export type MonitorAlertV1 = {
  active: boolean;
  id: string;
  rule_id: string;
  instrument_id: string;
  name: string;
  side: MonitorSide;
  direction: MonitorDirection;
  threshold: string;
  price: string;
  triggered_at: string;
  quote_at: string;
  valid_until: string;
  source_id: string;
  quote_id: string;
  previous_quote_id: string;
  rule_version: number;
};
export type MonitorSnapshotV1 = {
  contract: 'intraday-monitor/v1';
  checked_at: string;
  quote_status: 'unconfigured' | 'ready' | 'stale' | 'unavailable';
  fresh_until: string | null;
  poll_interval_seconds: 60;
  source_id: string | null;
  last_error_code: string | null;
  instruments: MonitorInstrumentV1[];
  rules: MonitorRule[];
  alerts: MonitorAlertV1[];
  alert_limit: 50;
  has_more_alerts: boolean;
};
export type MonitorInstrumentV2 = Omit<MonitorInstrumentV1, 'availability'> & {
  availability: 'snapshot' | 'stale' | 'closed' | 'unavailable';
  snapshot_expires_at: string;
};
export type MonitorAlertV2 = MonitorAlertV1 & {
  time_policy: 'minute-monitor/v1' | 'five-minute-snapshot/v1';
};
export type MonitorSnapshotV2 = Omit<MonitorSnapshotV1, 'contract' | 'instruments' | 'alerts'> & {
  contract: 'intraday-monitor/v2';
  collection_interval_seconds: 300;
  time_policy: 'five-minute-snapshot/v1';
  last_success_at: string | null;
  next_expected_check_at: string | null;
  snapshot_expires_at: string | null;
  availability: 'unconfigured' | 'waiting' | 'scheduled' | 'overdue' | 'unavailable';
  instruments: MonitorInstrumentV2[];
  alerts: MonitorAlertV2[];
};
export type MonitorClockPolicy = 'strict-source-clock/v1' | 'source-clock-skew-60s/v1';
export type MonitorLastKnownQuote = {
  price: string;
  previous_close: string | null;
  quote_at: string;
  received_at: string;
  source_id: string;
  clock_policy: MonitorClockPolicy;
  fresh_until: string;
  snapshot_expires_at: string;
};
export type MonitorInstrumentV3 = MonitorInstrumentV2 & {
  clock_policy: MonitorClockPolicy;
  last_known_quote: MonitorLastKnownQuote | null;
};
export type MonitorAlertV3 = Omit<MonitorAlertV2, 'time_policy'> & {
  time_policy: MonitorAlertV2['time_policy'] | 'five-minute-snapshot-skew60/v1';
};
export type MonitorSnapshotV3 = Omit<
  MonitorSnapshotV2,
  'contract' | 'time_policy' | 'instruments' | 'alerts'
> & {
  contract: 'intraday-monitor/v3';
  time_policy: 'five-minute-snapshot-skew60/v1';
  max_future_skew_seconds: 60;
  instruments: MonitorInstrumentV3[];
  alerts: MonitorAlertV3[];
};
export type MonitorInstrument = MonitorInstrumentV1 | MonitorInstrumentV2 | MonitorInstrumentV3;
export type MonitorAlert = MonitorAlertV1 | MonitorAlertV2 | MonitorAlertV3;
export type MonitorSnapshot = MonitorSnapshotV1 | MonitorSnapshotV2 | MonitorSnapshotV3;
export type NewMonitorRule = {
  instrument_id: string;
  side: MonitorSide;
  direction: MonitorDirection;
  threshold: string;
};
export type MonitorCommand =
  | { kind: 'create'; request_id: string; body: NewMonitorRule }
  | {
      kind: 'enabled';
      request_id: string;
      rule_id: string;
      expected_version: number;
      enabled: boolean;
    };
export type MonitorReceipt = {
  contract: 'intraday-command/v1';
  request_id: string;
  status: 'confirmed';
  rule: MonitorRule;
};

type RecordValue = Record<string, unknown>;
const object = (v: unknown): v is RecordValue =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const text = (v: unknown, max = 160): v is string =>
  typeof v === 'string' &&
  v.length > 0 &&
  v.length <= max &&
  [...v].every((character) => character.charCodeAt(0) >= 32 && character.charCodeAt(0) !== 127);
const nullableText = (v: unknown) => v === null || text(v);
const identity = (v: unknown): v is string =>
  typeof v === 'string' && /^[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}$/.test(v);
const uuid = (v: unknown): v is string =>
  typeof v === 'string' && /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(v);
const stamp = (v: unknown): v is string =>
  typeof v === 'string' &&
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,7})?(?:Z|\+00:00)$/.test(v) &&
  Number.isFinite(Date.parse(v)) &&
  new Date(Date.parse(v)).toISOString().slice(0, 19) === v.slice(0, 19);
const oneOf = <T extends string>(v: unknown, values: readonly T[]): v is T =>
  typeof v === 'string' && values.includes(v as T);
const keys = (v: RecordValue, expected: readonly string[]) =>
  Object.keys(v).length === expected.length && expected.every((key) => key in v);
const side = (v: unknown): v is MonitorSide => oneOf(v, ['buy', 'sell']);
const direction = (v: unknown): v is MonitorDirection => oneOf(v, ['cross_above', 'cross_below']);

/** Decimal text is retained end-to-end; no floating-point rule comparison. */
export function validMonitorPrice(v: unknown): v is string {
  return typeof v === 'string' && /^(?:0|[1-9]\d{0,11})(?:\.\d{1,8})?$/.test(v) && /[1-9]/.test(v);
}
export function canonicalMonitorPrice(v: string): string {
  return v.includes('.') ? v.replace(/0+$/, '').replace(/\.$/, '') : v;
}
function comparePrices(left: string, right: string): number {
  const scaled = (value: string) => {
    const [whole, fraction = ''] = value.split('.');
    return BigInt(whole) * 100_000_000n + BigInt(fraction.padEnd(8, '0'));
  };
  const a = scaled(left),
    b = scaled(right);
  return a < b ? -1 : a > b ? 1 : 0;
}
function clockTicks(value: string): bigint {
  const parts = /^(.*T\d{2}:\d{2}:\d{2})(?:\.(\d{1,7}))?(?:Z|\+00:00)$/.exec(value)!;
  return BigInt(Date.parse(parts[1] + 'Z')) * 10_000n + BigInt((parts[2] ?? '').padEnd(7, '0'));
}
function compareClocks(left: string, right: string): number {
  const a = clockTicks(left),
    b = clockTicks(right);
  return a < b ? -1 : a > b ? 1 : 0;
}
function validRule(v: unknown): v is MonitorRule {
  return (
    object(v) &&
    keys(v, [
      'id',
      'version',
      'instrument_id',
      'side',
      'direction',
      'threshold',
      'enabled',
      'created_at',
      'updated_at',
    ]) &&
    uuid(v.id) &&
    Number.isSafeInteger(v.version) &&
    Number(v.version) > 0 &&
    identity(v.instrument_id) &&
    side(v.side) &&
    direction(v.direction) &&
    validMonitorPrice(v.threshold) &&
    typeof v.enabled === 'boolean' &&
    stamp(v.created_at) &&
    stamp(v.updated_at) &&
    Date.parse(v.created_at) <= Date.parse(v.updated_at)
  );
}
function validInstrument(v: unknown): v is MonitorInstrumentV1 {
  return (
    object(v) &&
    keys(v, [
      'instrument_id',
      'name',
      'last_price',
      'previous_close',
      'quote_at',
      'received_at',
      'fresh_until',
      'availability',
      'reason',
    ]) &&
    identity(v.instrument_id) &&
    text(v.name, 120) &&
    (v.last_price === null || validMonitorPrice(v.last_price)) &&
    (v.previous_close === null || validMonitorPrice(v.previous_close)) &&
    stamp(v.quote_at) &&
    stamp(v.received_at) &&
    stamp(v.fresh_until) &&
    oneOf(v.availability, ['ready', 'stale', 'closed', 'unavailable']) &&
    nullableText(v.reason) &&
    (v.availability === 'ready' ? v.last_price !== null : v.last_price === null)
  );
}
function validAlert(v: unknown): v is MonitorAlertV1 {
  return (
    object(v) &&
    keys(v, [
      'id',
      'rule_id',
      'instrument_id',
      'name',
      'side',
      'direction',
      'threshold',
      'price',
      'triggered_at',
      'quote_at',
      'valid_until',
      'source_id',
      'quote_id',
      'previous_quote_id',
      'rule_version',
      'active',
    ]) &&
    typeof v.active === 'boolean' &&
    text(v.id, 100) &&
    /^[a-f0-9]{64}$/.test(v.id) &&
    uuid(v.rule_id) &&
    identity(v.instrument_id) &&
    text(v.name, 120) &&
    side(v.side) &&
    direction(v.direction) &&
    validMonitorPrice(v.threshold) &&
    validMonitorPrice(v.price) &&
    stamp(v.triggered_at) &&
    stamp(v.quote_at) &&
    stamp(v.valid_until) &&
    text(v.source_id, 64) &&
    /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(v.source_id) &&
    typeof v.quote_id === 'string' &&
    /^[a-f0-9]{64}$/.test(v.quote_id) &&
    typeof v.previous_quote_id === 'string' &&
    /^[a-f0-9]{64}$/.test(v.previous_quote_id) &&
    v.quote_id !== v.previous_quote_id &&
    Number.isSafeInteger(v.rule_version) &&
    Number(v.rule_version) > 0 &&
    Date.parse(v.quote_at) <= Date.parse(v.triggered_at) &&
    Date.parse(v.triggered_at) < Date.parse(v.valid_until) &&
    Date.parse(v.valid_until) <= Date.parse(v.quote_at) + 180_000
  );
}

export class MonitorApiError extends Error {
  constructor(
    readonly code: 'UNAVAILABLE' | 'INVALID_RESPONSE' | 'NOT_FOUND' | 'REJECTED',
    readonly status = 0,
    readonly rejection?: MonitorRejection,
  ) {
    super(code);
    this.name = 'MonitorApiError';
  }
}
const rejectionMessages = {
  INTRADAY_RULE_VERSION_CONFLICT: '规则版本已变化，本次修改被拒绝。请刷新后核对当前规则。',
  INTRADAY_RULE_NOT_FOUND: '原规则不存在，本次修改被拒绝。请刷新当前规则。',
  INTRADAY_RULE_CAPACITY: '已达到价格条件数量上限，本次添加被拒绝。',
  INTRADAY_SOURCE_NOT_READY: '分钟行情来源尚未就绪，本次操作被拒绝。请先刷新核对行情。',
  INTRADAY_INSTRUMENT_NOT_AVAILABLE: '当前来源不再提供该标的，本次添加被拒绝。',
} as const;
type MonitorRejection = keyof typeof rejectionMessages;
export function monitorRejectionMessage(error: MonitorApiError): string {
  return error.rejection
    ? rejectionMessages[error.rejection]
    : '本次请求被拒绝，请刷新核对当前规则。';
}
/** Only these closed server rejections establish that this request was not committed. */
export function parseMonitorRejection(
  value: unknown,
  status: number,
): MonitorRejection | undefined {
  if (
    object(value) &&
    keys(value, ['detail']) &&
    object(value.detail) &&
    keys(value.detail, ['code', 'message']) &&
    typeof value.detail.code === 'string' &&
    Object.hasOwn(rejectionMessages, value.detail.code) &&
    status === (value.detail.code === 'INTRADAY_RULE_NOT_FOUND' ? 404 : 409)
  )
    return value.detail.code as MonitorRejection;
  return undefined;
}
function parseMonitorSnapshotV1(value: unknown): MonitorSnapshotV1 {
  if (
    !object(value) ||
    !keys(value, [
      'contract',
      'checked_at',
      'quote_status',
      'fresh_until',
      'poll_interval_seconds',
      'source_id',
      'last_error_code',
      'instruments',
      'rules',
      'alerts',
      'alert_limit',
      'has_more_alerts',
    ]) ||
    value.contract !== 'intraday-monitor/v1' ||
    !stamp(value.checked_at) ||
    !oneOf(value.quote_status, ['unconfigured', 'ready', 'stale', 'unavailable']) ||
    (value.fresh_until !== null && !stamp(value.fresh_until)) ||
    value.poll_interval_seconds !== 60 ||
    !nullableText(value.source_id) ||
    !nullableText(value.last_error_code) ||
    !Array.isArray(value.instruments) ||
    value.instruments.length > 32 ||
    !value.instruments.every(validInstrument) ||
    !Array.isArray(value.rules) ||
    value.rules.length > 100 ||
    !value.rules.every(validRule) ||
    !Array.isArray(value.alerts) ||
    value.alerts.length > 50 ||
    !value.alerts.every(validAlert) ||
    value.alert_limit !== 50 ||
    typeof value.has_more_alerts !== 'boolean' ||
    new Set(value.instruments.map((row) => row.instrument_id)).size !== value.instruments.length ||
    new Set(value.rules.map((row) => row.id)).size !== value.rules.length ||
    new Set(value.alerts.map((row) => row.id)).size !== value.alerts.length ||
    value.rules.some(
      (row) => Date.parse(row.updated_at) > Date.parse(value.checked_at as string),
    ) ||
    value.alerts.some(
      (row) => Date.parse(row.triggered_at) > Date.parse(value.checked_at as string),
    ) ||
    value.instruments.some(
      (row) =>
        Date.parse(row.quote_at) > Date.parse(row.received_at) ||
        Date.parse(row.received_at) > Date.parse(value.checked_at as string) ||
        Date.parse(row.fresh_until) > Date.parse(row.quote_at) + 180_000 ||
        (row.availability === 'ready' &&
          (Date.parse(row.fresh_until) <= Date.parse(value.checked_at as string) ||
            value.fresh_until === null ||
            Date.parse(value.fresh_until as string) > Date.parse(row.fresh_until))),
    ) ||
    (value.quote_status === 'ready' &&
      !(
        (stamp(value.fresh_until) &&
          value.instruments.some((row) => row.availability === 'ready')) ||
        (value.fresh_until === null &&
          value.instruments.length > 0 &&
          value.instruments.every((row) => row.availability === 'closed'))
      ))
  )
    throw new MonitorApiError('INVALID_RESPONSE');
  const snapshot = value as MonitorSnapshotV1;
  const activeRules = new Set<string>();
  for (const alert of snapshot.alerts) {
    if (!alert.active) continue;
    if (activeRules.has(alert.rule_id)) throw new MonitorApiError('INVALID_RESPONSE');
    activeRules.add(alert.rule_id);
    const rule = snapshot.rules.find((row) => row.id === alert.rule_id);
    const instrument = snapshot.instruments.find(
      (row) => row.instrument_id === alert.instrument_id,
    );
    if (
      snapshot.quote_status !== 'ready' ||
      snapshot.fresh_until === null ||
      compareClocks(snapshot.fresh_until, snapshot.checked_at) <= 0 ||
      snapshot.source_id !== alert.source_id ||
      !rule ||
      !rule.enabled ||
      rule.version !== alert.rule_version ||
      rule.instrument_id !== alert.instrument_id ||
      rule.side !== alert.side ||
      rule.direction !== alert.direction ||
      canonicalMonitorPrice(rule.threshold) !== canonicalMonitorPrice(alert.threshold) ||
      compareClocks(rule.updated_at, alert.quote_at) > 0 ||
      !instrument ||
      instrument.availability !== 'ready' ||
      instrument.last_price === null ||
      compareClocks(instrument.quote_at, alert.quote_at) < 0 ||
      compareClocks(alert.valid_until, snapshot.checked_at) <= 0 ||
      snapshot.alerts.some(
        (other) =>
          other.rule_id === alert.rule_id &&
          (compareClocks(other.triggered_at, alert.triggered_at) > 0 ||
            (compareClocks(other.triggered_at, alert.triggered_at) === 0 && other.id > alert.id)),
      ) ||
      (alert.direction === 'cross_above'
        ? comparePrices(instrument.last_price, alert.threshold) < 0 ||
          comparePrices(alert.price, alert.threshold) < 0
        : comparePrices(instrument.last_price, alert.threshold) > 0 ||
          comparePrices(alert.price, alert.threshold) > 0)
    )
      throw new MonitorApiError('INVALID_RESPONSE');
  }
  return snapshot;
}
function validSampleInstrument(v: unknown): v is MonitorInstrumentV2 {
  if (
    !object(v) ||
    !keys(v, [
      'instrument_id',
      'name',
      'last_price',
      'previous_close',
      'quote_at',
      'received_at',
      'fresh_until',
      'availability',
      'reason',
      'snapshot_expires_at',
    ])
  )
    return false;
  return (
    identity(v.instrument_id) &&
    text(v.name, 120) &&
    (v.last_price === null || validMonitorPrice(v.last_price)) &&
    (v.previous_close === null || validMonitorPrice(v.previous_close)) &&
    stamp(v.quote_at) &&
    stamp(v.received_at) &&
    stamp(v.fresh_until) &&
    stamp(v.snapshot_expires_at) &&
    nullableText(v.reason) &&
    oneOf(v.availability, ['snapshot', 'stale', 'closed', 'unavailable']) &&
    (v.availability === 'snapshot' ? v.last_price !== null : v.last_price === null)
  );
}
function validSampleAlert(v: unknown): v is MonitorAlertV2 {
  if (!object(v) || !oneOf(v.time_policy, ['minute-monitor/v1', 'five-minute-snapshot/v1']))
    return false;
  const original = Object.fromEntries(Object.entries(v).filter(([key]) => key !== 'time_policy'));
  return validAlert(original);
}
function sampleActiveBindings(snapshot: MonitorSnapshotV2) {
  const activeRules = new Set<string>();
  for (const alert of snapshot.alerts) {
    if (!alert.active) continue;
    const rule = snapshot.rules.find((item) => item.id === alert.rule_id);
    const instrument = snapshot.instruments.find(
      (item) => item.instrument_id === alert.instrument_id,
    );
    if (
      activeRules.has(alert.rule_id) ||
      snapshot.availability !== 'scheduled' ||
      snapshot.quote_status !== 'ready' ||
      snapshot.source_id !== alert.source_id ||
      !rule ||
      !rule.enabled ||
      rule.version !== alert.rule_version ||
      rule.instrument_id !== alert.instrument_id ||
      rule.side !== alert.side ||
      rule.direction !== alert.direction ||
      canonicalMonitorPrice(rule.threshold) !== canonicalMonitorPrice(alert.threshold) ||
      compareClocks(rule.updated_at, alert.quote_at) > 0 ||
      !instrument ||
      instrument.availability !== 'snapshot' ||
      instrument.last_price === null ||
      compareClocks(instrument.quote_at, alert.quote_at) < 0 ||
      compareClocks(instrument.fresh_until, snapshot.checked_at) <= 0 ||
      compareClocks(instrument.snapshot_expires_at, snapshot.checked_at) <= 0 ||
      compareClocks(alert.valid_until, snapshot.checked_at) <= 0 ||
      snapshot.alerts.some(
        (other) =>
          other.rule_id === alert.rule_id &&
          (compareClocks(other.triggered_at, alert.triggered_at) > 0 ||
            (compareClocks(other.triggered_at, alert.triggered_at) === 0 && other.id > alert.id)),
      ) ||
      (alert.direction === 'cross_above'
        ? comparePrices(instrument.last_price, alert.threshold) < 0 ||
          comparePrices(alert.price, alert.threshold) < 0
        : comparePrices(instrument.last_price, alert.threshold) > 0 ||
          comparePrices(alert.price, alert.threshold) > 0)
    )
      throw new MonitorApiError('INVALID_RESPONSE');
    activeRules.add(alert.rule_id);
  }
}
function parseMonitorSnapshotV2(value: unknown): MonitorSnapshotV2 {
  if (
    !object(value) ||
    !keys(value, [
      'contract',
      'checked_at',
      'quote_status',
      'fresh_until',
      'poll_interval_seconds',
      'source_id',
      'last_error_code',
      'instruments',
      'rules',
      'alerts',
      'alert_limit',
      'has_more_alerts',
      'collection_interval_seconds',
      'time_policy',
      'last_success_at',
      'next_expected_check_at',
      'snapshot_expires_at',
      'availability',
    ]) ||
    value.contract !== 'intraday-monitor/v2' ||
    !stamp(value.checked_at) ||
    !oneOf(value.quote_status, ['unconfigured', 'ready', 'stale', 'unavailable']) ||
    !oneOf(value.availability, [
      'unconfigured',
      'waiting',
      'scheduled',
      'overdue',
      'unavailable',
    ]) ||
    value.poll_interval_seconds !== 60 ||
    value.collection_interval_seconds !== 300 ||
    value.time_policy !== 'five-minute-snapshot/v1' ||
    !nullableText(value.source_id) ||
    !nullableText(value.last_error_code) ||
    !['fresh_until', 'last_success_at', 'next_expected_check_at', 'snapshot_expires_at'].every(
      (key) => value[key] === null || stamp(value[key]),
    ) ||
    !Array.isArray(value.instruments) ||
    value.instruments.length > 32 ||
    !value.instruments.every(validSampleInstrument) ||
    !Array.isArray(value.rules) ||
    value.rules.length > 100 ||
    !value.rules.every(validRule) ||
    !Array.isArray(value.alerts) ||
    value.alerts.length > 50 ||
    !value.alerts.every(validSampleAlert) ||
    value.alert_limit !== 50 ||
    typeof value.has_more_alerts !== 'boolean'
  )
    throw new MonitorApiError('INVALID_RESPONSE');
  const snapshot = value as MonitorSnapshotV2;
  const {
    checked_at: checked,
    last_success_at: success,
    next_expected_check_at: next,
    snapshot_expires_at: expiry,
  } = snapshot;
  const inactivePlan =
    snapshot.availability === 'waiting' || snapshot.availability === 'unconfigured';
  if (
    new Set(snapshot.instruments.map((row) => row.instrument_id)).size !==
      snapshot.instruments.length ||
    new Set(snapshot.rules.map((row) => row.id)).size !== snapshot.rules.length ||
    new Set(snapshot.alerts.map((row) => row.id)).size !== snapshot.alerts.length ||
    snapshot.rules.some((row) => compareClocks(row.updated_at, checked) > 0) ||
    snapshot.alerts.some((row) => compareClocks(row.triggered_at, checked) > 0) ||
    (inactivePlan &&
      (success !== null ||
        next !== null ||
        expiry !== null ||
        snapshot.instruments.length !== 0)) ||
    (!inactivePlan && next === null) ||
    (snapshot.availability === 'scheduled' && success === null) ||
    (snapshot.availability === 'overdue' && success === null) ||
    (success !== null && compareClocks(success, checked) > 0) ||
    (next !== null && clockTicks(next) > clockTicks(checked) + 3_000_000_000n) ||
    (success !== null &&
      next !== null &&
      clockTicks(next) < clockTicks(success) + 3_000_000_000n) ||
    (expiry !== null &&
      (success === null || clockTicks(expiry) > clockTicks(success) + 3_300_000_000n)) ||
    (snapshot.availability === 'scheduled' &&
      success !== null &&
      clockTicks(checked) >= clockTicks(success) + 3_300_000_000n) ||
    (snapshot.availability === 'overdue' &&
      success !== null &&
      clockTicks(checked) < clockTicks(success) + 3_300_000_000n &&
      (expiry === null || compareClocks(checked, expiry) < 0)) ||
    snapshot.instruments.some(
      (row) =>
        success === null ||
        compareClocks(row.quote_at, row.received_at) > 0 ||
        compareClocks(row.received_at, success) > 0 ||
        clockTicks(row.fresh_until) > clockTicks(row.quote_at) + 1_800_000_000n ||
        clockTicks(row.snapshot_expires_at) > clockTicks(success) + 3_300_000_000n ||
        (row.availability !== 'closed' &&
          clockTicks(row.snapshot_expires_at) > clockTicks(row.received_at) + 3_300_000_000n) ||
        (row.availability === 'snapshot' &&
          (snapshot.availability !== 'scheduled' ||
            compareClocks(row.snapshot_expires_at, checked) <= 0 ||
            expiry === null ||
            compareClocks(expiry, row.snapshot_expires_at) > 0 ||
            snapshot.fresh_until === null ||
            compareClocks(snapshot.fresh_until, row.fresh_until) > 0)),
    ) ||
    (snapshot.quote_status === 'ready' &&
      !(
        (snapshot.instruments.some((row) => row.availability === 'snapshot') &&
          expiry !== null &&
          snapshot.fresh_until !== null) ||
        (snapshot.instruments.length > 0 &&
          snapshot.instruments.every((row) => row.availability === 'closed') &&
          snapshot.fresh_until === null)
      ))
  )
    throw new MonitorApiError('INVALID_RESPONSE');
  sampleActiveBindings(snapshot);
  return snapshot;
}

function validClockBound(quote: string, received: string, policy: MonitorClockPolicy) {
  return (
    clockTicks(quote) <=
    clockTicks(received) + (policy === 'source-clock-skew-60s/v1' ? 600_000_000n : 0n)
  );
}
function quoteFreshDeadline(quote: string, received: string, policy: MonitorClockPolicy) {
  const origin =
    policy === 'source-clock-skew-60s/v1' && compareClocks(received, quote) < 0 ? received : quote;
  return clockTicks(origin) + 1_800_000_000n;
}
function validLastKnown(value: unknown): value is MonitorLastKnownQuote {
  return (
    object(value) &&
    keys(value, [
      'price',
      'previous_close',
      'quote_at',
      'received_at',
      'source_id',
      'clock_policy',
      'fresh_until',
      'snapshot_expires_at',
    ]) &&
    validMonitorPrice(value.price) &&
    (value.previous_close === null || validMonitorPrice(value.previous_close)) &&
    stamp(value.quote_at) &&
    stamp(value.received_at) &&
    stamp(value.fresh_until) &&
    stamp(value.snapshot_expires_at) &&
    text(value.source_id, 64) &&
    /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(value.source_id) &&
    oneOf(value.clock_policy, ['strict-source-clock/v1', 'source-clock-skew-60s/v1']) &&
    validClockBound(value.quote_at, value.received_at, value.clock_policy) &&
    clockTicks(value.fresh_until) ===
      quoteFreshDeadline(value.quote_at, value.received_at, value.clock_policy) &&
    clockTicks(value.snapshot_expires_at) === clockTicks(value.received_at) + 3_300_000_000n
  );
}
function validSkewInstrument(value: unknown): value is MonitorInstrumentV3 {
  if (
    !object(value) ||
    !oneOf(value.clock_policy, ['strict-source-clock/v1', 'source-clock-skew-60s/v1']) ||
    !(value.last_known_quote === null || validLastKnown(value.last_known_quote))
  )
    return false;
  const original = Object.fromEntries(
    Object.entries(value).filter(([key]) => key !== 'clock_policy' && key !== 'last_known_quote'),
  );
  return (
    validSampleInstrument(original) &&
    (value.availability === 'snapshot' || value.previous_close === null)
  );
}
function validLastKnownBinding(row: MonitorInstrumentV3, snapshot: MonitorSnapshotV3) {
  const old = row.last_known_quote;
  if (!old) return true;
  return (
    snapshot.source_id !== null &&
    old.source_id === snapshot.source_id &&
    !['INTRADAY_SOURCE_DENIED', 'INTRADAY_SOURCE_INVALID'].includes(
      snapshot.last_error_code ?? '',
    ) &&
    old.clock_policy === row.clock_policy &&
    compareClocks(old.quote_at, row.quote_at) === 0 &&
    compareClocks(old.received_at, row.received_at) === 0 &&
    compareClocks(old.fresh_until, row.fresh_until) === 0 &&
    (row.availability !== 'snapshot' ||
      (row.last_price === old.price && row.previous_close === old.previous_close))
  );
}
function validSkewSampleAlert(value: unknown): value is MonitorAlertV3 {
  return object(value) && value.time_policy === 'five-minute-snapshot-skew60/v1'
    ? validSkewAlert(value)
    : validSampleAlert(value);
}

function validSkewAlert(v: unknown): v is MonitorAlertV3 {
  return (
    object(v) &&
    v.time_policy === 'five-minute-snapshot-skew60/v1' &&
    keys(v, [
      'id',
      'rule_id',
      'instrument_id',
      'name',
      'side',
      'direction',
      'threshold',
      'price',
      'triggered_at',
      'quote_at',
      'valid_until',
      'source_id',
      'quote_id',
      'previous_quote_id',
      'rule_version',
      'active',
      'time_policy',
    ]) &&
    typeof v.active === 'boolean' &&
    text(v.id, 100) &&
    /^[a-f0-9]{64}$/.test(v.id) &&
    uuid(v.rule_id) &&
    identity(v.instrument_id) &&
    text(v.name, 120) &&
    side(v.side) &&
    direction(v.direction) &&
    validMonitorPrice(v.threshold) &&
    validMonitorPrice(v.price) &&
    stamp(v.triggered_at) &&
    stamp(v.quote_at) &&
    stamp(v.valid_until) &&
    text(v.source_id, 64) &&
    /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(v.source_id) &&
    typeof v.quote_id === 'string' &&
    /^[a-f0-9]{64}$/.test(v.quote_id) &&
    typeof v.previous_quote_id === 'string' &&
    /^[a-f0-9]{64}$/.test(v.previous_quote_id) &&
    v.quote_id !== v.previous_quote_id &&
    Number.isSafeInteger(v.rule_version) &&
    Number(v.rule_version) > 0 &&
    clockTicks(v.quote_at) <= clockTicks(v.triggered_at) + 600_000_000n &&
    Date.parse(v.triggered_at) < Date.parse(v.valid_until) &&
    clockTicks(v.valid_until) ===
      (clockTicks(v.quote_at) < clockTicks(v.triggered_at)
        ? clockTicks(v.quote_at)
        : clockTicks(v.triggered_at)) +
        1_800_000_000n
  );
}

function skewActiveBindings(snapshot: MonitorSnapshotV3) {
  const activeRules = new Set<string>();
  for (const alert of snapshot.alerts) {
    if (!alert.active) continue;
    const rule = snapshot.rules.find((item) => item.id === alert.rule_id);
    const instrument = snapshot.instruments.find(
      (item) => item.instrument_id === alert.instrument_id,
    );
    if (
      activeRules.has(alert.rule_id) ||
      snapshot.availability !== 'scheduled' ||
      snapshot.quote_status !== 'ready' ||
      snapshot.source_id !== alert.source_id ||
      !rule ||
      !rule.enabled ||
      rule.version !== alert.rule_version ||
      rule.instrument_id !== alert.instrument_id ||
      rule.side !== alert.side ||
      rule.direction !== alert.direction ||
      canonicalMonitorPrice(rule.threshold) !== canonicalMonitorPrice(alert.threshold) ||
      compareClocks(rule.updated_at, alert.quote_at) > 0 ||
      (alert.time_policy === 'five-minute-snapshot-skew60/v1' &&
        compareClocks(rule.updated_at, alert.triggered_at) > 0) ||
      !instrument ||
      instrument.availability !== 'snapshot' ||
      instrument.last_price === null ||
      compareClocks(instrument.quote_at, alert.quote_at) < 0 ||
      compareClocks(instrument.fresh_until, snapshot.checked_at) <= 0 ||
      compareClocks(instrument.snapshot_expires_at, snapshot.checked_at) <= 0 ||
      compareClocks(alert.valid_until, snapshot.checked_at) <= 0 ||
      snapshot.alerts.some(
        (other) =>
          other.rule_id === alert.rule_id &&
          (compareClocks(other.triggered_at, alert.triggered_at) > 0 ||
            (compareClocks(other.triggered_at, alert.triggered_at) === 0 && other.id > alert.id)),
      ) ||
      (alert.direction === 'cross_above'
        ? comparePrices(instrument.last_price, alert.threshold) < 0 ||
          comparePrices(alert.price, alert.threshold) < 0
        : comparePrices(instrument.last_price, alert.threshold) > 0 ||
          comparePrices(alert.price, alert.threshold) > 0)
    )
      throw new MonitorApiError('INVALID_RESPONSE');
    activeRules.add(alert.rule_id);
  }
}
function parseMonitorSnapshotV3(value: unknown): MonitorSnapshotV3 {
  if (
    !object(value) ||
    !keys(value, [
      'contract',
      'checked_at',
      'quote_status',
      'fresh_until',
      'poll_interval_seconds',
      'source_id',
      'last_error_code',
      'instruments',
      'rules',
      'alerts',
      'alert_limit',
      'has_more_alerts',
      'collection_interval_seconds',
      'time_policy',
      'last_success_at',
      'next_expected_check_at',
      'snapshot_expires_at',
      'availability',
      'max_future_skew_seconds',
    ]) ||
    value.contract !== 'intraday-monitor/v3' ||
    !stamp(value.checked_at) ||
    !oneOf(value.quote_status, ['unconfigured', 'ready', 'stale', 'unavailable']) ||
    !oneOf(value.availability, [
      'unconfigured',
      'waiting',
      'scheduled',
      'overdue',
      'unavailable',
    ]) ||
    value.poll_interval_seconds !== 60 ||
    value.collection_interval_seconds !== 300 ||
    value.time_policy !== 'five-minute-snapshot-skew60/v1' ||
    value.max_future_skew_seconds !== 60 ||
    !nullableText(value.source_id) ||
    !nullableText(value.last_error_code) ||
    !['fresh_until', 'last_success_at', 'next_expected_check_at', 'snapshot_expires_at'].every(
      (key) => value[key] === null || stamp(value[key]),
    ) ||
    !Array.isArray(value.instruments) ||
    value.instruments.length > 32 ||
    !value.instruments.every(validSkewInstrument) ||
    !Array.isArray(value.rules) ||
    value.rules.length > 100 ||
    !value.rules.every(validRule) ||
    !Array.isArray(value.alerts) ||
    value.alerts.length > 50 ||
    !value.alerts.every(validSkewSampleAlert) ||
    value.alert_limit !== 50 ||
    typeof value.has_more_alerts !== 'boolean'
  )
    throw new MonitorApiError('INVALID_RESPONSE');
  const snapshot = value as MonitorSnapshotV3;
  const {
    checked_at: checked,
    last_success_at: success,
    next_expected_check_at: next,
    snapshot_expires_at: expiry,
  } = snapshot;
  const inactivePlan =
    snapshot.availability === 'waiting' || snapshot.availability === 'unconfigured';
  if (
    new Set(snapshot.instruments.map((row) => row.instrument_id)).size !==
      snapshot.instruments.length ||
    new Set(snapshot.rules.map((row) => row.id)).size !== snapshot.rules.length ||
    new Set(snapshot.alerts.map((row) => row.id)).size !== snapshot.alerts.length ||
    snapshot.rules.some((row) => compareClocks(row.updated_at, checked) > 0) ||
    snapshot.alerts.some((row) => compareClocks(row.triggered_at, checked) > 0) ||
    (inactivePlan &&
      (success !== null ||
        next !== null ||
        expiry !== null ||
        snapshot.instruments.length !== 0)) ||
    (!inactivePlan && next === null) ||
    (snapshot.availability === 'scheduled' && success === null) ||
    (snapshot.availability === 'overdue' && success === null) ||
    (success !== null && compareClocks(success, checked) > 0) ||
    (next !== null && clockTicks(next) > clockTicks(checked) + 3_000_000_000n) ||
    (success !== null &&
      next !== null &&
      clockTicks(next) < clockTicks(success) + 3_000_000_000n) ||
    (expiry !== null &&
      (success === null || clockTicks(expiry) > clockTicks(success) + 3_300_000_000n)) ||
    (snapshot.availability === 'scheduled' &&
      success !== null &&
      clockTicks(checked) >= clockTicks(success) + 3_300_000_000n) ||
    (snapshot.availability === 'overdue' &&
      success !== null &&
      clockTicks(checked) < clockTicks(success) + 3_300_000_000n &&
      (expiry === null || compareClocks(checked, expiry) < 0)) ||
    snapshot.instruments.some(
      (row) =>
        success === null ||
        !validClockBound(row.quote_at, row.received_at, row.clock_policy) ||
        compareClocks(row.received_at, success) > 0 ||
        clockTicks(row.fresh_until) !==
          quoteFreshDeadline(row.quote_at, row.received_at, row.clock_policy) ||
        !validLastKnownBinding(row, snapshot) ||
        clockTicks(row.snapshot_expires_at) > clockTicks(success) + 3_300_000_000n ||
        (row.availability !== 'closed' &&
          clockTicks(row.snapshot_expires_at) > clockTicks(row.received_at) + 3_300_000_000n) ||
        (row.availability === 'snapshot' &&
          (snapshot.availability !== 'scheduled' ||
            compareClocks(row.snapshot_expires_at, checked) <= 0 ||
            expiry === null ||
            compareClocks(expiry, row.snapshot_expires_at) > 0 ||
            snapshot.fresh_until === null ||
            compareClocks(snapshot.fresh_until, row.fresh_until) > 0)),
    ) ||
    (snapshot.quote_status === 'ready' &&
      !(
        (snapshot.instruments.some((row) => row.availability === 'snapshot') &&
          expiry !== null &&
          snapshot.fresh_until !== null) ||
        (snapshot.instruments.length > 0 &&
          snapshot.instruments.every((row) => row.availability === 'closed') &&
          snapshot.fresh_until === null)
      ))
  )
    throw new MonitorApiError('INVALID_RESPONSE');
  skewActiveBindings(snapshot);
  return snapshot;
}

/** Each contract retains its own complete, closed validation and time semantics. */
export function parseMonitorSnapshot(value: unknown): MonitorSnapshot {
  if (object(value) && value.contract === 'intraday-monitor/v3')
    return parseMonitorSnapshotV3(value);
  return object(value) && value.contract === 'intraday-monitor/v2'
    ? parseMonitorSnapshotV2(value)
    : parseMonitorSnapshotV1(value);
}
export function validMonitorCommand(value: unknown): value is MonitorCommand {
  if (!object(value) || !uuid(value.request_id)) return false;
  if (value.kind === 'create')
    return (
      keys(value, ['kind', 'request_id', 'body']) &&
      object(value.body) &&
      keys(value.body, ['instrument_id', 'side', 'direction', 'threshold']) &&
      identity(value.body.instrument_id) &&
      side(value.body.side) &&
      direction(value.body.direction) &&
      validMonitorPrice(value.body.threshold)
    );
  return (
    value.kind === 'enabled' &&
    keys(value, ['kind', 'request_id', 'rule_id', 'expected_version', 'enabled']) &&
    uuid(value.rule_id) &&
    Number.isSafeInteger(value.expected_version) &&
    Number(value.expected_version) > 0 &&
    typeof value.enabled === 'boolean'
  );
}
export function parseMonitorReceipt(value: unknown, command: MonitorCommand): MonitorReceipt {
  if (
    !object(value) ||
    !keys(value, ['contract', 'request_id', 'status', 'rule']) ||
    value.contract !== 'intraday-command/v1' ||
    value.request_id !== command.request_id ||
    value.status !== 'confirmed' ||
    !validRule(value.rule)
  )
    throw new MonitorApiError('INVALID_RESPONSE');
  const rule = value.rule;
  if (command.kind === 'create') {
    if (
      rule.instrument_id !== command.body.instrument_id ||
      rule.side !== command.body.side ||
      rule.direction !== command.body.direction ||
      canonicalMonitorPrice(rule.threshold) !== canonicalMonitorPrice(command.body.threshold) ||
      !rule.enabled ||
      rule.version !== 1
    )
      throw new MonitorApiError('INVALID_RESPONSE');
  } else if (
    rule.id !== command.rule_id ||
    rule.enabled !== command.enabled ||
    rule.version !== command.expected_version + 1
  )
    throw new MonitorApiError('INVALID_RESPONSE');
  return value as MonitorReceipt;
}
