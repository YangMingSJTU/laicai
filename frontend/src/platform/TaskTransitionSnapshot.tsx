import type { IncidentRow } from './incident-api';
import type {
  TaskSourceReason,
  TaskSourceStatus,
  TaskTransitionEvidence,
  TaskResultProof,
} from './task-transition-api';

const statusNames: Record<TaskSourceStatus, string> = {
  queued: '已排队',
  running: '运行中',
  retry_wait: '等待重试',
  succeeded: '执行已返回',
  failed: '失败',
  missed: '已错过',
  blocked: '受阻',
  cancelled: '已取消',
  expired: '已过期',
  unknown: '状态未识别',
};
const reasonNames: Record<TaskSourceReason, string> = {
  WINDOW_EXPIRED: '执行窗口已过',
  ATTEMPTS_EXHAUSTED: '尝试次数已用完',
  LEASE_EXPIRED: '处理租期已过',
  SOURCE_TEMPORARILY_UNAVAILABLE: '来源暂不可读取',
  SOURCE_NOT_VERIFIED: '来源尚未核验',
  INPUT_NOT_READY: '输入依据未就绪',
  INVALID_FROZEN_INPUT: '冻结输入未通过核验',
  RESEARCH_DISABLED: '研究功能未启用',
  INSTANCE_REVISION_CHANGED: '研究实例版本已变化',
  FROZEN_ENVIRONMENT_UNAVAILABLE: '冻结环境不可用',
  COMPUTE_TIME_LIMIT: '计算超过时限',
  PROCESSING_FAILED: '处理失败',
  TASK_FAILURE_UNKNOWN: '任务失败原因待核对',
  INSUFFICIENT_SAMPLES: '样本不足',
  OBSERVATION_ALREADY_EFFECTIVE: '已有有效观察',
  USER_CANCELLED: '用户取消',
  TASK_REASON_UNRECOGNIZED: '原因未识别',
};
const reasonText = (reason: TaskSourceReason | null) =>
  reason === null ? '未记录原因' : reasonNames[reason];
const resultReasons: Record<TaskResultProof['reason'], string> = {
  VERIFIED: '该次成果已核对',
  MISSING_REFERENCE: '缺少本次成果引用',
  IDENTITY_MISMATCH: '成果与捕获身份不一致',
  HASH_MISMATCH: '成果指纹未通过核验',
  INCOMPLETE_RESULT: '成果不完整或样本不足',
  REUSED_RESULT: '复用旧成果，未证明本次恢复',
  ATTEMPT_UNCONFIRMED: '尚未收到配对成功尝试',
  SOURCE_UNRECOGNIZED: '来源类型未识别，成果未核验',
};
function stamp(value: string) {
  return (
    <time dateTime={value} title={value}>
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
    </time>
  );
}
export function TaskTransitionSummary({ row }: { row: IncidentRow }) {
  const e = row.snapshot.task_transition;
  if (!e) return null;
  const before = e.source.before,
    after = e.source.after;
  return (
    <div className="incident-transition-summary" aria-label="当时来源转换">
      <p>
        <strong>{before?.status === after.status ? '当时更新' : '当时转换'}</strong>{' '}
        {before ? statusNames[before.status] : '首次保留行'} → {statusNames[after.status]}
        {after.reason_code !== null && <span> · {reasonText(after.reason_code)}</span>}
      </p>
      {e.result?.status === 'unverified' && (
        <p>
          <strong>成果待核对</strong> {resultReasons[e.result.reason]}
        </p>
      )}
      <p>
        来源发生 {stamp(row.source_occurred_at!)} · 平台收取 {stamp(row.recorded_at)} · 北京时间
      </p>
      <p>
        来源事件 #{e.source.id} · 平台版本 v{row.version}（含知悉，不是金融修订）
      </p>
      <p>
        <strong>原故障</strong> {statusNames[e.fault.status]} · {reasonText(e.fault.reason_code)} ·{' '}
        {e.fault.attempt === 0 ? '尚无尝试编号' : `第 ${e.fault.attempt} 次尝试`} ·{' '}
        {stamp(e.fault.occurred_at)}
      </p>
      <p className="incident-transition-boundary">
        仅为已收取的当时记录，不代表当前任务状态或积压已追平；取消不等于恢复，成果核对不授予交易许可。
      </p>
    </div>
  );
}
const names: Record<string, string> = {
  id: '任务编号',
  run_id: '任务编号',
  number: '尝试编号',
  status: '当时状态',
  reason_code: '原因代码',
  attempt: '已登记尝试数',
  created_at: '来源创建',
  updated_at: '来源更新',
  queued_at: '排队',
  started_at: '开始',
  finished_at: '结束',
  next_attempt_at: '后续尝试计划',
  lease_until: '租期截止',
  job_type: '任务类型',
  instrument_id: '品种',
  data_mode: '数据范围',
  kind: '研究类型',
  decision_date: '决策日期',
  window_start: '窗口开始',
  window_end: '窗口截止',
  release_id: '原发布',
  instance_revision: '研究实例修订',
  observation_id: '观察引用',
  snapshot_id: '输入快照',
  dataset_id: '冻结数据集',
  report_id: '回测报告',
};
function OwnFields({ value, label }: { value: object | null; label: string }) {
  if (value === null)
    return (
      <div>
        <dt>{label}</dt>
        <dd>INSERT 没有旧行，不代表任务首次发生。</dd>
      </div>
    );
  return (
    <>
      {Object.entries(value).map(([key, item]) => (
        <div key={`${label}:${key}`}>
          <dt>
            {label} · {names[key]}
          </dt>
          <dd>{item === null ? '未记录' : <code>{String(item)}</code>}</dd>
        </div>
      ))}
    </>
  );
}
export function TaskTransitionFields({ evidence: e }: { evidence: TaskTransitionEvidence }) {
  return (
    <>
      <div>
        <dt>来源合同 / 关系</dt>
        <dd>
          {e.source.contract} · {e.source.source_relation}
        </dd>
      </div>
      <div>
        <dt>来源事件 / 操作</dt>
        <dd>
          #{e.source.id} · {e.source.operation}；不是平台事件水位或金融修订。
        </dd>
      </div>
      <div>
        <dt>数据库捕获时点</dt>
        <dd>{stamp(e.source.captured_at)}；不是提交时钟。</dd>
      </div>
      <div>
        <dt>安装记录时点</dt>
        <dd>{stamp(e.capture_started_at)}；不证明此前历史完整。</dd>
      </div>
      <div>
        <dt>来源快照指纹</dt>
        <dd>
          <code>{e.source_fingerprint}</code>
        </dd>
      </div>
      <div>
        <dt>所据平台前序事件</dt>
        <dd>
          <code>{e.basis_event_id ?? '没有前序平台事件'}</code>
        </dd>
      </div>
      <div>
        <dt>原故障引用</dt>
        <dd>
          {e.fault.origin === 'source' ? (
            `来源事件 #${e.fault.source_event_id}`
          ) : (
            <>
              此前平台采样 <code>{e.fault.platform_event_id}</code>
            </>
          )}
        </dd>
      </div>
      <div>
        <dt>历史边界</dt>
        <dd>只包含接入后已保留的来源变化；不能补造更早历史，不证明当前健康。</dd>
      </div>
      <OwnFields value={e.source.before} label="OLD 自己的行" />
      <OwnFields value={e.source.after} label="NEW 自己的行" />
      {e.source.context && (
        <>
          <div>
            <dt>父身份上下文</dt>
            <dd>仅为本次 SQL 捕获时的父身份，不是 OLD 中过去的父状态。</dd>
          </div>
          <OwnFields value={e.source.context} label="捕获时父身份" />
        </>
      )}
      {e.result && (
        <>
          <div>
            <dt>当时成果核对</dt>
            <dd>
              {e.result.status === 'verified' ? '已核对哈希与捕获身份' : '未通过核验'} ·{' '}
              <code>{e.result.reason}</code>；不是当前业务状态或交易许可。
            </dd>
          </div>
          <div>
            <dt>成果类型 / 引用</dt>
            <dd>
              {e.result.artifact_kind} · <code>{e.result.artifact_id ?? '未记录'}</code>
            </dd>
          </div>
          <div>
            <dt>成果来源依据</dt>
            <dd>
              Run 来源事件 #{e.result.run_source_event_id ?? '未记录'} · Attempt 来源事件 #
              {e.result.attempt_source_event_id ?? '未记录'}；不是平台版本。
            </dd>
          </div>
        </>
      )}
    </>
  );
}
