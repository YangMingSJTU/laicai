import type {
  MonitorAlert,
  MonitorInstrument,
  MonitorSnapshot,
  MonitorSnapshotV2,
  MonitorSnapshotV3,
} from './monitor-contract';

export function sampledMonitor(
  snapshot: MonitorSnapshot | undefined,
): snapshot is MonitorSnapshotV2 | MonitorSnapshotV3 {
  return (
    snapshot?.contract === 'intraday-monitor/v2' || snapshot?.contract === 'intraday-monitor/v3'
  );
}
export function sampledAlert(alert: MonitorAlert) {
  return (
    'time_policy' in alert &&
    ['five-minute-snapshot/v1', 'five-minute-snapshot-skew60/v1'].includes(alert.time_policy)
  );
}
const sourceFailureMessages = {
  INTRADAY_SOURCE_UNAVAILABLE:
    '行情来源连接或响应失败。请检查本机行情中继是否运行及网络连接，再等待下一轮自动采集。',
  INTRADAY_SOURCE_INVALID:
    '行情来源返回的数据格式异常，本次报价未采用。请检查本机行情中继返回的数据。',
  INTRADAY_SOURCE_CLOCK_INVALID: '来源行情时间异常，本次报价未采用。请检查来源时间与本机时钟。',
  INTRADAY_SOURCE_CLOCK_CONFLICT:
    '来源在同一行情时间返回了不同内容，本次报价未采用。请检查来源时间与报价是否一致。',
  INTRADAY_SOURCE_STALE:
    '来源行情已过旧，本次报价未采用。请等待来源提供新报价；页面刷新不会更新来源行情。',
  INTRADAY_RECEIPT_EXPIRED: '采集结果已超过接收有效期，本次报价未采用。请等待下一轮自动采集。',
  INTRADAY_SOURCE_DENIED: '行情来源拒绝访问，本次未取得报价。请确认来源访问权限后再恢复采集。',
  INTRADAY_SOURCE_RATE_LIMITED:
    '行情来源暂时限流，本次未取得报价。请等待后台按来源要求重试，页面刷新不会加快行情获取。',
} as const;
/** Only known codes become product copy; provider details never enter the page. */
export function monitorSourceFailureMessage(code: string | null | undefined) {
  return code && Object.hasOwn(sourceFailureMessages, code)
    ? sourceFailureMessages[code as keyof typeof sourceFailureMessages]
    : undefined;
}
/** The display deadline and the candidate's original 180-second deadline stay independent. */
export function monitorDisplayExpiry(snapshot: MonitorSnapshot): number | undefined {
  if (sampledMonitor(snapshot))
    return snapshot.snapshot_expires_at !== null
      ? Date.parse(snapshot.snapshot_expires_at)
      : snapshot.last_success_at === null
        ? undefined
        : Date.parse(snapshot.last_success_at) + 330_000;
  return snapshot.fresh_until === null ? undefined : Date.parse(snapshot.fresh_until);
}
export function monitorSourceDelay(
  snapshot: MonitorSnapshotV2 | MonitorSnapshotV3,
  instrument: MonitorInstrument,
) {
  if (instrument.availability === 'closed') return '非交易时段，保留来源最后行情时间';
  if ('clock_policy' in instrument && instrument.clock_policy === 'source-clock-skew-60s/v1') {
    const ahead = Date.parse(instrument.quote_at) - Date.parse(instrument.received_at);
    if (ahead > 0)
      return `上次采样时，来源时间比本机快 ${(ahead / 1000).toFixed(1).replace(/\.0$/, '')} 秒（允许偏差60秒，原时间保留）`;
  }
  if (!snapshot.last_success_at) return '采集时间未确认';
  const milliseconds = Date.parse(snapshot.last_success_at) - Date.parse(instrument.quote_at);
  return milliseconds >= 0
    ? `采集时样本延迟 ${(milliseconds / 1000).toFixed(1).replace(/\.0$/, '')} 秒`
    : '样本时间未确认';
}
export function monitorSampleState(
  snapshot: MonitorSnapshotV2 | MonitorSnapshotV3,
  expired: boolean,
) {
  if (snapshot.availability === 'unconfigured') return '价格采集尚未配置';
  if (snapshot.availability === 'waiting') return '等待首次价格采集';
  if (snapshot.availability === 'unavailable') return '最新价格采集未完成';
  if (snapshot.availability === 'overdue' || expired) return '已超过预计采集窗口';
  if (
    snapshot.availability === 'scheduled' &&
    snapshot.quote_status === 'ready' &&
    snapshot.instruments.length > 0 &&
    snapshot.instruments.every((item) => item.availability === 'closed')
  )
    return '当前为非交易时段';
  return '截至上次采集的价格快照';
}

/** Only the current admitted v3 response can supply history; never a browser cache. */
export function monitorLastKnown(
  snapshot: MonitorSnapshot | undefined,
  instrument: MonitorInstrument,
) {
  if (
    snapshot?.contract !== 'intraday-monitor/v3' ||
    !('last_known_quote' in instrument) ||
    !snapshot.source_id ||
    ['INTRADAY_SOURCE_DENIED', 'INTRADAY_SOURCE_INVALID'].includes(snapshot.last_error_code ?? '')
  )
    return null;
  const history = instrument.last_known_quote;
  return history?.source_id === snapshot.source_id ? history : null;
}

export function monitorHistoryReason(
  snapshot: MonitorSnapshot | undefined,
  instrument: MonitorInstrument,
) {
  if (instrument.availability === 'closed') return '当前为非交易时段';
  if (snapshot?.last_error_code === 'INTRADAY_SOURCE_CLOCK_INVALID')
    return '本次来源时间未通过核对';
  if (snapshot?.last_error_code === 'INTRADAY_SOURCE_UNAVAILABLE') return '本次行情来源连接未完成';
  if (snapshot?.last_error_code === 'INTRADAY_SOURCE_RATE_LIMITED')
    return '来源限流，等待后台按计划重试';
  if (snapshot?.last_error_code === 'INTRADAY_SOURCE_STALE') return '本次来源报价过旧';
  return '当前报价未更新或已超过快照期限';
}
