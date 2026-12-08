import type { IncidentRow } from './incident-api';
import type {
  ValuationPublicJob,
  ValuationReason,
  ValuationTransitionEvidence,
} from './valuation-transition-api';

const statuses = {
  waiting: '按计划等待',
  blocked: '检查受阻',
  incomplete: '仍有估值缺项',
  ready: '检查已就绪',
  unknown: '状态待核对',
};
const reasons: Record<ValuationReason, string> = {
  VALUATION_EVIDENCE_MISSING: '估值依据待齐',
  VALUATION_CALENDAR_UNAPPROVED: '日历依据待核验',
  VALUATION_MARKET_UNAPPROVED: '行情用途待核验',
  VALUATION_ACTIONS_UNAPPROVED: '行动依据待核验',
  EXECUTION_UNRESOLVED: '原订单尚未结清',
  PRICE_MISSING: '价格尚缺',
  PRICE_STALE: '价格时点不足',
  ACTION_COVERAGE_MISSING: '行动覆盖尚缺',
  ACTION_COVERAGE_INCOMPLETE: '行动覆盖不足',
  CORPORATE_ACTION_UNACCOUNTED: '公司行动尚未核算',
  ACCOUNT_INTEGRITY_ISSUE: '账户完整性待核对',
  VALUATION_HISTORY_INVALID: '历史未通过核验',
  VALUATION_SNAPSHOT_PRICE_MISMATCH: '价格与快照不一致',
  VALUATION_ARTIFACT_MISMATCH: '封存依据不一致',
  VALUATION_PROVIDER_UNAVAILABLE: '输入来源暂不可用',
  VALUATION_PROVIDER_STORAGE_UNAVAILABLE: '输入存储暂不可用',
  VALUATION_PRICE_FROM_FUTURE: '价格时点超出范围',
  VALUATION_CLOSE_MISMATCH: '收盘时点不一致',
  VALUATION_PRICE_IDENTITY_MISMATCH: '价格身份不一致',
  VALUATION_DUPLICATE_PRICE: '价格依据重复',
  VALUATION_CLOCK_INVALID: '检查时钟未通过核验',
  VALUATION_DATABASE_MISMATCH: '数据库身份不一致',
  VALUATION_FAILED: '估值处理失败',
  VALUATION_HEAD_REGRESSED: '捕获前缀发生倒退',
  VALUATION_JOB_NOT_FOUND: '估值检查不存在',
  VALUATION_JOB_STATE_INVALID: '检查状态未通过核验',
  VALUATION_RECHECK_NOT_FUTURE: '后续计划时点异常',
  VALUATION_REFERENCE_INVALID: '报告引用未通过核验',
  VALUATION_CLOCK_REGRESSED: '检查时点倒退',
  VALUATION_REPORT_INVALID: '报告未通过核验',
  VALUATION_ACTION_INPUT_INVALID: '行动输入未通过核验',
  VALUATION_CALENDAR_INPUT_INVALID: '日历输入未通过核验',
  VALUATION_INPUT_INVALID: '估值输入未通过核验',
  VALUATION_INPUT_TIME_INVALID: '输入时点未通过核验',
  VALUATION_PRICE_INPUT_INVALID: '价格输入未通过核验',
  VALUATION_ACCOUNT_IDENTITY_MISMATCH: '账户身份不一致',
  VALUATION_ACTION_FROM_FUTURE: '行动时点超出范围',
  VALUATION_ACTION_IDENTITY_MISMATCH: '行动身份不一致',
  VALUATION_DUPLICATE_ACTION: '行动依据重复',
  VALUATION_HASH_INVALID: '指纹未通过核验',
  VALUATION_STATE_HASH_MISMATCH: '状态指纹不一致',
  VALUATION_TIME_INVALID: '估值时点未通过核验',
  VALUATION_REASON_UNRECOGNIZED: '原因未识别',
};
const reasonText = (v: ValuationReason | 'ACCOUNT_JOB_BLOCKED' | null) =>
  v === null ? '未记录原因' : v === 'ACCOUNT_JOB_BLOCKED' ? '此前采样的估值检查受阻' : reasons[v];
const changes = {
  first: '首次出现报告引用',
  changed: '报告引用已变化',
  unchanged: '沿用原报告引用',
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
export function ValuationTransitionSummary({ row }: { row: IncidentRow }) {
  const e = row.snapshot.valuation_transition;
  if (!e) return null;
  const s = e.source_projection;
  return (
    <div className="incident-transition-summary" aria-label="当时账户估值转换">
      <p>
        <strong>账户估值</strong> {s.before ? statuses[s.before.status] : '首次保留行'} →{' '}
        {statuses[s.after.status]}
        {s.after.reason_code && <span> · {reasonText(s.after.reason_code)}</span>}
      </p>
      {e.assessment === 'waiting' && <p>正常等待估值依据，未记为故障。</p>}
      {e.fault && (
        <p>
          <strong>{e.fault.origin === 'sample' ? '此前采样提醒' : '原故障'}</strong>{' '}
          {reasonText(e.fault.reason_code)} · {stamp(e.fault.occurred_at)}
        </p>
      )}
      {e.legacy_check && <p>保留原检查引用，不据此虚构原故障。</p>}
      {e.result && (
        <p>
          <strong>当时报告依据</strong>{' '}
          {e.result.status === 'verified'
            ? `${changes[e.result.reference_change!]}；已核对本次检查与封存报告`
            : '检查已就绪，报告依据尚未通过核验'}
        </p>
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
        仅为当时已收取记录；引用首次、变化或沿用都不证明报告新增、当前净值正确或资金变化。知悉不是恢复。
      </p>
    </div>
  );
}
const jobFields = [
  'status',
  'reason_code',
  'last_seen_revision',
  'last_input_hash',
  'last_report_id',
  'last_checked_at',
  'next_check_at',
] as const;
const names = {
  status: '当时状态',
  reason_code: '原因代码',
  last_seen_revision: '已检查修订',
  last_input_hash: '原输入引用',
  last_report_id: '原报告引用',
  last_checked_at: '原检查时点',
  next_check_at: '当时后续计划',
};
function PublicJob({ value, label }: { value: ValuationPublicJob | null; label: string }) {
  if (value === null)
    return (
      <div>
        <dt>{label}</dt>
        <dd>INSERT 没有旧行，不证明此前历史完整。</dd>
      </div>
    );
  // Never enumerate private source rows or a financial report payload.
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
export function ValuationTransitionFields({
  evidence: e,
}: {
  evidence: ValuationTransitionEvidence;
}) {
  const s = e.source_projection,
    identity = s.identity,
    result = e.result,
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
          <code>{identity.account_id}</code>
        </dd>
      </div>
      <div>
        <dt>实际账户侧 / 币种</dt>
        <dd>
          {identity.account_role === 'benchmark' ? '独立基准侧（不公开隐藏账户编号）' : '策略侧'} ·{' '}
          {identity.currency}
        </dd>
      </div>
      <div>
        <dt>品种 / 范围</dt>
        <dd>{identity.instrument_id} · TEST 隔离样本，不是真实业绩</dd>
      </div>
      <div>
        <dt>稳定绑定承诺</dt>
        <dd>
          <code>{identity.binding_fingerprint}</code>；不包含每次捕获的头，不从公开字段重算。
        </dd>
      </div>
      <div>
        <dt>本次捕获修订</dt>
        <dd>
          r{s.head_revision}；
          {identity.account_role === 'benchmark'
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
            <dt>原检查修订 / 报告引用</dt>
            <dd>
              {old.checked_revision === null ? '未记录' : `r${old.checked_revision}`} /{' '}
              <code>{old.report_id ?? '未记录'}</code>
            </dd>
          </div>
        </>
      )}
      <PublicJob value={s.before} label="OLD 公开检查" />
      <PublicJob value={s.after} label="NEW 公开检查" />
      {result && (
        <>
          <div>
            <dt>本次结果核验</dt>
            <dd>
              {result.status === 'verified' ? '本次捕获检查与重演报告已核对' : '未通过核验'} ·{' '}
              <code>{result.reason}</code>
            </dd>
          </div>
          <div>
            <dt>结果来源依据</dt>
            <dd>来源事件 #{result.source_event_id ?? '未记录'}；不是平台版本。</dd>
          </div>
          {result.status === 'verified' && result.report && (
            <>
              <div>
                <dt>报告引用变化</dt>
                <dd>
                  {changes[result.reference_change!]}；只比较原 OLD/NEW 引用，不判断报告创建。
                </dd>
              </div>
              <div>
                <dt>本次核验检查</dt>
                <dd>
                  {stamp(result.source_checked_at!)} · r{result.checked_revision}
                </dd>
              </div>
              <div>
                <dt>公开报告引用</dt>
                <dd>
                  <code>{result.report.report_id}</code>
                </dd>
              </div>
              <div>
                <dt>报告水位 / 前缀修订</dt>
                <dd>
                  #{result.report.sequence} / r{result.report.account_revision}
                  ；水位独立分配，报告前缀可以早于检查捕获头。
                </dd>
              </div>
              <div>
                <dt>报告估值参考</dt>
                <dd>{stamp(result.report.as_of)}</dd>
              </div>
              <div>
                <dt>报告原已知 / 封存时点</dt>
                <dd>
                  {stamp(result.report.known_at)} / {stamp(result.report.recorded_at)}；
                  {e.fault ? '报告可早于原故障，未刷新原时点。' : '保留原时点，不因引用变化刷新。'}
                </dd>
              </div>
              {(
                [
                  ['报告状态承诺', result.report.state_hash],
                  ['报告输入承诺', result.report.input_hash],
                  ['报告环境承诺', result.report.manifest_hash],
                  ['报告内容承诺', result.report.payload_hash],
                  ['本次捕获头承诺', result.head_fingerprint],
                  ['重演前缀承诺', result.prefix_fingerprint],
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
        </>
      )}
      <div>
        <dt>核验边界</dt>
        <dd>
          只展示已收取的公开投影与封存引用，不含隐藏账户、配对或原报告内容，不代表当前健康、交易许可或资金已释放。
        </dd>
      </div>
    </>
  );
}
