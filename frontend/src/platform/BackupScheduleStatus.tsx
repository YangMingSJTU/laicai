import { useEffect, useRef, useState } from 'react';
import { Archive, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import {
  BackupScheduleError,
  getBackupScheduleStatus,
  type BackupScheduleRun,
  type BackupScheduleStatus as Status,
  type BackupTaskState,
} from './backup-schedule-api';
import './backup-schedule.css';

type Reading =
  | { state: 'idle' | 'pending' | 'unavailable' | 'forbidden'; value: null }
  | { state: 'received'; value: Status };
const TASK: Record<BackupTaskState, string> = {
  absent: '计划尚未安装',
  ready: '已计划',
  running: '系统任务运行中',
  disabled: '计划已停用',
  queued: '系统任务排队中',
  mismatch: '计划不匹配',
  unavailable: '任务状态未确认',
};
const RUN: Record<BackupScheduleRun['status'], string> = {
  running: '处理中（任务报告）',
  created: '已生成归档（任务报告）',
  not_due: '本周期无需新增归档',
  rejected: '本次处理被拒绝',
  unconfirmed: '本次结果未确认',
};
const BINDING = {
  disabled: '计划未配置本机操作登记',
  configured: '计划已冻结本机登记目录配置',
  unconfirmed: '计划的本机登记目录配置未确认',
};
const REASONS = {
  SCHEDULE_UNAVAILABLE: '暂未取得本机计划状态，请检查本机CLI后重新核对。',
  SCHEDULE_INVALID: '计划记录未通过核验，请使用本机CLI核对原记录。',
  SCHEDULE_TARGET_CHANGED: '当前连接目标与原计划不匹配，不能沿用原计划状态。',
  SCHEDULE_UNSUPPORTED: '当前环境不支持此本机计划，未确认自动备份安排。',
};
function Clock({ value }: { value: string }) {
  return (
    <time dateTime={value}>
      {new Intl.DateTimeFormat('zh-CN', {
        timeZone: 'Asia/Shanghai',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false,
      }).format(new Date(value))}
      <span> · 北京时间</span>
    </time>
  );
}
function nextHint(state: BackupTaskState) {
  if (state === 'ready' || state === 'queued') return '系统任务未返回下次时点';
  if (state === 'running') return '当前正在处理，下次时点未确认';
  return TASK[state];
}

export function BackupScheduleStatus() {
  const [reading, setReading] = useState<Reading>({ state: 'idle', value: null });
  const request = useRef<AbortController | null>(null);
  useEffect(
    () => () => {
      request.current?.abort();
      request.current = null;
    },
    [],
  );
  async function check() {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setReading({ state: 'pending', value: null });
    try {
      const value = await getBackupScheduleStatus(controller.signal);
      if (request.current === controller && !controller.signal.aborted)
        setReading({ state: 'received', value });
    } catch (error) {
      if (request.current === controller && !controller.signal.aborted)
        setReading({
          state:
            error instanceof BackupScheduleError && error.code === 'FORBIDDEN'
              ? 'forbidden'
              : 'unavailable',
          value: null,
        });
    } finally {
      if (request.current === controller) request.current = null;
    }
  }
  const value = reading.value;
  const available = value?.state === 'available' ? value : null;
  const label =
    reading.state === 'pending'
      ? '正在核对'
      : reading.state === 'unavailable' || reading.state === 'forbidden'
        ? '当前状态未确认'
        : value?.state === 'unconfigured'
          ? '尚未配置'
          : value?.state === 'unavailable'
            ? '计划状态不可核对'
            : available
              ? '已取得计划记录'
              : '尚未核对';
  const hint =
    reading.state === 'pending'
      ? '正在读取当前计划与任务报告，旧核对结果已撤下。'
      : reading.state === 'forbidden'
        ? '当前访问未获允许，备份记录已收起。请核对访问状态后再试。'
        : reading.state === 'unavailable'
          ? '未取得符合协议的当前备份状态。可重新核对，不沿用旧成功记录。'
          : value?.state === 'unconfigured'
            ? '尚未配置可核对的每日备份计划。请使用本机备份CLI配置与安装；本页不会安装系统任务。'
            : value?.state === 'unavailable'
              ? REASONS[value.reason_code]
              : '核对当前连接服务的本机计划；与页面的数据模式无关，点击后才读取。';
  return (
    <section className="backup-schedule-status" aria-label="每日备份状态">
      <div className="backup-schedule-heading">
        <div className="backup-schedule-caption">
          <Archive size={17} aria-hidden="true" />
          <strong>每日备份</strong>
          <span role="status">{label}</span>
        </div>
        <Button
          variant="outline"
          size="small"
          disabled={reading.state === 'pending'}
          onClick={() => void check()}
        >
          <RefreshCw size={14} aria-hidden="true" />
          核对备份状态
        </Button>
      </div>
      <p className="backup-schedule-hint">{hint}</p>
      {available && (
        <>
          <dl className="backup-schedule-core">
            <div>
              <dt>计划状态</dt>
              <dd>{TASK[available.plan.task_state]}</dd>
              <small>每日03:00 · 北京时间 · 保留30天</small>
            </div>
            <div>
              <dt>下次计划</dt>
              <dd>
                {available.plan.next_run_at ? <Clock value={available.plan.next_run_at} /> : '—'}
              </dd>
              {!available.plan.next_run_at && <small>{nextHint(available.plan.task_state)}</small>}
            </div>
            <div>
              <dt>最近归档记录</dt>
              <dd>
                {available.last_archive ? (
                  <Clock value={available.last_archive.completed_at} />
                ) : (
                  '暂无归档记录'
                )}
              </dd>
              {available.last_archive && <small>原任务报告：归档目录已核（toc_only）</small>}
            </div>
            <div>
              <dt>最近一次处理</dt>
              <dd>{available.last_run ? RUN[available.last_run.status] : '暂无运行记录'}</dd>
              {available.last_run && (
                <small>
                  {available.last_run.finished_at
                    ? '结束于 '
                    : available.last_run.status === 'unconfirmed'
                      ? '结束回执未确认；开始于 '
                      : '开始于 '}
                  <Clock value={available.last_run.finished_at ?? available.last_run.started_at} />
                </small>
              )}
            </div>
          </dl>
          <p className="backup-schedule-hint">
            需要当前用户登录；错过计划后可能延后执行，不保证即时补跑。
          </p>
          <p className="backup-schedule-hint backup-schedule-binding">
            {BINDING[available.plan.host_journal_binding]}。
            这里只反映计划冻结的配置，不保证系统任务已运行或本机登记成功。
          </p>
          {available.last_run?.status === 'unconfirmed' && (
            <p className="backup-schedule-warning" role="alert">
              最近一次处理结果未确认；较早的归档记录不能证明这次处理完成。请通过本机CLI核对原结果。
            </p>
          )}
          {available.last_run?.status === 'rejected' && (
            <p className="backup-schedule-warning" role="alert">
              最近一次处理被拒绝，未确认生成新的归档；已有记录仍按原时点展示。
            </p>
          )}
        </>
      )}
      {value && (
        <details className="backup-schedule-evidence">
          <summary>查看计划与归档依据</summary>
          <dl>
            <div>
              <dt>本次核对 · UTC</dt>
              <dd>
                <time dateTime={value.checked_at}>{value.checked_at}</time>
              </dd>
            </div>
            {available && (
              <>
                <div>
                  <dt>计划标识</dt>
                  <dd>
                    <code>{available.plan.id}</code>
                  </dd>
                </div>
                <div>
                  <dt>计划登记 · UTC</dt>
                  <dd>
                    <time dateTime={available.plan.created_at}>{available.plan.created_at}</time>
                  </dd>
                </div>
                <div>
                  <dt>任务状态</dt>
                  <dd>
                    <code>{available.plan.task_state}</code>
                  </dd>
                </div>
                <div>
                  <dt>计划本机登记配置</dt>
                  <dd>{BINDING[available.plan.host_journal_binding]}</dd>
                </div>
                {available.last_run && (
                  <>
                    <div>
                      <dt>处理标识</dt>
                      <dd>
                        <code>{available.last_run.id}</code>
                      </dd>
                    </div>
                    <div>
                      <dt>处理开始 · UTC</dt>
                      <dd>
                        <time dateTime={available.last_run.started_at}>
                          {available.last_run.started_at}
                        </time>
                      </dd>
                    </div>
                    <div>
                      <dt>处理结束 · UTC</dt>
                      <dd>
                        {available.last_run.finished_at ? (
                          <time dateTime={available.last_run.finished_at}>
                            {available.last_run.finished_at}
                          </time>
                        ) : available.last_run.status === 'unconfirmed' ? (
                          '结束回执未确认'
                        ) : (
                          '尚未收到结束记录'
                        )}
                      </dd>
                    </div>
                    {available.last_run.reason_code && (
                      <div>
                        <dt>处理原因</dt>
                        <dd>
                          <code>{available.last_run.reason_code}</code>
                        </dd>
                      </div>
                    )}
                    {available.last_run.backup_id && (
                      <div>
                        <dt>本次归档标识</dt>
                        <dd>
                          <code>{available.last_run.backup_id}</code>
                        </dd>
                      </div>
                    )}
                  </>
                )}
                {available.last_archive && (
                  <>
                    <div>
                      <dt>最近归档标识</dt>
                      <dd>
                        <code>{available.last_archive.id}</code>
                      </dd>
                    </div>
                    <div>
                      <dt>原完成时点 · UTC</dt>
                      <dd>
                        <time dateTime={available.last_archive.completed_at}>
                          {available.last_archive.completed_at}
                        </time>
                      </dd>
                    </div>
                    <div>
                      <dt>原核验范围</dt>
                      <dd>
                        <code>toc_only</code> · 归档目录可读
                      </dd>
                    </div>
                  </>
                )}
              </>
            )}
            {value.reason_code && (
              <div>
                <dt>核对原因</dt>
                <dd>
                  <code>{value.reason_code}</code>
                </dd>
              </div>
            )}
          </dl>
        </details>
      )}
      <p className="backup-schedule-boundary">
        本页只读，不创建归档或执行恢复。本次未重验归档；恢复另验。计划安装、修改与移除使用本机CLI。
      </p>
    </section>
  );
}
