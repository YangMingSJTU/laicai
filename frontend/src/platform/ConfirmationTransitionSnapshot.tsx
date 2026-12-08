import type { IncidentRow } from './incident-api';
import type {
  ConfirmationEvidence,
  ConfirmationRun,
  ConfirmationAttempt,
  ConfirmationReason,
} from './confirmation-transition-api';

const statuses: Record<string, string> = {
  waiting: '等待执行时点',
  queued: '已排队',
  running: '处理中',
  retry_wait: '等待重试',
  waiting_evidence: '等待原订单依据',
  succeeded: '执行已返回',
  failed: '失败',
  expired: '租期已过',
  unknown: '状态待核对',
  sampled_notice: '此前采样提醒',
};
const reasons: Record<ConfirmationReason, string> = {
  WINDOW_EXPIRED: '执行窗口已过',
  ATTEMPTS_EXHAUSTED: '尝试次数已用完',
  LEASE_EXPIRED: '处理租期已过',
  SOURCE_TEMPORARILY_UNAVAILABLE: '来源暂不可读取',
  SOURCE_NOT_VERIFIED: '来源尚未核验',
  INPUT_NOT_READY: '输入依据未就绪',
  INVALID_FROZEN_INPUT: '冻结输入未通过核验',
  RESEARCH_DISABLED: '研究功能未启用',
  INSTANCE_REVISION_CHANGED: '实例版本已变化',
  FROZEN_ENVIRONMENT_UNAVAILABLE: '冻结环境不可用',
  COMPUTE_TIME_LIMIT: '处理超过时限',
  PROCESSING_FAILED: '处理失败',
  TASK_FAILURE_UNKNOWN: '失败原因待核对',
  INSUFFICIENT_SAMPLES: '样本不足',
  OBSERVATION_ALREADY_EFFECTIVE: '已有有效观察',
  USER_CANCELLED: '用户取消',
  TASK_REASON_UNRECOGNIZED: '原因未识别',
  OPEN_EVIDENCE_MISSING: '原开盘证据尚缺',
  CORPORATE_EVIDENCE_WAIT: '公司行动依据待齐',
};
const reasonText = (v: ConfirmationReason | null) => (v === null ? '未记录原因' : reasons[v]);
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
export function ConfirmationTransitionSummary({ row }: { row: IncidentRow }) {
  const e = row.snapshot.confirmation_transition;
  if (!e) return null;
  const s = e.source_projection;
  return (
    <div className="incident-transition-summary" aria-label="当时原订单确认转换">
      <p>
        <strong>原订单确认</strong> {s.before ? statuses[s.before.status] : '首次保留行'} →{' '}
        {statuses[s.after.status]}
        {s.after.reason_code !== null && <span> · {reasonText(s.after.reason_code)}</span>}
      </p>
      {e.assessment === 'waiting' && <p>正常等待，未记为故障；不会补做另一个执行窗口。</p>}
      {e.fault && (
        <p>
          <strong>{e.fault.origin === 'sample' ? '此前采样提醒' : '原故障'}</strong>{' '}
          {statuses[e.fault.status]} · {reasonText(e.fault.reason_code)} ·{' '}
          {e.fault.attempt === null
            ? '未记录尝试编号'
            : e.fault.attempt === 0
              ? '尚无尝试编号'
              : `第 ${e.fault.attempt} 次尝试`}{' '}
          · {stamp(e.fault.occurred_at)}
        </p>
      )}
      {e.result && (
        <p>
          <strong>当时结果</strong>{' '}
          {e.result.status === 'unverified'
            ? '尚未通过不可变命令与前缀核验'
            : e.result.outcome === 'existing_terminal'
              ? '原订单已终态；本次未新增确认'
              : '本次完成原订单确认；可能没有成交'}
        </p>
      )}
      <p>
        来源发生 {stamp(row.source_occurred_at!)} · 平台收取 {stamp(row.recorded_at)} · 北京时间
      </p>
      <p>
        来源事件 #{s.id} · 平台版本 v{row.version}（含知悉，不是金融修订）
      </p>
      <p className="incident-transition-boundary">
        仅为已收取的当时记录，不代表当前健康、成交或资金已释放；知悉不改变原订单。
      </p>
    </div>
  );
}
const runFields = [
  'id',
  'status',
  'reason_code',
  'attempt',
  'created_at',
  'updated_at',
  'next_attempt_at',
  'lease_until',
] as const;
const attemptFields = [
  'run_id',
  'number',
  'status',
  'reason_code',
  'queued_at',
  'started_at',
  'finished_at',
] as const;
const names: Record<string, string> = {
  id: '任务编号',
  run_id: '任务编号',
  status: '当时状态',
  reason_code: '原因代码',
  attempt: '已登记尝试数',
  number: '尝试编号',
  created_at: '来源创建',
  updated_at: '来源更新',
  next_attempt_at: '后续尝试计划',
  lease_until: '租期截止',
  queued_at: '排队',
  started_at: '开始',
  finished_at: '结束',
};
function PublicRow({
  value,
  label,
}: {
  value: ConfirmationRun | ConfirmationAttempt | null;
  label: string;
}) {
  if (value === null)
    return (
      <div>
        <dt>{label}</dt>
        <dd>INSERT 没有旧行，不代表任务首次发生。</dd>
      </div>
    );
  // Explicit public field lists: never enumerate private journal/context material.
  return (
    <>
      {('id' in value ? runFields : attemptFields).map((key) => (
        <div key={`${label}:${key}`}>
          <dt>
            {label} · {names[key]}
          </dt>
          <dd>
            <code>{String((value as unknown as Record<string, unknown>)[key] ?? '未记录')}</code>
          </dd>
        </div>
      ))}
    </>
  );
}
export function ConfirmationTransitionFields({ evidence: e }: { evidence: ConfirmationEvidence }) {
  const s = e.source_projection,
    identity = s.identity,
    result = e.result;
  return (
    <>
      <div>
        <dt>公开投影合同 / 关系</dt>
        <dd>
          {s.contract} · {s.source_relation}
        </dd>
      </div>
      <div>
        <dt>来源事件 / 操作</dt>
        <dd>
          #{s.id} · {s.operation}；不是提交前缀或金融修订。
        </dd>
      </div>
      <div>
        <dt>数据库捕获时点</dt>
        <dd>{stamp(s.captured_at)}；不是提交时钟。</dd>
      </div>
      <div>
        <dt>接入记录时点</dt>
        <dd>{stamp(e.capture_started_at)}；不证明此前历史完整。</dd>
      </div>
      <div>
        <dt>可见策略账户</dt>
        <dd>
          <code>{identity.account_id}</code>
        </dd>
      </div>
      <div>
        <dt>实际账户侧 / 币种</dt>
        <dd>
          {identity.account_role === 'benchmark' ? '独立基准侧（仅公开可见策略所有者）' : '策略侧'}{' '}
          · {identity.currency}
        </dd>
      </div>
      <div>
        <dt>品种 / 数据范围</dt>
        <dd>{identity.instrument_id} · TEST 隔离样本，不是真实交易</dd>
      </div>
      <div>
        <dt>原订单公开引用</dt>
        <dd>
          <code>{identity.order_id}</code>
        </dd>
      </div>
      <div>
        <dt>原执行截止</dt>
        <dd>{stamp(identity.due_at)} · 北京时间</dd>
      </div>
      <div>
        <dt>私有绑定承诺</dt>
        <dd>
          <code>{identity.binding_fingerprint}</code>；后端不透明引用，不能从公开字段重算。
        </dd>
      </div>
      <div>
        <dt>私有来源承诺</dt>
        <dd>
          <code>{e.source_fingerprint}</code>；不是公开投影的哈希。
        </dd>
      </div>
      <div>
        <dt>所据平台前序事件</dt>
        <dd>
          <code>{e.basis_event_id ?? '没有前序平台事件'}</code>
        </dd>
      </div>
      {e.fault && (
        <div>
          <dt>此前问题引用</dt>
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
      )}
      <PublicRow value={s.before} label="OLD 公开行" />
      <PublicRow value={s.after} label="NEW 公开行" />
      {result && (
        <>
          <div>
            <dt>当时结果核验</dt>
            <dd>
              {result.status === 'verified' ? '已核对不可变命令与重演前缀' : '未通过核验'} ·{' '}
              <code>{result.reason}</code>
            </dd>
          </div>
          <div>
            <dt>结果边界</dt>
            <dd>
              {result.outcome === 'new_confirmation'
                ? '本次新增确认，可能没有成交；不据此推断现金已释放。'
                : result.outcome === 'existing_terminal'
                  ? '原订单已终态，本次未新增确认；不据此推断之前成交。'
                  : '不公开未经核验的金融锚点。'}
            </dd>
          </div>
          <div>
            <dt>结果来源依据</dt>
            <dd>
              Run 来源事件 #{result.run_source_event_id ?? '未记录'} · Attempt 来源事件 #
              {result.attempt_source_event_id ?? '未记录'}
            </dd>
          </div>
          {result.status === 'verified' && (
            <>
              <div>
                <dt>原命令公开引用</dt>
                <dd>
                  <code>{result.command_key}</code>
                </dd>
              </div>
              <div>
                <dt>当时响应修订</dt>
                <dd>{result.response_revision}；不是平台事件版本。</dd>
              </div>
              <div>
                <dt>响应状态承诺</dt>
                <dd>
                  <code>{result.response_state_hash}</code>
                </dd>
              </div>
              <div>
                <dt>重演前缀承诺</dt>
                <dd>
                  <code>{result.prefix_fingerprint}</code>
                </dd>
              </div>
              <div>
                <dt>确认公开引用</dt>
                <dd>
                  <code>{result.confirmation_reference ?? '没有新增确认引用'}</code>
                </dd>
              </div>
            </>
          )}
        </>
      )}
      <div>
        <dt>保留范围</dt>
        <dd>
          只展示接入后已收取的公开投影；隐藏账户、配对与提交身份不在本快照内，不能补造此前历史。
        </dd>
      </div>
    </>
  );
}
