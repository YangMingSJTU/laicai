import {
  findMonitorCommand,
  MonitorApiError,
  monitorRejectionMessage,
  submitMonitorCommand,
  validMonitorCommand,
  type MonitorCommand,
} from './monitor-api';

const KEY = 'laicai.monitor.pending-command.v1';
type CommandState = {
  command: MonitorCommand | null;
  busy: boolean;
  notFound: boolean;
  message: string;
  confirmedGeneration: number;
};
function restored(): CommandState {
  let command: MonitorCommand | null = null;
  try {
    const raw = sessionStorage.getItem(KEY);
    const value: unknown = raw ? JSON.parse(raw) : null;
    if (validMonitorCommand(value)) command = value;
  } catch {
    // Browser storage is optional; the mounted command still keeps its identity.
  }
  return {
    command,
    busy: false,
    notFound: false,
    message: command ? '保留了此前未确认的操作。先用原请求核对结果。' : '',
    confirmedGeneration: 0,
  };
}
let state = restored();
const listeners = new Set<() => void>();
function update(next: CommandState) {
  state = next;
  try {
    if (next.command) sessionStorage.setItem(KEY, JSON.stringify(next.command));
    else sessionStorage.removeItem(KEY);
  } catch {
    // Never replace a pending key when storage is unavailable.
  }
  listeners.forEach((listener) => listener());
}
export const monitorCommands = {
  getSnapshot: () => state,
  getConfirmedGeneration: () => state.confirmedGeneration,
  subscribe(listener: () => void) {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },
  async submit(command: MonitorCommand): Promise<boolean> {
    if (state.command || state.busy) return false;
    update({
      command,
      busy: true,
      notFound: false,
      message: '正在等待规则保存确认。',
      confirmedGeneration: state.confirmedGeneration,
    });
    return settle(command, 'submit');
  },
  async check(): Promise<boolean> {
    const command = state.command;
    if (!command || state.busy) return false;
    update({ ...state, busy: true, notFound: false, message: '正在核对原请求。' });
    return settle(command, 'check');
  },
  async retryOriginal(): Promise<boolean> {
    const command = state.command;
    if (!command || state.busy || !state.notFound) return false;
    update({ ...state, busy: true, notFound: false, message: '正在按原参数重试原请求。' });
    return settle(command, 'submit');
  },
};
async function settle(command: MonitorCommand, action: 'submit' | 'check') {
  try {
    if (action === 'check') await findMonitorCommand(command);
    else await submitMonitorCommand(command);
    update({
      command: null,
      busy: false,
      notFound: false,
      message: '规则已确认，正在重读当前监控。',
      confirmedGeneration: state.confirmedGeneration + 1,
    });
    return true;
  } catch (error) {
    if (
      action === 'submit' &&
      error instanceof MonitorApiError &&
      error.code === 'REJECTED' &&
      error.rejection
    ) {
      update({
        command: null,
        busy: false,
        notFound: false,
        message: monitorRejectionMessage(error),
        confirmedGeneration: state.confirmedGeneration,
      });
      return false;
    }
    const notFound =
      action === 'check' && error instanceof MonitorApiError && error.code === 'NOT_FOUND';
    update({
      command,
      busy: false,
      notFound,
      message: notFound
        ? '尚未找到原请求的确认。可以继续核对，或明确使用同一个请求与原参数重试。'
        : '尚未取得本次操作的确认。原请求与参数已保留，请先核对结果。',
      confirmedGeneration: state.confirmedGeneration,
    });
    return false;
  }
}
