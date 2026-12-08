import type { IncidentRow } from './incident-api';
import type { DecisionTransitionEvidence, DecisionWindow } from './decision-transition-api';
const statuses = {
  waiting: '登记待检查',
  waiting_input: '等待正式输入',
  blocked: '检查受阻',
  submitted: '原登记已提交',
  no_trade: '原登记无需下单',
  missed: '原登记错过',
  superseded: '原登记已替代',
  unknown: '状态待核对',
};
const reasons: Record<string, string> = {
  REGISTERED_FORMAL_OBSERVATION_REQUIRED: '正式输入待齐',
  ACTIVE_ORDER_REQUIRES_CONFIRMATION: '原订单待确认',
  RESUME_EVIDENCE_MISSING: '运行依据待齐',
  RESUME_EVIDENCE_EXPIRED: '运行依据待更新',
  RESUME_HISTORY_INSUFFICIENT: '原历史样本不足',
  RESUME_EXECUTION_COVERAGE_INCOMPLETE: '执行覆盖待齐',
  DECISION_CHECK_BLOCKED: '此前采样检查受阻',
  DECISION_WINDOW_MISSED: '此前已登记错过',
  TARGET_ALREADY_MET: '目标仓位已满足',
  CASH_RESERVE_LIMIT: '现金储备约束',
  BELOW_LOT_SIZE: '不足最小交易单位',
  WINDOW_EXPIRED: '原窗口已过期',
  REGISTERED_VALIDITY_EXPIRED: '原输入有效期已过',
  RESUME_EPOCH_INACTIVE: '原运行阶段已失效',
  DECISION_FAILED: '原决策检查失败',
};
const reasonText = (value: string | null) =>
  value === null ? '未记录原因' : (reasons[value] ?? value);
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
const scopes = {
  submit_fact_and_command: '原提交事实与命令已核对，尚非成交',
  no_trade_receipt_and_command: '原无需下单收据与命令已核对',
  captured_terminal_and_binding: '原登记终态与绑定已核对，非金融因果证明',
};
export function DecisionTransitionSummary({ row }: { row: IncidentRow }) {
  const e = row.snapshot.decision_transition;
  if (!e) return null;
  const s = e.source_projection,
    i = s.identity,
    r = e.result;
  return (
    <div className="incident-transition-summary" aria-label="当时决策窗口转换">
      <p>
        <strong>原决策窗口</strong> {s.before ? statuses[s.before.status] : '首次保留行'} →{' '}
        {statuses[s.after.status]}
        {s.after.reason_code && <span> · {reasonText(s.after.reason_code)}</span>}
      </p>
      <p>
        <strong>登记前缀 P{s.prefix.revision}</strong> · 不是当时账户投影 H，也不是平台事件版本。
      </p>
      <p>
        决策收盘 {stamp(i.decision_close)} · 原窗口 {stamp(i.window_start)} — {stamp(i.window_end)}
      </p>
      {e.assessment === 'waiting' && <p>原窗口正常等待，未记为故障，也不是策略选择不交易。</p>}
      {e.fault && (
        <p>
          <strong>{e.fault.origin === 'sample' ? '此前采样故障' : '原故障'}</strong>{' '}
          {reasonText(e.fault.reason_code)} · {stamp(e.fault.occurred_at)}
        </p>
      )}
      {e.missed && (
        <p>
          <strong>原已登记错过 · 历史保留</strong> {stamp(e.missed.occurred_at)}
          ；不能补做，后续窗口不恢复本条 missed。
        </p>
      )}
      {e.legacy_notice && (
        <p>
          {e.legacy_notice.reason_code === 'DECISION_WINDOW_OVERDUE'
            ? '原采样是自然过截止提醒，不据此虚构已登记 missed。'
            : '保留原采样提醒口径，不虚构故障或新的 missed。'}
        </p>
      )}
      {r && (
        <p>
          <strong>当时结果依据</strong>{' '}
          {r.status === 'verified' ? scopes[r.verification!] : '原登记已终态，结果依据尚未通过核验'}
        </p>
      )}
      {r?.status === 'verified' && r.reference && (
        <p>
          原消费时点 {stamp(r.reference.original_processed_at)} · 原修订 r
          {r.reference.original_revision}
          {r.reference.receipt_sequence !== null && (
            <> · 收据水位 #{r.reference.receipt_sequence}</>
          )}
          （不是本次检查新增）
        </p>
      )}
      {s.after.successor_reason_code && (
        <p>
          原结果另行保留；当次后继覆盖不足。同一检查的后继更新不编造新的发现时点，不证明后来仍无后继。
        </p>
      )}
      {e.legacy_notice?.reason_code === 'DECISION_NEXT_COVERAGE_MISSING' &&
        s.after.successor_reason_code === null && (
          <p>
            原采样已记录当次后继覆盖缺口，仍保留为未解决；补收原终态不撤销该提醒，也不证明后来仍无后继。
          </p>
        )}
      <p>
        原检查 {s.after.last_checked_at ? stamp(s.after.last_checked_at) : '尚无检查记录'} · 原计划{' '}
        {s.after.next_check_at ? stamp(s.after.next_check_at) : '无后续检查计划'}
      </p>
      <p>
        平台收取 {stamp(row.recorded_at)} · 来源事件 #{s.id} · 平台版本 v{row.version} · 北京时间
      </p>
      <p className="incident-transition-boundary">
        自然过截止不是已持久化
        missed；无需下单不等于成交或交易许可。终态核验不补单、不证明后台持续在线；知悉不是恢复。
      </p>
    </div>
  );
}
const fields = [
  'status',
  'reason_code',
  'successor_reason_code',
  'last_checked_at',
  'next_check_at',
  'order_fingerprint',
] as const;
const names = {
  status: '原状态',
  reason_code: '原原因',
  successor_reason_code: '当次后继缺口',
  last_checked_at: '原检查时点',
  next_check_at: '原后续计划',
  order_fingerprint: '原订单承诺',
};
function PublicWindow({ value, label }: { value: DecisionWindow | null; label: string }) {
  if (value === null)
    return (
      <div>
        <dt>{label}</dt>
        <dd>INSERT 没有旧行，不证明此前历史完整。</dd>
      </div>
    );
  return (
    <>
      {fields.map((k) => (
        <div key={label + k}>
          <dt>
            {label} · {names[k]}
          </dt>
          <dd>
            <code>{String(value[k] ?? '未记录')}</code>
          </dd>
        </div>
      ))}
    </>
  );
}
export function DecisionTransitionFields({
  evidence: e,
}: {
  evidence: DecisionTransitionEvidence;
}) {
  const s = e.source_projection,
    i = s.identity,
    r = e.result;
  return (
    <>
      <div>
        <dt>公开投影合同 / 关系</dt>
        <dd>
          {s.contract} · {s.source_relation}
        </dd>
      </div>
      <div>
        <dt>可见策略所有者 / 原发布</dt>
        <dd>
          <code>{i.account_id}</code> / <code>{i.release_id}</code>
        </dd>
      </div>
      <div>
        <dt>品种 / 币种 / 范围</dt>
        <dd>
          {i.instrument_id} · {i.currency} · TEST 隔离样本，不是真实业绩
        </dd>
      </div>
      <div>
        <dt>原窗口不透明主题</dt>
        <dd>
          <code>{s.subject_reference}</code>；窗口和运行阶段独立，不由可见所有者反算。
        </dd>
      </div>
      {(
        [
          ['账户绑定承诺', i.binding_fingerprint],
          ['原窗口承诺', i.window_fingerprint],
          ['原运行阶段承诺', i.resume_fingerprint],
          ['私有来源承诺', e.source_fingerprint],
        ] as const
      ).map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>
            <code>{value}</code>；后端已核的 opaque 承诺，不在客户端重算。
          </dd>
        </div>
      ))}
      <div>
        <dt>原运行阶段修订 / 处理</dt>
        <dd>
          r{i.resume_revision} · {stamp(i.resume_processed_at)}
        </dd>
      </div>
      <div>
        <dt>原登记创建</dt>
        <dd>{stamp(i.created_at)}；不是本次平台收取。</dd>
      </div>
      <div>
        <dt>执行开盘 / 收盘</dt>
        <dd>
          {stamp(i.opens_at)} — {stamp(i.execution_closes_at)}
        </dd>
      </div>
      <div>
        <dt>登记前缀 P</dt>
        <dd>
          P{s.prefix.revision} · <code>{s.prefix.state_fingerprint}</code>
          ；已登记事实前缀，不等于当时账户投影 H。
        </dd>
      </div>
      <div>
        <dt>来源事件 / 操作 / 捕获</dt>
        <dd>
          #{s.id} · {s.operation} · {stamp(s.captured_at)}；不是提交时钟或新消费时点。
        </dd>
      </div>
      <div>
        <dt>接入边界</dt>
        <dd>{stamp(e.capture_started_at)}；不证明此前历史完整。</dd>
      </div>
      <div>
        <dt>所据平台前序事件</dt>
        <dd>
          <code>{e.basis_event_id ?? '没有前序平台事件'}</code>
        </dd>
      </div>
      {e.fault && (
        <div>
          <dt>原故障引用</dt>
          <dd>
            {e.fault.origin === 'source' ? (
              `来源事件 #${e.fault.source_event_id}`
            ) : (
              <>
                此前采样 <code>{e.fault.platform_event_id}</code>
              </>
            )}
          </dd>
        </div>
      )}
      {e.missed && (
        <div>
          <dt>原 missed 引用</dt>
          <dd>
            {e.missed.origin === 'source' ? (
              `来源事件 #${e.missed.source_event_id}`
            ) : (
              <>
                此前采样 <code>{e.missed.platform_event_id}</code>
              </>
            )}{' '}
            · {reasonText(e.missed.reason_code)}；永久保留原时点，不由新窗口恢复。
          </dd>
        </div>
      )}
      {e.legacy_notice && (
        <>
          <div>
            <dt>原采样提醒引用</dt>
            <dd>
              <code>{e.legacy_notice.platform_event_id}</code> ·{' '}
              <code>{e.legacy_notice.reason_code}</code> · {e.legacy_notice.source_status}
            </dd>
          </div>
          <div>
            <dt>原采样发生 / 检查</dt>
            <dd>
              {stamp(e.legacy_notice.occurred_at)} /{' '}
              {e.legacy_notice.source_checked_at
                ? stamp(e.legacy_notice.source_checked_at)
                : '尚未检查'}
            </dd>
          </div>
          <div>
            <dt>原采样摘要承诺</dt>
            <dd>
              <code>{e.legacy_notice.record_fingerprint}</code>
              ；后端由原采样核验，客户端不作密码学复算。
            </dd>
          </div>
        </>
      )}
      <PublicWindow value={s.before} label="OLD 公开登记" />
      <PublicWindow value={s.after} label="NEW 公开登记" />
      {r?.status === 'verified' && s.no_trade && (
        <div>
          <dt>原无需下单收据公开锚</dt>
          <dd>
            #{s.no_trade.sequence} · 原修订 r{s.no_trade.account_revision} ·{' '}
            {stamp(s.no_trade.consumed_at)} · <code>{s.no_trade.reference_fingerprint}</code>
            ；原收据登记不是本次新增金融事实。
          </dd>
        </div>
      )}
      {r && (
        <div>
          <dt>本次结果核验</dt>
          <dd>
            {r.status === 'verified' ? '已核对限定证明范围' : '未通过核验'} ·{' '}
            <code>{r.reason}</code>
          </dd>
        </div>
      )}
      {r?.status === 'verified' && (
        <>
          <div>
            <dt>限定证明范围</dt>
            <dd>
              {scopes[r.verification!]}；
              {r.verification === 'no_trade_receipt_and_command'
                ? '仅核对原收据命令与注册／规划引用，不声称四源审批重演或交易许可。'
                : r.verification === 'captured_terminal_and_binding'
                  ? '只核对原登记终态与绑定，不证明金融成因或资金变化。'
                  : '提交不等于订单确认、成交或资金释放。'}
            </dd>
          </div>
          <div>
            <dt>所核原检查 / 来源事件</dt>
            <dd>
              {stamp(r.source_checked_at!)} · #{r.source_event_id}
            </dd>
          </div>
          <div>
            <dt>已核登记前缀 P / 完整前缀承诺</dt>
            <dd>
              P{r.prefix!.revision} · <code>{r.prefix!.prefix_fingerprint}</code>
            </dd>
          </div>
          {r.reference && (
            <>
              <div>
                <dt>原消费类型 / 引用</dt>
                <dd>
                  {r.reference.kind === 'submit_fact' ? '原提交事实' : '原无需下单收据'} ·{' '}
                  <code>{r.reference.reference_fingerprint}</code>
                </dd>
              </div>
              <div>
                <dt>原消费修订 / 处理时点</dt>
                <dd>
                  r{r.reference.original_revision} · {stamp(r.reference.original_processed_at)}
                  ；允许晚些检查修复，不重写原窗内消费时点。
                </dd>
              </div>
              {r.reference.order_fingerprint && (
                <div>
                  <dt>原订单承诺</dt>
                  <dd>
                    <code>{r.reference.order_fingerprint}</code>；不公开原订单内容。
                  </dd>
                </div>
              )}
            </>
          )}
        </>
      )}
      <div>
        <dt>核验边界</dt>
        <dd>
          这是当时原窗口登记，不是当前
          attention、完整金融因果或权限证明；当前关注由原独立协议核验。后续窗口不能改写本条
          missed，原计划和后继登记不证明已执行。
        </dd>
      </div>
    </>
  );
}
