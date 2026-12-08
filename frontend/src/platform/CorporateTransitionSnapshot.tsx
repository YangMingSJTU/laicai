import type { IncidentRow } from './incident-api';
import type {
  CorporatePublicJob,
  CorporateTransitionEvidence,
  CorporatePhase,
} from './corporate-transition-api';

const statuses = {
  waiting: '按计划等待',
  blocked: '检查受阻',
  ready: '检查已就绪',
  unknown: '状态待核对',
};
const phases: Record<CorporatePhase, string> = {
  record: '权益登记',
  accrue: '应收记账',
  pay: '支付记账',
  split: '份额调整',
};
const changes = {
  first: '首次出现输入引用',
  changed: '输入引用已变化',
  unchanged: '沿用原输入引用',
};
const reasons: Record<string, string> = {
  CORPORATE_EVIDENCE_MISSING: '行动依据待齐',
  CORPORATE_APPROVAL_EXPIRED: '行动审批时点待核验',
  ACTION_FINALIZATION_NOT_APPROVED: '最终条款待核验',
  ACTION_PAYMENT_UNCONFIRMED: '支付确认待齐',
  COVERAGE_UNPROVEN: '行动覆盖待核验',
  COVERAGE_INCOMPLETE: '行动覆盖不足',
  ACTION_ORDER_UNSETTLED: '原订单尚未结清',
  ACTION_EXECUTION_UNRESOLVED: '原执行尚未结清',
  CORPORATE_PROVIDER_UNAVAILABLE: '输入来源暂不可用',
  ACTION_TERMS_CONFLICT: '行动条款冲突',
  ACTION_FRACTIONAL_UNSUPPORTED: '零碎份额暂不支持',
  ACTION_SPLIT_ORDERING_CONFLICT: '份额调整顺序冲突',
  ACCOUNT_JOB_BLOCKED: '此前采样的行动检查受阻',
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
export function CorporateTransitionSummary({ row }: { row: IncidentRow }) {
  const e = row.snapshot.corporate_transition;
  if (!e) return null;
  const s = e.source_projection,
    result = e.result;
  return (
    <div className="incident-transition-summary" aria-label="当时公司行动转换">
      <p>
        <strong>公司行动</strong> {s.before ? statuses[s.before.status] : '首次保留行'} →{' '}
        {statuses[s.after.status]}
        {s.after.reason_code && <span> · {reasonText(s.after.reason_code)}</span>}
      </p>
      {e.assessment === 'waiting' && <p>正常等待行动依据，未记为故障。</p>}
      {e.fault && (
        <p>
          <strong>{e.fault.origin === 'sample' ? '此前采样提醒' : '原故障'}</strong>{' '}
          {reasonText(e.fault.reason_code)} · {stamp(e.fault.occurred_at)}
        </p>
      )}
      {e.legacy_check && <p>保留原检查引用，不据此虚构原故障。</p>}
      {result && (
        <p>
          <strong>当时检查依据</strong>{' '}
          {result.status === 'verified'
            ? `${changes[result.reference_change!]}；已核对原输入与完整账本前缀`
            : '阶段依据尚未通过核验，不展示金融阶段锚点'}
        </p>
      )}
      {result?.status === 'verified' && result.phase_counts && (
        <>
          <p>
            <strong>当时账本已记阶段</strong> 登记 {result.phase_counts.record} · 应收{' '}
            {result.phase_counts.accrue} · 支付 {result.phase_counts.pay} · 份额调整{' '}
            {result.phase_counts.split}
          </p>
          <p>
            {result.latest_phase ? (
              <>
                最近阶段：{phases[result.latest_phase.phase]} · r{result.latest_phase.revision}
              </>
            ) : (
              '该前缀尚无已记行动阶段'
            )}{' '}
            ·{' '}
            {result.remaining_phase_count === 0
              ? '当时检查无剩余阶段'
              : `当时仍有 ${result.remaining_phase_count} 个阶段待后续检查`}
          </p>
        </>
      )}
      <p>
        检查发生{' '}
        {s.after.last_checked_at ? stamp(s.after.last_checked_at) : '尚未检查，未记录业务时点'} ·
        平台收取 {stamp(row.recorded_at)} · 北京时间
      </p>
      <p>
        来源事件 #{s.id} · 平台版本 v{row.version}（含知悉，不是金融修订）
      </p>
      <p className="incident-transition-boundary">
        阶段是该前缀中当时已记的账本事实，不表示本次检查新增或真实资金到账；检查就绪不保证未来支付。知悉不是恢复。
      </p>
    </div>
  );
}
const jobFields = [
  'status',
  'reason_code',
  'last_seen_revision',
  'last_input_hash',
  'last_checked_at',
  'next_check_at',
] as const;
const names = {
  status: '当时状态',
  reason_code: '原因代码',
  last_seen_revision: '已检查修订',
  last_input_hash: '原输入引用',
  last_checked_at: '原检查时点',
  next_check_at: '当时后续计划',
};
function PublicJob({ value, label }: { value: CorporatePublicJob | null; label: string }) {
  if (value === null)
    return (
      <div>
        <dt>{label}</dt>
        <dd>INSERT 没有旧行，不证明此前历史完整。</dd>
      </div>
    );
  // Render only the public allowlist, never a raw job/account/source row.
  return (
    <>
      {jobFields.map((k) => (
        <div key={`${label}:${k}`}>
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
export function CorporateTransitionFields({
  evidence: e,
}: {
  evidence: CorporateTransitionEvidence;
}) {
  const s = e.source_projection,
    i = s.identity,
    r = e.result,
    old = e.legacy_check;
  return (
    <>
      <div>
        <dt>公开投影合同 / 关系</dt>
        <dd>
          {s.contract} · {s.source_relation}
        </dd>
      </div>
      <div>
        <dt>原提醒不透明主题</dt>
        <dd>
          <code>{s.subject_reference}</code>；不是可见账户编号，不能由所有者反算。
        </dd>
      </div>
      <div>
        <dt>可见策略所有者</dt>
        <dd>
          <code>{i.account_id}</code>
        </dd>
      </div>
      <div>
        <dt>实际账户侧 / 币种</dt>
        <dd>
          {i.account_role === 'benchmark' ? '独立基准侧（不公开隐藏账户编号）' : '策略侧'} ·{' '}
          {i.currency}
        </dd>
      </div>
      <div>
        <dt>品种 / 范围</dt>
        <dd>{i.instrument_id} · TEST 隔离样本，不是真实业绩</dd>
      </div>
      <div>
        <dt>稳定绑定承诺</dt>
        <dd>
          <code>{i.binding_fingerprint}</code>；不包含每次捕获的头，不从公开字段重算。
        </dd>
      </div>
      <div>
        <dt>本次捕获修订</dt>
        <dd>
          r{s.head_revision}；
          {i.account_role === 'benchmark'
            ? '属于独立基准侧，不是可见策略所有者的修订。'
            : '属于策略侧，不是平台事件版本。'}
        </dd>
      </div>
      <div>
        <dt>本次捕获头承诺</dt>
        <dd>
          <code>{s.head_fingerprint}</code>
        </dd>
      </div>
      <div>
        <dt>私有来源承诺</dt>
        <dd>
          <code>{e.source_fingerprint}</code>；不是公开投影的哈希。
        </dd>
      </div>
      <div>
        <dt>来源事件 / 操作</dt>
        <dd>
          #{s.id} · {s.operation}；不是已提交前缀或金融修订。
        </dd>
      </div>
      <div>
        <dt>数据库捕获</dt>
        <dd>{stamp(s.captured_at)}；不是业务检查或提交时钟。</dd>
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
        <>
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
          <div>
            <dt>故障时捕获 / 检查修订</dt>
            <dd>
              {e.fault.head_revision === null ? '未记录' : `r${e.fault.head_revision}`} /{' '}
              {e.fault.checked_revision === null ? '未记录' : `r${e.fault.checked_revision}`}
            </dd>
          </div>
        </>
      )}
      {old && (
        <>
          <div>
            <dt>原检查引用（不是原故障）</dt>
            <dd>
              <code>{old.platform_event_id}</code> ·{' '}
              {old.verification === 'verified' ? '当时已核验' : '当时未核验'} ·{' '}
              <code>{old.reason_code}</code>
            </dd>
          </div>
          <div>
            <dt>原检查参考</dt>
            <dd>
              {old.reference_kind} · {stamp(old.reference_at)}
            </dd>
          </div>
          <div>
            <dt>原检查不透明指纹</dt>
            <dd>
              <code>{old.record_fingerprint}</code>
            </dd>
          </div>
          <div>
            <dt>原检查业务时点 / 后续计划</dt>
            <dd>
              {old.source_checked_at ? stamp(old.source_checked_at) : '未记录'} /{' '}
              {old.next_check_at ? stamp(old.next_check_at) : '未记录'}；均保留原时点。
            </dd>
          </div>
          <div>
            <dt>原检查修订 / 收据引用</dt>
            <dd>
              {old.checked_revision === null ? '未记录' : `r${old.checked_revision}`} /{' '}
              <code>{old.receipt_id ?? '未记录'}</code>
            </dd>
          </div>
        </>
      )}
      <PublicJob value={s.before} label="OLD 公开检查" />
      <PublicJob value={s.after} label="NEW 公开检查" />
      {r && (
        <>
          <div>
            <dt>本次结果核验</dt>
            <dd>
              {r.status === 'verified' ? '固定检查、原输入与完整前缀阶段已核对' : '未通过核验'} ·{' '}
              <code>{r.reason}</code>
            </dd>
          </div>
          <div>
            <dt>结果来源依据</dt>
            <dd>来源事件 #{r.source_event_id ?? '未记录'}；不是平台版本。</dd>
          </div>
        </>
      )}
      {r?.status === 'verified' && r.receipt && (
        <>
          <div>
            <dt>输入引用变化</dt>
            <dd>{changes[r.reference_change!]}；只比较原 OLD/NEW 输入，不判断阶段是否新增。</dd>
          </div>
          <div>
            <dt>本次核验检查</dt>
            <dd>
              {stamp(r.source_checked_at!)} · r{r.checked_revision}
            </dd>
          </div>
          <div>
            <dt>原行动证据收据</dt>
            <dd>
              <code>{r.receipt.receipt_id}</code>
            </dd>
          </div>
          <div>
            <dt>原行动输入引用</dt>
            <dd>
              <code>{r.receipt.input_hash}</code>
            </dd>
          </div>
          <div>
            <dt>原证据覆盖区间</dt>
            <dd>
              {stamp(r.receipt.covered_from)} — {stamp(r.receipt.covered_through)} ·
              北京时间；只描述本收据原覆盖范围。
            </dd>
          </div>
          <div>
            <dt>原证据可用 / 记录时点</dt>
            <dd>
              {stamp(r.receipt.available_at)} / {stamp(r.receipt.recorded_at)}
              ；不是平台入库或本次封存时刻。
            </dd>
          </div>
          <div>
            <dt>原证据有效期</dt>
            <dd>{stamp(r.receipt.valid_until)}；只描述当时检查，不代表当前有效。</dd>
          </div>
          {r.latest_phase && (
            <>
              <div>
                <dt>最近已记阶段 / 金融修订</dt>
                <dd>
                  {phases[r.latest_phase.phase]} · r{r.latest_phase.revision}
                </dd>
              </div>
              <div>
                <dt>阶段经济 / 处理时点</dt>
                <dd>
                  {stamp(r.latest_phase.effective_at)} / {stamp(r.latest_phase.processed_at)}
                  ；不是数据库提交时刻。
                </dd>
              </div>
              {(
                [
                  ['原阶段事实引用', r.latest_phase.fact_reference],
                  ['原行动引用', r.latest_phase.action_reference],
                  ['原条款承诺', r.latest_phase.terms_fingerprint],
                  ['原阶段收据引用', r.latest_phase.receipt_reference],
                ] as const
              ).map(([label, value]) => (
                <div key={label}>
                  <dt>{label}</dt>
                  <dd>
                    <code>{value}</code>
                  </dd>
                </div>
              ))}
            </>
          )}
          {(
            [
              ['完整阶段集合承诺', r.phases_fingerprint],
              ['本次捕获头承诺', r.head_fingerprint],
              ['完整重演前缀承诺', r.prefix_fingerprint],
            ] as const
          ).map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>
                <code>{value}</code>
              </dd>
            </div>
          ))}
        </>
      )}
      <div>
        <dt>核验边界</dt>
        <dd>
          仅展示当时固定前缀内的阶段与原来源 gate
          核验，不含隐藏账户或原金融内容，不证明真实资金到账、当前健康、交易许可或未来阶段完成。
        </dd>
      </div>
    </>
  );
}
