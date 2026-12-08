import { useEffect, useRef, useState } from 'react';
import { Check, ChevronDown, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import type { AlertScope } from './alerts-api';
import {
  acknowledgeIncident,
  incidentError,
  IncidentApiError,
  incidentWithdrawn,
  type IncidentFilter,
  type IncidentRow,
} from './incident-api';
import { useIncidents } from './use-incidents';
import { IncidentTimeline } from './IncidentTimeline';
import { TaskTransitionFields, TaskTransitionSummary } from './TaskTransitionSnapshot';
import { transitionAssessmentText } from './task-transition-api';
import {
  ConfirmationTransitionFields,
  ConfirmationTransitionSummary,
} from './ConfirmationTransitionSnapshot';
import { confirmationAssessmentText } from './confirmation-transition-api';
import {
  ValuationTransitionFields,
  ValuationTransitionSummary,
} from './ValuationTransitionSnapshot';
import { valuationAssessmentText } from './valuation-transition-api';
import {
  CorporateTransitionFields,
  CorporateTransitionSummary,
} from './CorporateTransitionSnapshot';
import { corporateAssessmentText } from './corporate-transition-api';
import {
  ComparisonTransitionSummary,
  ComparisonTransitionFields,
} from './ComparisonTransitionSnapshot';
import { comparisonAssessmentText } from './comparison-transition-api';
import { DecisionTransitionSummary, DecisionTransitionFields } from './DecisionTransitionSnapshot';
import { decisionAssessmentText } from './decision-transition-api';

const states = {
  open: '当时需处理',
  waiting: '当时待依据',
  recovered: '已有恢复依据',
  closed: '已有关闭记录',
  unverified: '本次未再报告，未证明恢复',
};
const sources: Record<string, string> = {
  market_collection: '行情采集',
  registered_observation: '注册策略观察',
  market_research: '行情研究',
  fund_distributions: '基金分配采集',
  fund_profiles: '基金资料核查',
  fund_cash_sources: '基金现金资料核查',
  stock_profiles: '股票资料核查',
  stock_daily: '股票日线核查',
  backtest: '历史回测',
  prediction: '预测评价',
  corporate_action: '公司行动',
  account_valuation: '账户估值',
  account_comparison: '双侧比较',
  decision_window: '决策窗口',
  order_confirmation: '订单确认',
  prediction_maturity: '预测到期评估',
  source_snapshot: '异常来源读取',
};
const scopeNames = { real: '真实范围', fixture: 'TEST 隔离范围', shared: '同库共享扫描' };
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
const short = (value: string) => value.slice(0, 8);
const fieldNames: Record<string, string> = {
  object_id: '原始对象',
  account_id: '可见策略账户',
  account_role: '实际账户侧',
  order_id: '订单',
  due_at: '原确认计划',
  next_attempt_at: '后续确认计划',
  currency: '币种',
  current_revision: '当前版本',
  last_seen_revision: '已检查版本',
  next_check_at: '后续检查计划',
  strategy: '策略侧',
  benchmark: '基准侧',
  current_valuation_sequence: '当前估值水位',
  last_seen_valuation_sequence: '已检查估值水位',
  valuation_checked_at: '估值检查',
  prediction_id: '预测',
  release_id: '发布版本',
  prediction_kind: '预测类型',
  matures_at: '预测到期',
  evaluation: '当时评估',
  issue: '原问题依据',
  revision_recovery: '后续修订',
  evaluation_id: '评估记录',
  version: '记录版本',
  status: '原状态',
  evaluated_at: '评估时点',
  recorded_at: '记录时点',
  window_id: '决策窗口',
  resume_fact_id: '恢复运行时期依据',
  decision_close: '决策收盘',
  window_start: '原窗口开始',
  window_end: '原窗口截止',
  opens_at: '执行开始',
  execution_closes_at: '执行截止',
  last_checked_at: '最近检查',
  successor_missing: '该次后续覆盖缺口',
};
function fields(value: Record<string, unknown>, prefix = ''): [string, string][] {
  return Object.entries(value).flatMap(([key, item]) => {
    const label = `${prefix}${fieldNames[key] ?? key}`;
    if (typeof item === 'object' && item !== null && !Array.isArray(item))
      return fields(item as Record<string, unknown>, `${label} · `);
    return [
      [
        label,
        item === null ? '未记录' : typeof item === 'boolean' ? (item ? '是' : '否') : String(item),
      ],
    ];
  });
}
function FinancialCheckSnapshot({ row }: { row: IncidentRow }) {
  const corporate = row.snapshot.corporate,
    comparison = row.snapshot.comparison;
  const check = corporate ?? comparison;
  if (!check) return null;
  return (
    <>
      <div>
        <dt>{corporate ? '后续公司行动检查' : '后续比较检查'}</dt>
        <dd>
          {check.verification === 'unverified'
            ? '后续候选未通过核验，未证明恢复；未公开不可信来源时点、版本、行动证据或报告。'
            : corporate
              ? '后续检查已就绪，行动证据封存引用已核对。'
              : '该次比较检查已就绪，封存哈希与当时双方头已核对。'}
        </dd>
      </div>
      <div>
        <dt>核验边界</dt>
        <dd>
          {corporate
            ? '仅核对行动证据哈希与元数据，不表示阶段全完成、分红到账或现金已核验。'
            : '未核对每点最新选择、行情原引用、行动连续性或收益数学；不表示当前数据仍有效。'}
          这是当时检查依据，不代表当前状态或交易许可。
        </dd>
      </div>
      <div>
        <dt>可见策略账户</dt>
        <dd>
          <code>{check.object_id}</code>
        </dd>
      </div>
      <div>
        <dt>{corporate ? '实际账户侧 / 币种' : '比较币种'}</dt>
        <dd>
          {corporate && <>{corporate.account_role === 'benchmark' ? '独立基准侧' : '策略侧'} · </>}
          {check.currency}
          {corporate?.account_role === 'benchmark' &&
            '；版本属于独立基准侧，不是可见策略账户版本。'}
        </dd>
      </div>
      <div>
        <dt>核验所据前序事件</dt>
        <dd>
          <code>{check.basis_event_id}</code>
        </dd>
      </div>
      <div>
        <dt>前序参考</dt>
        <dd>
          {check.reference_kind === 'source_check' ? '来源检查时点' : '平台观测时点'} ·{' '}
          {stamp(check.reference_at)} · 北京时间
        </dd>
      </div>
      <div>
        <dt>候选不透明指纹</dt>
        <dd>
          <code>{check.record_fingerprint}</code>
        </dd>
      </div>
      {check.verification === 'verified' && (
        <>
          <div>
            <dt>后续来源检查</dt>
            <dd>{stamp(check.source_checked_at!)} · 北京时间</dd>
          </div>
          <div>
            <dt>下次检查计划</dt>
            <dd>{stamp(check.next_check_at!)} · 北京时间；仅是计划。</dd>
          </div>
        </>
      )}
      {corporate?.verification === 'verified' && corporate.receipt && (
        <>
          <div>
            <dt>实际侧已检查版本</dt>
            <dd>r{corporate.checked_revision}</dd>
          </div>
          <div>
            <dt>行动证据封存引用</dt>
            <dd>
              <code>{corporate.receipt.receipt_id}</code>
            </dd>
          </div>
          <div>
            <dt>行动证据输入哈希</dt>
            <dd>
              <code>{corporate.receipt.input_hash}</code>
            </dd>
          </div>
          <div>
            <dt>原证据覆盖区间</dt>
            <dd>
              {stamp(corporate.receipt.covered_from)} — {stamp(corporate.receipt.covered_through)} ·
              北京时间
            </dd>
          </div>
          <div>
            <dt>来源可用时点</dt>
            <dd>{stamp(corporate.receipt.available_at)} · 北京时间</dd>
          </div>
          <div>
            <dt>来源记录时点</dt>
            <dd>{stamp(corporate.receipt.recorded_at)} · 北京时间；不是平台入库或封存时刻。</dd>
          </div>
          <div>
            <dt>来源有效截止</dt>
            <dd>{stamp(corporate.receipt.valid_until)} · 北京时间；只描述原检查时的证据有效期。</dd>
          </div>
        </>
      )}
      {comparison?.verification === 'verified' && comparison.report && (
        <>
          <div>
            <dt>策略侧检查头</dt>
            <dd>
              r{comparison.checked_strategy_revision} · 全局估值水位{' '}
              {comparison.checked_strategy_valuation_sequence}
            </dd>
          </div>
          <div>
            <dt>基准侧检查头</dt>
            <dd>
              r{comparison.checked_benchmark_revision} · 全局估值水位{' '}
              {comparison.checked_benchmark_valuation_sequence}
            </dd>
          </div>
          {(
            [
              ['封存比较报告', comparison.report.report_id],
              ['策略侧状态哈希', comparison.report.strategy_state_hash],
              ['基准侧状态哈希', comparison.report.benchmark_state_hash],
              ['比较输入哈希', comparison.report.input_hash],
              ['比较环境清单哈希', comparison.report.manifest_hash],
              ['比较内容哈希', comparison.report.payload_hash],
            ] as const
          ).map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>
                <code>{value}</code>
              </dd>
            </div>
          ))}
          <div>
            <dt>原比较区间</dt>
            <dd>
              {stamp(comparison.report.start_at)} — {stamp(comparison.report.end_at)} · 北京时间
            </dd>
          </div>
          <div>
            <dt>报告已知时点</dt>
            <dd>{stamp(comparison.report.known_at)} · 北京时间</dd>
          </div>
          <div>
            <dt>报告封存时点</dt>
            <dd>{stamp(comparison.report.recorded_at)} · 北京时间</dd>
          </div>
        </>
      )}
    </>
  );
}
function snapshotState(row: IncidentRow) {
  if (row.snapshot.decision_transition)
    return decisionAssessmentText(row.snapshot.decision_transition);
  if (row.snapshot.comparison_transition)
    return comparisonAssessmentText(row.snapshot.comparison_transition);
  if (row.snapshot.corporate_transition)
    return corporateAssessmentText(row.snapshot.corporate_transition);
  if (row.snapshot.valuation_transition)
    return valuationAssessmentText(row.snapshot.valuation_transition);
  if (row.snapshot.confirmation_transition)
    return confirmationAssessmentText(row.snapshot.confirmation_transition);
  if (row.snapshot.task_transition) return transitionAssessmentText(row.snapshot.task_transition);
  const check = row.snapshot.valuation ?? row.snapshot.corporate ?? row.snapshot.comparison;
  if (check?.verification === 'unverified') return '后续候选未通过核验，未证明恢复';
  if (row.state !== 'recovered') return states[row.state];
  if (row.snapshot.corporate) return '后续检查已就绪，行动证据封存引用已核对';
  if (row.snapshot.comparison) return '该次比较检查已就绪，封存哈希与当时双方头已核对';
  if (row.snapshot.valuation) return '后续检查已就绪，已核对完整报告封存依据';
  return states[row.state];
}
function Snapshot({ row }: { row: IncidentRow }) {
  const task = row.snapshot.task,
    scan = row.snapshot.scan,
    valuation = row.snapshot.valuation;
  const subject =
    task?.confirmation ??
    task?.account_job ??
    task?.comparison_job ??
    task?.prediction ??
    task?.decision_window;
  return (
    <>
      <FinancialCheckSnapshot row={row} />
      {row.snapshot.decision_transition && (
        <DecisionTransitionFields evidence={row.snapshot.decision_transition} />
      )}
      {row.snapshot.comparison_transition && (
        <ComparisonTransitionFields evidence={row.snapshot.comparison_transition} />
      )}
      {row.snapshot.corporate_transition && (
        <CorporateTransitionFields evidence={row.snapshot.corporate_transition} />
      )}
      {row.snapshot.valuation_transition && (
        <ValuationTransitionFields evidence={row.snapshot.valuation_transition} />
      )}
      {row.snapshot.confirmation_transition && (
        <ConfirmationTransitionFields evidence={row.snapshot.confirmation_transition} />
      )}
      {row.snapshot.task_transition && (
        <TaskTransitionFields evidence={row.snapshot.task_transition} />
      )}
      {valuation && (
        <>
          <div>
            <dt>后续估值检查</dt>
            <dd>
              {valuation.verification === 'verified'
                ? '后续检查已就绪，已核对完整报告封存依据。'
                : '后续候选未通过核验，未证明恢复；未公开不可信来源时点、版本或报告。'}
            </dd>
          </div>
          <div>
            <dt>核验边界</dt>
            <dd>
              仅核对报告哈希与前缀锚点，不表示数值已重演、当前净值正确、具备交易许可或现金已核验；这仍是当时观测，不代表当前状态。
            </dd>
          </div>
          <div>
            <dt>可见策略账户</dt>
            <dd>
              <code>{valuation.object_id}</code>
            </dd>
          </div>
          <div>
            <dt>实际账户侧 / 币种</dt>
            <dd>
              {valuation.account_role === 'benchmark' ? '独立基准侧' : '策略侧'} ·{' '}
              {valuation.currency}
              {valuation.account_role === 'benchmark' &&
                '；版本属于独立基准侧，不是可见策略账户版本。'}
            </dd>
          </div>
          <div>
            <dt>核验所据前序事件</dt>
            <dd>
              <code>{valuation.basis_event_id}</code>
            </dd>
          </div>
          <div>
            <dt>前序参考</dt>
            <dd>
              {valuation.reference_kind === 'source_check' ? '来源检查时点' : '平台观测时点'} ·{' '}
              {stamp(valuation.reference_at)} · 北京时间
            </dd>
          </div>
          <div>
            <dt>候选不透明指纹</dt>
            <dd>
              <code>{valuation.record_fingerprint}</code>
            </dd>
          </div>
          {valuation.verification === 'verified' && valuation.report && (
            <>
              <div>
                <dt>后续来源检查</dt>
                <dd>{stamp(valuation.source_checked_at!)} · 北京时间</dd>
              </div>
              <div>
                <dt>下次检查计划</dt>
                <dd>{stamp(valuation.next_check_at!)} · 北京时间；仅是计划。</dd>
              </div>
              <div>
                <dt>检查版本 / 报告前缀</dt>
                <dd>
                  r{valuation.checked_revision} / r{valuation.report.account_revision}
                  ；报告前缀不一定是检查时的最新版本。
                </dd>
              </div>
              {(
                [
                  ['封存报告', valuation.report.report_id],
                  ['报告末尾事实', valuation.report.last_fact_id ?? '零版本报告，没有前缀事实'],
                  ['报告状态哈希', valuation.report.state_hash],
                  ['冻结绑定哈希', valuation.report.binding_hash],
                  ['输入哈希', valuation.report.input_hash],
                  ['环境清单哈希', valuation.report.manifest_hash],
                  ['报告内容哈希', valuation.report.payload_hash],
                ] as const
              ).map(([label, value]) => (
                <div key={label}>
                  <dt>{label}</dt>
                  <dd>
                    <code>{value}</code>
                  </dd>
                </div>
              ))}
              <div>
                <dt>报告估值参考</dt>
                <dd>{stamp(valuation.report.as_of)} · 北京时间</dd>
              </div>
              <div>
                <dt>报告已知时点</dt>
                <dd>{stamp(valuation.report.known_at)} · 北京时间</dd>
              </div>
              <div>
                <dt>报告封存时点</dt>
                <dd>{stamp(valuation.report.recorded_at)} · 北京时间</dd>
              </div>
            </>
          )}
        </>
      )}
      {task && (
        <>
          <div>
            <dt>当时任务依据</dt>
            <dd>{task.message}</dd>
          </div>
          <div>
            <dt>当时建议</dt>
            <dd>{task.suggested_action}</dd>
          </div>
          <div>
            <dt>原始对象</dt>
            <dd>
              <code>{task.object_id}</code>
            </dd>
          </div>
          <div>
            <dt>原状态 / 原因</dt>
            <dd>
              {task.source_status} · <code>{task.reason_code}</code>
            </dd>
          </div>
          {task.attempt !== null && (
            <div>
              <dt>当时尝试编号</dt>
              <dd>{task.attempt}</dd>
            </div>
          )}
          {subject &&
            fields(subject).map(([key, value]) => (
              <div key={key}>
                <dt>{key}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          {task.recovery && (
            <div>
              <dt>当时恢复依据</dt>
              <dd>
                {stamp(task.recovery.occurred_at)} · 第 {task.recovery.attempt}{' '}
                次尝试；仅表示任务尝试完成，不证明成交或资金释放。
              </dd>
            </div>
          )}
        </>
      )}
      {scan && (
        <>
          <div>
            <dt>当时扫描状态</dt>
            <dd>
              {scan.item.state} · <code>{scan.item.reason_code}</code>
            </dd>
          </div>
          <div>
            <dt>周期 / 模式</dt>
            <dd>
              {scan.cycle_started_at ? stamp(scan.cycle_started_at) : '未记录'} ·{' '}
              {scan.worker_mode ?? '未记录'} · {scan.configuration_match}
            </dd>
          </div>
          <div>
            <dt>实际开始</dt>
            <dd>{scan.item.started_at ? stamp(scan.item.started_at) : '未记录'}</dd>
          </div>
          <div>
            <dt>实际返回</dt>
            <dd>
              {scan.item.last_scan ? stamp(scan.item.last_scan) : '未记录'} ·{' '}
              {scan.item.outcome ?? '尚无返回依据'}
            </dd>
          </div>
          <div>
            <dt>扫描边界</dt>
            <dd>仅保留当时调用依据，不代表当前在线或业务任务成功。</dd>
          </div>
        </>
      )}
      {row.snapshot.monitor && (
        <div>
          <dt>来源读取依据</dt>
          <dd>
            当时异常来源不可读取，不能据此认定原问题消失。<code>INCIDENT_SOURCE_UNAVAILABLE</code>
          </dd>
        </div>
      )}
    </>
  );
}
function IncidentRecord({
  row,
  scope,
  refresh,
  withdraw,
  requestIds,
  watermark,
}: {
  row: IncidentRow;
  scope: AlertScope;
  refresh: () => Promise<void>;
  withdraw: (error: unknown) => void;
  requestIds: Map<string, string>;
  watermark: number;
}) {
  const [command, setCommand] = useState<{
    requestId: string;
    state: 'pending' | 'unknown' | 'conflict' | 'failed' | 'submitted';
    error?: unknown;
  } | null>(null);
  const mounted = useRef(false),
    inFlight = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  async function acknowledge() {
    if (
      row.acknowledgement ||
      inFlight.current ||
      command?.state === 'conflict' ||
      command?.state === 'submitted'
    )
      return;
    const key = `${row.incident_id}:${row.event_id}`;
    const requestId = command?.requestId ?? requestIds.get(key) ?? crypto.randomUUID();
    requestIds.set(key, requestId);
    inFlight.current = true;
    setCommand({ requestId, state: 'pending' });
    try {
      await acknowledgeIncident(scope, row, requestId);
      if (!mounted.current) return;
      setCommand({ requestId, state: 'submitted' });
      await refresh();
    } catch (error) {
      if (!mounted.current) return;
      if (incidentWithdrawn(error)) withdraw(error);
      const state =
        error instanceof IncidentApiError && error.status === 409
          ? 'conflict'
          : error instanceof IncidentApiError && [403, 404, 422].includes(error.status)
            ? 'failed'
            : 'unknown';
      setCommand({ requestId, state, error });
    } finally {
      inFlight.current = false;
    }
  }
  const pending = command?.state === 'pending';
  return (
    <li className="incident-record" data-state={row.state}>
      <div className="incident-record-heading">
        <div>
          <h4>
            {sources[row.binding.source_key]}
            {row.binding.instrument_id ? ` · ${row.binding.instrument_id}` : ''}
          </h4>
          <p>
            {snapshotState(row)}
            {row.history_terminal ? ' · 历史终态，不可补做' : ''}
          </p>
        </div>
        <span className="incident-review-state">
          {row.acknowledgement ? '已知悉此版本' : '此版本未知悉'}
        </span>
      </div>
      <p className="incident-record-meta">
        首次观测 {stamp(row.first_detected_at)} · 最近观测 {stamp(row.detected_at)} · 北京时间
        <br />
        {scopeNames[row.binding.source_scope]} · 记录 {short(row.incident_id)} · v{row.version}
        （含知悉事件）
      </p>
      <TaskTransitionSummary row={row} />
      <ConfirmationTransitionSummary row={row} />
      <ValuationTransitionSummary row={row} />
      <CorporateTransitionSummary row={row} />
      <ComparisonTransitionSummary row={row} />
      <DecisionTransitionSummary row={row} />
      <details className="incident-evidence">
        <summary>
          查看当时快照与知悉依据 <ChevronDown size={13} />
        </summary>
        <dl>
          <div>
            <dt>异常记录</dt>
            <dd>
              <code>{row.incident_id}</code>
            </dd>
          </div>
          <div>
            <dt>当前事件</dt>
            <dd>
              <code>{row.event_id}</code>
            </dd>
          </div>
          <div>
            <dt>原来源记录</dt>
            <dd>
              <code>{row.binding.source_id}</code>
            </dd>
          </div>
          <div>
            <dt>来源发生时点</dt>
            <dd>
              {row.source_occurred_at
                ? stamp(row.source_occurred_at)
                : '未记录；不编造首次故障时间'}
            </dd>
          </div>
          <div>
            <dt>平台记录时点</dt>
            <dd>{stamp(row.recorded_at)}</dd>
          </div>
          <Snapshot row={row} />
          {row.acknowledgement && (
            <>
              <div>
                <dt>知悉的原事件</dt>
                <dd>
                  <code>{row.acknowledgement.acknowledged_event_id}</code>
                </dd>
              </div>
              <div>
                <dt>知悉时点</dt>
                <dd>{stamp(row.acknowledgement.acknowledged_at)} · 北京时间</dd>
              </div>
            </>
          )}
        </dl>
      </details>
      <IncidentTimeline
        key={`${row.event_id}:${watermark}`}
        scope={scope}
        outer={row}
        watermark={watermark}
        withdraw={withdraw}
        renderSnapshot={(record) => <Snapshot row={record} />}
      />
      <div className="incident-acknowledgement">
        {row.acknowledgement ? (
          <span>
            <Check size={13} />
            已知悉；不表示问题恢复。
          </span>
        ) : (
          <Button
            size="small"
            variant="outline"
            disabled={pending || command?.state === 'conflict' || command?.state === 'submitted'}
            onClick={() => void acknowledge()}
          >
            {pending
              ? '正在确认知悉'
              : command?.state === 'unknown'
                ? '重试同一次知悉'
                : command?.state === 'submitted'
                  ? '已提交知悉，等待读取'
                  : '确认已知悉'}
          </Button>
        )}
        {command && !!command.error && (
          <p role="alert">
            {incidentError(command.error)}
            {command.state === 'unknown' &&
              '提交结果尚未确认；重试将沿用同一请求编号，不会自动知悉新版本。'}
          </p>
        )}
        {command?.state === 'submitted' && (
          <p role="status">知悉已提交，正在通过历史读取核对；未在本地减少数量。</p>
        )}
      </div>
    </li>
  );
}
function HistoryList({
  scope,
  status,
  requestIds,
}: {
  scope: AlertScope;
  status: IncidentFilter;
  requestIds: Map<string, string>;
}) {
  const history = useIncidents(scope, status);
  const { snapshot, items, error, refreshing } = history;
  return (
    <>
      <div className="incident-toolbar">
        <p>
          {snapshot ? (
            <>
              固定读取截至 {stamp(snapshot.checked_at)} · 北京时间 · 水位 {snapshot.watermark}
            </>
          ) : (
            '仅查询平台已保留的异常观测'
          )}
        </p>
        <Button
          size="small"
          variant="outline"
          disabled={refreshing}
          onClick={() => void history.refresh()}
        >
          <RefreshCw size={13} className={refreshing ? 'spin' : undefined} />
          {refreshing ? '正在刷新异常记录' : '刷新异常记录'}
        </Button>
      </div>
      {!!error && (
        <p role="alert" className="incident-notice incident-error">
          {incidentError(error)}
          {snapshot && '保留的是上述固定时点的旧记录，不代表当前状态。'}
        </p>
      )}
      {!snapshot && history.pending && (
        <p role="status" className="incident-notice">
          正在读取异常记录，其他页面功能仍可使用。
        </p>
      )}
      {snapshot && (
        <>
          <dl className="incident-counts" aria-label="异常记录知悉数量">
            <div>
              <dt>保留记录</dt>
              <dd>{snapshot.counts.total}</dd>
            </div>
            <div>
              <dt>当前版本未知悉</dt>
              <dd>{snapshot.counts.unacknowledged}</dd>
            </div>
            <div>
              <dt>当前版本已知悉</dt>
              <dd>{snapshot.counts.acknowledged}</dd>
            </div>
          </dl>
          <p className="incident-lifecycle">
            当时需处理 {snapshot.counts.open} · 待依据 {snapshot.counts.waiting} · 有恢复依据{' '}
            {snapshot.counts.recovered} · 已关闭 {snapshot.counts.closed} · 未证明恢复{' '}
            {snapshot.counts.unverified}；其中历史终态 {snapshot.counts.historical}
            。知悉与来源状态分别统计，不相加。
          </p>
          {items.length ? (
            <ul className="incident-records">
              {items.map((row) => (
                <IncidentRecord
                  key={`${row.incident_id}:${row.event_id}`}
                  row={row}
                  scope={scope}
                  refresh={history.refresh}
                  withdraw={history.withdraw}
                  requestIds={requestIds}
                  watermark={snapshot.watermark}
                />
              ))}
            </ul>
          ) : (
            <p className="incident-notice">
              {status === 'unacknowledged'
                ? '本次固定读取没有未知悉记录。'
                : '本次固定读取没有已保留记录。'}
              这不证明异常观测已开启、当前没有故障或整个系统健康，也不代表历史完整。
            </p>
          )}
          <div className="incident-pagination">
            <p>
              已显示 {items.length} / {snapshot.filtered_count} 条 · 后续变化请刷新
            </p>
            {history.next && (
              <Button
                size="small"
                variant="outline"
                disabled={history.loadingMore || refreshing || history.changed}
                onClick={() => void history.append()}
              >
                {history.loadingMore ? '正在读取历史' : '再加载 20 条异常记录'}
              </Button>
            )}
          </div>
        </>
      )}
    </>
  );
}
export interface IncidentHistoryContentProps {
  scope: AlertScope;
  status: IncidentFilter;
  onStatusChange: (status: IncidentFilter) => void;
  requestIds: Map<string, string>;
}

export function IncidentHistoryContent({
  scope,
  status,
  onStatusChange,
  requestIds,
}: IncidentHistoryContentProps) {
  return (
    <div className="incident-content">
      <p className="incident-boundary">
        仅从平台首次观测后保留，不是完整历史；空记录不证明异常观测已开启或整体健康。这里是当时快照，不代表当前健康；“确认已知悉”只确认所见事件版本，不隐藏当前故障、不减少上方提醒数量。来源变化后需要重新知悉。
      </p>
      <div className="incident-filters" role="group" aria-label="异常历史筛选">
        {(['unacknowledged', 'all'] as const).map((filter) => (
          <Button
            key={filter}
            size="small"
            variant={status === filter ? 'default' : 'outline'}
            aria-pressed={status === filter}
            onClick={() => onStatusChange(filter)}
          >
            {filter === 'unacknowledged' ? '未知悉记录' : '全部异常记录'}
          </Button>
        ))}
      </div>
      <HistoryList key={status} scope={scope} status={status} requestIds={requestIds} />
    </div>
  );
}
