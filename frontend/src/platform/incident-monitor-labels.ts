import type { IncidentMonitorStatus } from './incident-monitor-api';

export const monitorLabels: Record<IncidentMonitorStatus['state'], string> = {
  disabled: '本 API 未启用异常监测',
  starting: '本 API 异常监测启动中',
  queued: '本次监测等待执行',
  running: '本 API 正在监测',
  recorded: '本轮监测已确认',
  delivery_pending: '来源事件仍有待收取',
  source_unavailable: '其他来源采样读取失败',
  busy: '本次未取得监测锁',
  failed: '本次监测未获确认',
  stopping: '本 API 异常监测正在停止',
  stopped: '本 API 异常监测已停止',
  late: '本 API 监测状态已超期',
};
export const monitorShortLabels: Record<IncidentMonitorStatus['state'], string> = {
  disabled: '监测未启用',
  starting: '监测启动中',
  queued: '监测待执行',
  running: '正在监测',
  recorded: '本轮已确认',
  delivery_pending: '事件待收取',
  source_unavailable: '采样读取失败',
  busy: '监测锁忙',
  failed: '监测未确认',
  stopping: '监测停止中',
  stopped: '监测已停止',
  late: '监测已超期',
};
export function monitorTopLabel(status: {
  response: IncidentMonitorStatus | undefined;
  pending: boolean;
}) {
  return status.response
    ? monitorShortLabels[status.response.state]
    : status.pending
      ? '监测读取中'
      : '监测待核对';
}
