import type { IncidentRow } from './incident-api';
import type { ComparisonJob, ComparisonTransitionEvidence } from './comparison-transition-api';
const statuses = {
  waiting: '按计划等待',
  blocked: '检查受阻',
  incomplete: '结果仍不完整',
  ready: '检查已就绪',
  unknown: '状态待核对',
};
const changes = {
  first: '首次出现报告引用',
  changed: '报告引用已变化',
  unchanged: '沿用原报告引用',
};
const reasons: Record<string, string> = {
  COMPARISON_EVIDENCE_MISSING: '比较依据待齐',
  COMPARISON_CALENDAR_COVERAGE: '比较日历覆盖不足',
  COMPARISON_CALENDAR_UNAPPROVED: '日历用途待核验',
  COMPARISON_NO_COMPLETED_SESSION: '尚无已结束交易日',
  COMPARISON_INCOMPLETE: '原结果仍有缺项',
  COMPARISON_PROVIDER_UNAVAILABLE: '比较来源暂不可用',
  COMPARISON_CHECK_BLOCKED: '此前采样的比较检查受阻',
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
export function ComparisonTransitionSummary({ row }: { row: IncidentRow }) {
  const e = row.snapshot.comparison_transition;
  if (!e) return null;
  const s = e.source_projection,
    r = e.result;
  return (
    <div className="incident-transition-summary" aria-label="当时双侧比较转换">
      <p>
        <strong>双侧比较</strong> {s.before ? statuses[s.before.status] : '首次保留行'} →{' '}
        {statuses[s.after.status]}
        {s.after.reason_code && <span> · {reasonText(s.after.reason_code)}</span>}
      </p>
      <p>
        <strong>策略侧</strong> H{s.strategy.head_revision} / W{s.strategy.valuation_sequence} ·{' '}
        <strong>独立基准侧</strong> H{s.benchmark.head_revision} / W{s.benchmark.valuation_sequence}
      </p>
      {e.assessment === 'waiting' && <p>正常等待比较依据，未记为故障。</p>}
      {e.fault && (
        <p>
          <strong>{e.fault.origin === 'sample' ? '此前采样提醒' : '原故障'}</strong>{' '}
          {reasonText(e.fault.reason_code)} · {stamp(e.fault.occurred_at)}
        </p>
      )}
      {e.legacy_check && <p>保留原检查引用，不据此虚构原故障。</p>}
      {r && (
        <p>
          <strong>当时比较依据</strong>{' '}
          {r.status !== 'verified' ? (
            '结果依据未通过核验，未展示报告或质量锚点'
          ) : (
            <>
              {changes[r.reference_change!]}；
              {r.report!.status === 'incomplete'
                ? '原不完整结果已复现，缺项仍在；未证明恢复'
                : '原完整结果已复现'}
            </>
          )}
        </p>
      )}
      {r?.status === 'verified' && r.report && r.quality && (
        <>
          <p>
            <strong>原比较区间</strong> {stamp(r.report.start_at)} — {stamp(r.report.end_at)}
          </p>
          <p>
            <strong>原点质量</strong> 可比较 {r.quality.comparable_points} / {r.quality.point_count}
            （含起始点） · 价格不匹配 {r.quality.price_mismatch_points}
          </p>
          <p>
            策略：完整 {r.quality.strategy.complete} · 缺失 {r.quality.strategy.missing} · 不完整{' '}
            {r.quality.strategy.incomplete} · 无效 {r.quality.strategy.invalid}
          </p>
          <p>
            基准：完整 {r.quality.benchmark.complete} · 缺失 {r.quality.benchmark.missing} · 不完整{' '}
            {r.quality.benchmark.incomplete} · 无效 {r.quality.benchmark.invalid}
          </p>
          <p>
            报告原已知 {stamp(r.report.known_at)} · 原封存 {stamp(r.report.recorded_at)}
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
        H 是各侧金融修订，W
        是独立分配的全局估值水位，不是点数或提交前缀。引用变化可回到旧报告，不证明新建、收益或资金变化；知悉不是恢复。
      </p>
    </div>
  );
}
const jobFields = [
  'status',
  'reason_code',
  'last_strategy_revision',
  'last_benchmark_revision',
  'last_strategy_valuation_sequence',
  'last_benchmark_valuation_sequence',
  'last_input_hash',
  'last_report_id',
  'last_checked_at',
  'next_check_at',
] as const;
const names = {
  status: '当时状态',
  reason_code: '原因代码',
  last_strategy_revision: '策略检查修订',
  last_benchmark_revision: '基准检查修订',
  last_strategy_valuation_sequence: '策略检查水位',
  last_benchmark_valuation_sequence: '基准检查水位',
  last_input_hash: '原输入引用',
  last_report_id: '原报告引用',
  last_checked_at: '原检查时点',
  next_check_at: '当时后续计划',
};
function PublicJob({ value, label }: { value: ComparisonJob | null; label: string }) {
  if (value === null)
    return (
      <div>
        <dt>{label}</dt>
        <dd>INSERT 没有旧行，不证明此前历史完整。</dd>
      </div>
    );
  return (
    <>
      {jobFields.map((k) => (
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
export function ComparisonTransitionFields({
  evidence: e,
}: {
  evidence: ComparisonTransitionEvidence;
}) {
  const s = e.source_projection,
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
        <dt>可见策略所有者</dt>
        <dd>
          <code>{s.identity.account_id}</code>
        </dd>
      </div>
      <div>
        <dt>品种 / 币种 / 范围</dt>
        <dd>
          {s.identity.instrument_id} · {s.identity.currency} · TEST 隔离样本，不是真实业绩
        </dd>
      </div>
      <div>
        <dt>原提醒不透明主题</dt>
        <dd>
          <code>{s.subject_reference}</code>；不能由可见所有者反算。
        </dd>
      </div>
      <div>
        <dt>稳定绑定承诺</dt>
        <dd>
          <code>{s.identity.binding_fingerprint}</code>；不包含变化中的头，不从公开字段重算。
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
          #{s.id} · {s.operation}；不是已提交前缀。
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
            <dt>故障时策略 / 基准 H 与 W</dt>
            <dd>
              {e.fault.strategy_revision ?? '未记录'} /{' '}
              {e.fault.strategy_valuation_sequence ?? '未记录'} ·{' '}
              {e.fault.benchmark_revision ?? '未记录'} /{' '}
              {e.fault.benchmark_valuation_sequence ?? '未记录'}
            </dd>
          </div>
        </>
      )}
      {old && (
        <>
          <div>
            <dt>原检查引用（不是原故障）</dt>
            <dd>
              <code>{old.platform_event_id}</code> · {old.verification} ·{' '}
              <code>{old.reason_code}</code>
            </dd>
          </div>
          <div>
            <dt>原检查参考 / 承诺</dt>
            <dd>
              {old.reference_kind} · {stamp(old.reference_at)} ·{' '}
              <code>{old.record_fingerprint}</code>
            </dd>
          </div>
          <div>
            <dt>原检查业务时点 / 计划</dt>
            <dd>
              {old.source_checked_at ? stamp(old.source_checked_at) : '未记录'} /{' '}
              {old.next_check_at ? stamp(old.next_check_at) : '未记录'}；均保留原时点。
            </dd>
          </div>
          <div>
            <dt>原检查报告引用</dt>
            <dd>
              <code>{old.report_id ?? '未记录'}</code>
            </dd>
          </div>
          <div>
            <dt>原检查策略 / 基准 H 与 W</dt>
            <dd>
              {old.checked_strategy_revision ?? '未记录'} /{' '}
              {old.checked_strategy_valuation_sequence ?? '未记录'} ·{' '}
              {old.checked_benchmark_revision ?? '未记录'} /{' '}
              {old.checked_benchmark_valuation_sequence ?? '未记录'}
            </dd>
          </div>
        </>
      )}
      <PublicJob value={s.before} label="OLD 公开检查" />
      <PublicJob value={s.after} label="NEW 公开检查" />
      {r && (
        <div>
          <dt>本次结果核验</dt>
          <dd>
            {r.status === 'verified' ? '原比较与所据估值已复现' : '未通过核验'} ·{' '}
            <code>{r.reason}</code>
          </dd>
        </div>
      )}
      {r?.status === 'verified' && r.report && (
        <>
          <div>
            <dt>原报告引用 / 分配水位</dt>
            <dd>
              <code>{r.report.report_id}</code> · #{r.report.sequence}；不是报告新建或提交前缀。
            </dd>
          </div>
          <div>
            <dt>报告引用行为</dt>
            <dd>{changes[r.reference_change!]}；可回到旧报告，不表示新增报告。</dd>
          </div>
          <div>
            <dt>已核验原检查</dt>
            <dd>
              {stamp(r.source_checked_at!)} · 来源事件 #{r.source_event_id}
            </dd>
          </div>
          {(
            [
              ['原比较输入承诺', r.report.input_hash],
              ['原比较环境承诺', r.report.manifest_hash],
              ['原比较内容承诺', r.report.payload_hash],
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
      {(['strategy', 'benchmark'] as const).map((role) => (
        <div key={role}>
          <dt>{role === 'strategy' ? '策略侧' : '独立基准侧'}捕获头 / 水位承诺</dt>
          <dd>
            H{s[role].head_revision} · <code>{s[role].head_fingerprint}</code> / W
            {s[role].valuation_sequence} ·{' '}
            <code>{s[role].valuation_fingerprint ?? '零水位，无估值引用'}</code>
            {r?.status === 'verified' && (
              <>
                <br />
                完整前缀 <code>{r[role]!.prefix_fingerprint}</code>
              </>
            )}
          </dd>
        </div>
      ))}
      <div>
        <dt>核验边界</dt>
        <dd>
          只展示原公开投影、区间与质量摘要，不公开隐藏基准账户、配对编号、原报告点或金额；缺点没有补齐，不表示当前健康、收益正确、交易许可或真实资金变化。
        </dd>
      </div>
    </>
  );
}
