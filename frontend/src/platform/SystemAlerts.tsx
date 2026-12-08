import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useQuery, useQueryClient, type QueryClient, type QueryKey } from '@tanstack/react-query';
import { Bell, ChevronDown, RefreshCw, X } from 'lucide-react';
import { Button } from '../components/ui/button';
import { ScanStatus } from './ScanStatus';
import { IncidentHistory } from './IncidentHistory';
import { useScanStatus } from './use-scan-status';
import { useIncidentMonitor } from './use-incident-monitor';
import { IncidentMonitorStatus } from './IncidentMonitorStatus';
import { monitorTopLabel } from './incident-monitor-labels';
import {
  ALERT_COVERAGE,
  alertsError,
  AlertsApiError,
  getAlerts,
  type AlertFilter,
  type AlertScope,
  type AlertsPage,
  type SystemAlert,
  type ComparisonHead,
  type AlertAttentionItem,
} from './alerts-api';
import './system-alerts.css';

const kinds = {
  market_research: '行情研究',
  registered_observation: '注册策略观察',
  backtest: '历史回测',
  order_confirmation: '订单确认',
  corporate_action: '公司行动诊断',
  account_valuation: '账户估值诊断',
  account_comparison: '策略与基准比较诊断',
  prediction_maturity: '预测到期评估',
  decision_window: '决策窗口登记',
};
const states = { active: '待处理', recovered: '已恢复', closed: '已关闭', waiting: '待证据' };
const sourceStatuses: Record<string, string> = {
  queued: '排队中',
  running: '执行中',
  retry_wait: '等待重试',
  succeeded: '任务已完成',
  failed: '任务失败',
  missed: '已错过窗口',
  blocked: '核验阻断',
  cancelled: '已取消',
  unknown: '待核实',
  waiting: '等待计划检查',
  waiting_evidence: '等待确认依据',
  incomplete: '估值输入不完整',
  awaiting_evaluation: '到期待评估',
  missing: '评估依据缺失',
  anomalous: '评估数据异常',
  evaluated: '评估已修订',
};
const evaluationStatuses = {
  pending: '尚未成熟时的评估',
  missing: '依据缺失',
  anomalous: '数据异常',
  evaluated: '已评估',
};
const decisionStatuses: Record<string, string> = {
  waiting: '登记待检查',
  waiting_input: '等待正式输入',
  blocked: '检查阻断',
  missed: '已登记错过窗口',
  submitted: '原窗口登记：已提交订单',
  no_trade: '原窗口登记：无需下单',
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
function micros(value: string) {
  return (
    BigInt(Date.parse(value)) * 1000n +
    BigInt((value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3))
  );
}
function withdrawn(error: unknown): error is AlertsApiError {
  return (
    error instanceof AlertsApiError &&
    (error.status === 403 || error.status === 404 || error.code === 'INVALID_RESPONSE')
  );
}
function withdrawScope(client: QueryClient, scope: AlertScope, error: unknown, current?: QueryKey) {
  if (!withdrawn(error)) return;
  for (const query of client.getQueryCache().findAll({
    predicate: ({ queryKey }) =>
      queryKey[0] === 'service' &&
      queryKey[1] === 'system-alerts' &&
      ['summary', 'list'].includes(String(queryKey[2])) &&
      queryKey[3] === scope,
  })) {
    // Revoke active observers and inactive filters, not just this render. A late
    // pre-refusal GET must not put back the private data it was cancelled with.
    if (query.queryKey !== current) void query.cancel({ silent: true, revert: false });
    query.setState({
      data: undefined,
      dataUpdatedAt: 0,
      status: 'error',
      error,
      fetchStatus: 'idle',
    });
  }
}
function revealHeading(heading: HTMLHeadingElement | null) {
  heading?.scrollIntoView?.({
    block: 'start',
    behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth',
  });
  heading?.focus({ preventScroll: true });
}
function AccountLink({ account, scope }: { account: string; scope: AlertScope }) {
  return (
    <Button asChild variant="outline" size="small">
      <a
        href={`/?${new URLSearchParams({ page: 'simulation', simulation_scope: scope, account })}`}
      >
        查看账户
      </a>
    </Button>
  );
}
function ComparisonSubject({ item, scope }: { item: SystemAlert; scope: AlertScope }) {
  const job = item.comparison_job!;
  const heads: ComparisonHead[] = [job.strategy, job.benchmark];
  const changed = heads.some(
    (head) =>
      head.current_revision !== head.last_seen_revision ||
      head.current_valuation_sequence !== head.last_seen_valuation_sequence,
  );
  const newer = heads.some(
    (head) =>
      head.valuation_checked_at && micros(head.valuation_checked_at) > micros(item.occurred_at),
  );
  return (
    <div className="sys-alert-comparison" data-revision-stale={changed}>
      <p>
        <strong>策略与独立基准</strong> · {job.currency} · 可见账户 {job.account_id.slice(0, 8)}
      </p>
      <table className="sys-alert-heads">
        <caption>比较检查双侧水位 · 已检查 / 当前</caption>
        <thead>
          <tr>
            <th scope="col">检查依据</th>
            <th scope="col">策略账户</th>
            <th scope="col">独立基准</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <th scope="row">账户版本</th>
            {heads.map((head, index) => (
              <td key={index}>
                r{head.last_seen_revision} / r{head.current_revision}
              </td>
            ))}
          </tr>
          <tr>
            <th scope="row">估值水位</th>
            {heads.map((head, index) => (
              <td key={index}>
                {head.last_seen_valuation_sequence} / {head.current_valuation_sequence}
              </td>
            ))}
          </tr>
          <tr>
            <th scope="row">最近估值检查</th>
            {heads.map((head, index) => (
              <td key={index}>
                {head.valuation_checked_at ? (
                  <>{stamp(head.valuation_checked_at)} · 北京时间</>
                ) : (
                  '未记录'
                )}
              </td>
            ))}
          </tr>
        </tbody>
      </table>
      {changed && (
        <p className="sys-alert-revision-warning">
          至少一侧账户或估值已变化，最近比较检查未覆盖当前双侧水位。
        </p>
      )}
      {newer && (
        <p className="sys-alert-revision-warning">
          存在晚于本次比较检查的估值检查，未纳入本次诊断。
        </p>
      )}
      <p>水位一致也不证明比较报告有效；这是最近检查的当前诊断，不是恢复历史。</p>
      <p>下次计划 {stamp(job.next_check_at)} · 北京时间（计划不等于已经执行）</p>
      <AccountLink account={job.account_id} scope={scope} />
    </div>
  );
}
function PredictionSubject({ item, scope }: { item: SystemAlert; scope: AlertScope }) {
  const p = item.prediction!;
  return (
    <div className="sys-alert-prediction">
      <p>
        <strong>{p.prediction_kind === 'formal' ? '正式预测' : '回补预测'}</strong> · 预测{' '}
        {p.prediction_id.slice(0, 12)} · 版本 {p.release_id.slice(0, 8)}
      </p>
      <p>原到期时点 {stamp(p.matures_at)} · 北京时间</p>
      <p>
        当前评估{' '}
        {p.evaluation ? (
          <>
            v{p.evaluation.version} · {evaluationStatuses[p.evaluation.status]}
          </>
        ) : (
          '尚无评估记录'
        )}
      </p>
      {item.source_status === 'awaiting_evaluation' && (
        <p>预测已到期，等待成熟后的评估依据；这不是预测失败，也不是零命中率。</p>
      )}
      {item.state === 'recovered' && (
        <p>后续修订已补齐评估依据，不代表预测命中、盈利或任何订单成交。</p>
      )}
      <p>到期与评估状态不代表发行资格、执行成功或账户资金已释放。</p>
      <Button asChild variant="outline" size="small">
        <a
          href={`/?${new URLSearchParams({ page: 'strategies', prediction_release: p.release_id, prediction_scope: p.prediction_kind, prediction_mode: scope })}`}
        >
          查看策略预测记录
        </a>
      </Button>
    </div>
  );
}
function DecisionWindowSubject({ item, scope }: { item: SystemAlert; scope: AlertScope }) {
  const w = item.decision_window!;
  return (
    <div className="sys-alert-decision-window">
      <p>
        <strong>决策窗口登记</strong> · 可见账户 {w.account_id.slice(0, 8)} ·{' '}
        {decisionStatuses[item.source_status]}
      </p>
      <p>决策收盘 {stamp(w.decision_close)} · 北京时间</p>
      <p>
        原决策窗口 {stamp(w.window_start)} — {stamp(w.window_end)} · 北京时间
      </p>
      <p>
        最近检查 {w.last_checked_at ? <>{stamp(w.last_checked_at)} · 北京时间</> : '尚无检查记录'}
      </p>
      <p>
        {w.next_check_at ? (
          <>下次计划 {stamp(w.next_check_at)} · 北京时间（原计划不等于已经执行）</>
        ) : (
          '暂无计划检查'
        )}
      </p>
      {item.reason_code === 'DECISION_WINDOW_OVERDUE' && (
        <p className="sys-alert-revision-warning">
          原窗口已结束，登记尚未更新；不是已经持久化的错过或未交易证明。
        </p>
      )}
      {item.source_status === 'missed' && (
        <p className="sys-alert-revision-warning">
          历史错过 · 仍需核对；不能补做。后续新窗口等待或成功不改变本条记录。
        </p>
      )}
      {w.successor_missing && (
        <p className="sys-alert-revision-warning">
          原窗口后续日历覆盖不足，该次推进未登记新窗口；不表示后来没有新窗口。原检查参考时点不是缺口发现时间。
        </p>
      )}
      {['submitted', 'no_trade'].includes(item.source_status) ? (
        <p>原窗口登记结果仅作参考；不证明订单成交、资金释放，也不把后续缺口算作原结果失败。</p>
      ) : (
        <p>等待输入、检查阻断或错过窗口都不等于策略选择不交易；本提醒不补单、不重新执行。</p>
      )}
      <p>这是登记与原检查的参考，不是故障尝试或恢复历史，也不证明后台持续在线。</p>
      <AccountLink account={w.account_id} scope={scope} />
    </div>
  );
}
const attentionLabels: Record<AlertAttentionItem['reason_code'], string> = {
  SOURCE_ACTIVE: '当前需核对',
  SOURCE_WAITING: '当前待证据',
  SOURCE_TERMINAL: '原任务已终止关注',
  HISTORICAL_MISSED: '历史错过 · 不能补做',
  CURRENT_WINDOW_ACTIVE: '当前窗口检查受阻',
  CURRENT_WINDOW_WAITING: '当前窗口等待输入',
  CURRENT_WINDOW_OVERDUE: '当前窗口登记待更新',
  CURRENT_SUCCESSOR_GAP: '当前后继窗口仍有登记缺口',
  ACCOUNT_INACTIVE: '账户当前未启用决策推进',
  OLD_RESUME_EPOCH: '原运行阶段记录',
  SUCCESSOR_REGISTERED: '后继窗口已登记',
  HISTORICAL_WINDOW: '历史窗口记录',
};
function AttentionEvidence({ attention }: { attention: AlertAttentionItem }) {
  const evidence = attention.evidence;
  return (
    <div className="sys-alert-attention-summary">
      <p>
        {attention.reason_code !== 'CURRENT_SUCCESSOR_GAP' && (
          <strong>
            {attention.reason_code === 'HISTORICAL_MISSED'
              ? '原任务历史记录'
              : attentionLabels[attention.reason_code]}
          </strong>
        )}
        {attention.historical_missed && (
          <span className="sys-alert-history-tag">历史错过 · 不能补做</span>
        )}
      </p>
      {attention.state === null && <p>不计入当前关注；原始诊断保留，不表示故障已恢复。</p>}
      {attention.reason_code === 'CURRENT_SUCCESSOR_GAP' && (
        <p>当前运行阶段尚无已核验后继窗口；原窗口结果与历史错过另行保留，不补单。</p>
      )}
      {evidence && (
        <>
          <p>
            当前控制：
            {evidence.desired_state === 'running'
              ? '期望运行'
              : evidence.desired_state === 'paused'
                ? '已暂停'
                : '已停止'}
            {evidence.archived && ' · 已归档'} · 账户 r{evidence.account_revision}
            （不是后台在线证明）
          </p>
          {evidence.frontier && (
            <p>本运行阶段最近登记：{stamp(evidence.frontier.decision_close)} · 北京时间</p>
          )}
          <details>
            <summary>
              查看当前关注核验依据
              <ChevronDown size={14} />
            </summary>
            <dl>
              <div>
                <dt>当前账户头</dt>
                <dd>
                  <code>{evidence.head_fact_id}</code>
                </dd>
              </div>
              <div>
                <dt>账户状态指纹</dt>
                <dd>
                  <code>{evidence.head_state_hash}</code>
                </dd>
              </div>
              <div>
                <dt>当前控制事实</dt>
                <dd>
                  <code>{evidence.control_fact_id ?? '未提供'}</code>
                </dd>
              </div>
              <div>
                <dt>控制时点</dt>
                <dd>
                  {evidence.control_processed_at ? stamp(evidence.control_processed_at) : '未提供'}{' '}
                  · 北京时间
                </dd>
              </div>
              <div>
                <dt>当前运行登记</dt>
                <dd>
                  <code>{evidence.current_resume_fact_id}</code>
                </dd>
              </div>
              <div>
                <dt>最近登记窗口</dt>
                <dd>
                  <code>{evidence.frontier?.window_id}</code>
                </dd>
              </div>
              <div>
                <dt>已登记后继</dt>
                <dd>
                  {evidence.successor ? (
                    <>
                      <code>{evidence.successor.window_id}</code>
                      <br />
                      {stamp(evidence.successor.decision_close)} · 北京时间
                    </>
                  ) : (
                    '本次核验未提供后继窗口'
                  )}
                </dd>
              </div>
              <div>
                <dt>核验上下文</dt>
                <dd>
                  <code>{evidence.context_fingerprint}</code>
                </dd>
              </div>
              <div>
                <dt>统计口径</dt>
                <dd>
                  当前控制与登记只决定是否当前关注，不改写原窗口状态、消费结果或历史错过；知悉也不扣减数量。
                </dd>
              </div>
            </dl>
          </details>
        </>
      )}
    </div>
  );
}
function AlertRecord({
  item,
  scope,
  attention,
}: {
  item: SystemAlert;
  scope: AlertScope;
  attention: AlertAttentionItem;
}) {
  return (
    <li
      className="sys-alert-record"
      data-severity={item.severity}
      data-state={
        attention.state ??
        (item.state === 'recovered' || item.state === 'closed' ? item.state : 'historical')
      }
      data-current={attention.state !== null}
    >
      <div className="sys-alert-record-heading">
        <h3>
          {attention.reason_code === 'CURRENT_SUCCESSOR_GAP'
            ? attentionLabels[attention.reason_code]
            : item.message}
        </h3>
        <span className="sys-alert-state">
          {attention.state === null && item.state === 'active'
            ? '非当前关注'
            : attention.reason_code === 'CURRENT_SUCCESSOR_GAP'
              ? '当前登记缺口'
              : item.prediction && item.state === 'recovered'
                ? item.prediction.issue?.status === 'missing'
                  ? '已补齐'
                  : '已修订'
                : item.prediction && item.source_status === 'awaiting_evaluation'
                  ? '待评估'
                  : item.decision_window && item.state === 'waiting'
                    ? '等待输入'
                    : item.reason_code === 'DECISION_WINDOW_OVERDUE'
                      ? '登记待更新'
                      : item.decision_window && item.source_status === 'missed'
                        ? '历史错过'
                        : states[item.state]}
        </span>
      </div>
      {(item.decision_window || attention.historical_missed) && (
        <>
          <AttentionEvidence attention={attention} />
          <p className="sys-alert-original">
            原始登记：{item.message} · {states[item.state]}
          </p>
        </>
      )}
      <p className="sys-alert-meta">
        <span>
          {attention.state === null && '原记录 · '}
          {item.severity === 'info' ? '信息' : item.severity === 'error' ? '错误' : '警告'}
        </span>
        <span>{kinds[item.kind]}</span>
        <span>{item.instrument_id ?? '品种身份未提供'}</span>
        <span>
          {(item.account_job || item.comparison_job) && '最近检查 '}
          {item.decision_window &&
            (item.reason_code === 'DECISION_WINDOW_OVERDUE' ? '原窗口结束参考 ' : '原检查参考 ')}
          {stamp(item.occurred_at)} · 北京时间
        </span>
      </p>
      <p className="sys-alert-action">
        <strong>{attention.state === null ? '原建议说明' : '建议处理'}</strong>
        {item.suggested_action}
      </p>
      {item.confirmation && (
        <div className="sys-alert-confirmation">
          <p>
            <strong>
              {item.confirmation.account_role === 'benchmark' ? '独立基准确认' : '策略账户确认'}
            </strong>{' '}
            · 账户 {item.confirmation.account_id.slice(0, 8)} · 订单{' '}
            {item.confirmation.order_id.slice(0, 12)}
          </p>
          <p>确认机会 {stamp(item.confirmation.due_at)} · 北京时间</p>
          <p>
            {item.confirmation.next_attempt_at ? (
              <>
                下次计划 {stamp(item.confirmation.next_attempt_at)} · 北京时间（计划不等于已经执行）
              </>
            ) : (
              '未安排下一次自动检查'
            )}
          </p>
          <p>确认任务状态不证明订单成交或资金已释放；以账户订单和账本为准，请勿据此重复下单。</p>
          <Button asChild variant="outline" size="small">
            <a
              href={`/?${new URLSearchParams({ page: 'simulation', simulation_scope: scope, account: item.confirmation.account_id })}`}
            >
              查看账户
            </a>
          </Button>
        </div>
      )}
      {item.account_job && (
        <div
          className="sys-alert-account-job"
          data-revision-stale={
            item.account_job.last_seen_revision !== item.account_job.current_revision
          }
        >
          <p>
            <strong>
              {item.account_job.account_role === 'benchmark' ? '独立基准账户诊断' : '策略账户诊断'}
            </strong>{' '}
            · {item.account_job.currency} · 可见账户 {item.account_job.account_id.slice(0, 8)}
          </p>
          <p>
            检查版本 r{item.account_job.last_seen_revision} / 当前版本 r
            {item.account_job.current_revision}
          </p>
          {item.account_job.account_role === 'benchmark' && (
            <p>上述版本属于独立基准侧，不是可见策略账户版本。</p>
          )}
          {item.account_job.last_seen_revision !== item.account_job.current_revision ? (
            <p className="sys-alert-revision-warning">
              当前账户已变化，最近检查结果不代表当前版本已核验。
            </p>
          ) : (
            <p>检查版本与当前版本一致；诊断仍以最近检查时点为准。</p>
          )}
          <p>下次计划 {stamp(item.account_job.next_check_at)} · 北京时间（计划不等于已经执行）</p>
          <p>
            这是最近检查的当前诊断，不是首次故障或恢复历史；不证明公司行动已入账或估值已经完成。
          </p>
          <Button asChild variant="outline" size="small">
            <a
              href={`/?${new URLSearchParams({ page: 'simulation', simulation_scope: scope, account: item.account_job.account_id })}`}
            >
              查看账户
            </a>
          </Button>
        </div>
      )}
      {item.comparison_job && <ComparisonSubject item={item} scope={scope} />}
      {item.prediction && <PredictionSubject item={item} scope={scope} />}
      {item.decision_window && <DecisionWindowSubject item={item} scope={scope} />}
      <details>
        <summary>
          {item.decision_window ? (
            '查看窗口登记与检查依据'
          ) : item.prediction ? (
            '查看到期与评估修订依据'
          ) : item.account_job || item.comparison_job ? (
            '查看最近检查依据'
          ) : (
            <>查看任务依据{item.recovery ? '与恢复记录' : ''}</>
          )}
          <ChevronDown size={14} />
        </summary>
        <dl>
          <div>
            <dt>
              {item.prediction
                ? '原始策略版本'
                : item.account_job || item.comparison_job || item.decision_window
                  ? '可见策略账户'
                  : '原始任务编号'}
            </dt>
            <dd>
              <code>{item.object_id}</code>
            </dd>
          </div>
          <div>
            <dt>提醒编号</dt>
            <dd>
              <code>{item.id}</code>
            </dd>
          </div>
          <div>
            <dt>原因代码</dt>
            <dd>
              <code>{item.reason_code}</code>
            </dd>
          </div>
          <div>
            <dt>来源状态</dt>
            <dd>
              {item.decision_window
                ? decisionStatuses[item.source_status]
                : item.comparison_job && item.source_status === 'incomplete'
                  ? '比较输入不完整'
                  : sourceStatuses[item.source_status]}
            </dd>
          </div>
          {!item.account_job &&
            !item.comparison_job &&
            !item.prediction &&
            !item.decision_window && (
              <div>
                <dt>{item.state === 'waiting' ? '检查尝试' : '故障尝试'}</dt>
                <dd>
                  {item.attempt === null ? '任务级记录，未提供尝试编号' : `第 ${item.attempt} 次`}
                </dd>
              </div>
            )}
          {(item.account_job || item.comparison_job) && (
            <div>
              <dt>记录口径</dt>
              <dd>最近检查的当前诊断；不推断首次故障、成功尝试或恢复历史。</dd>
            </div>
          )}
          {item.decision_window && (
            <>
              <div>
                <dt>原窗口标识</dt>
                <dd>
                  <code>{item.decision_window.window_id}</code>
                </dd>
              </div>
              <div>
                <dt>原登记标识</dt>
                <dd>
                  <code>{item.decision_window.resume_fact_id}</code>
                </dd>
              </div>
              <div>
                <dt>原发布版本</dt>
                <dd>
                  <code>{item.decision_window.release_id}</code>
                </dd>
              </div>
              <div>
                <dt>执行开盘 / 收盘</dt>
                <dd>
                  {stamp(item.decision_window.opens_at)} —{' '}
                  {stamp(item.decision_window.execution_closes_at)} · 北京时间
                </dd>
              </div>
              <div>
                <dt>后续覆盖</dt>
                <dd>
                  {item.decision_window.successor_missing
                    ? '后续日历覆盖不足；仅提示后续登记缺口。'
                    : '本条记录未标记后续覆盖缺口，不推断后续已就绪。'}
                </dd>
              </div>
              <div>
                <dt>记录口径</dt>
                <dd>
                  原窗口登记与检查参考；已登记的历史错过不会因为新窗口成功而变成恢复。后续覆盖提示的参考时间不是缺口发现时间。
                </dd>
              </div>
            </>
          )}
          {item.prediction && (
            <>
              <div>
                <dt>原始预测编号</dt>
                <dd>
                  <code>{item.prediction.prediction_id}</code>
                </dd>
              </div>
              {item.prediction.evaluation && (
                <>
                  <div>
                    <dt>当前评估编号</dt>
                    <dd>
                      <code>{item.prediction.evaluation.evaluation_id}</code>
                    </dd>
                  </div>
                  <div>
                    <dt>当前评估时点</dt>
                    <dd>{stamp(item.prediction.evaluation.evaluated_at)} · 北京时间</dd>
                  </div>
                  <div>
                    <dt>当前评估记录时点</dt>
                    <dd>{stamp(item.prediction.evaluation.recorded_at)} · 北京时间</dd>
                  </div>
                </>
              )}
              {item.prediction.issue && (
                <>
                  <div>
                    <dt>原评估问题</dt>
                    <dd>
                      v{item.prediction.issue.version} ·{' '}
                      {evaluationStatuses[item.prediction.issue.status]}
                    </dd>
                  </div>
                  <div>
                    <dt>原问题评估编号</dt>
                    <dd>
                      <code>{item.prediction.issue.evaluation_id}</code>
                    </dd>
                  </div>
                  <div>
                    <dt>原问题记录时点</dt>
                    <dd>{stamp(item.prediction.issue.recorded_at)} · 北京时间</dd>
                  </div>
                </>
              )}
              {item.prediction.revision_recovery && (
                <>
                  <div>
                    <dt>后续评估修订</dt>
                    <dd>
                      v{item.prediction.revision_recovery.version} ·
                      已评估；不是成功尝试或命中结论。
                    </dd>
                  </div>
                  <div>
                    <dt>修订评估编号</dt>
                    <dd>
                      <code>{item.prediction.revision_recovery.evaluation_id}</code>
                    </dd>
                  </div>
                  <div>
                    <dt>修订记录时点</dt>
                    <dd>{stamp(item.prediction.revision_recovery.recorded_at)} · 北京时间</dd>
                  </div>
                </>
              )}
            </>
          )}
          {item.confirmation && (
            <>
              <div>
                <dt>可见策略账户</dt>
                <dd>
                  <code>{item.confirmation.account_id}</code>
                </dd>
              </div>
              <div>
                <dt>确认账户角色</dt>
                <dd>
                  {item.confirmation.account_role === 'benchmark'
                    ? '独立基准（由可见策略账户查看）'
                    : '策略账户'}
                </dd>
              </div>
              <div>
                <dt>原始订单编号</dt>
                <dd>
                  <code>{item.confirmation.order_id}</code>
                </dd>
              </div>
            </>
          )}
          {item.recovery && (
            <>
              <div>
                <dt>恢复时点</dt>
                <dd>{stamp(item.recovery.occurred_at)} · 北京时间</dd>
              </div>
              <div>
                <dt>恢复尝试</dt>
                <dd>
                  同一任务第 {item.recovery.attempt} 次成功尝试
                  {item.confirmation && '；仅表示任务尝试结束，不证明成交或资金释放'}
                </dd>
              </div>
              <div>
                <dt>恢复依据</dt>
                <dd>{item.recovery.message}</dd>
              </div>
            </>
          )}
          {item.state === 'closed' && (
            <div>
              <dt>关闭说明</dt>
              <dd>任务在故障后被取消；关闭不等于成功恢复。</dd>
            </div>
          )}
        </dl>
      </details>
    </li>
  );
}

type CurrentAlertSummary = {
  data: AlertsPage | undefined;
  isError: boolean;
  isFetching: boolean;
  error: unknown;
};

function CurrentAttentionCheck({ summary }: { summary: CurrentAlertSummary }) {
  const snapshot = withdrawn(summary.error) ? undefined : summary.data;
  const previous = summary.isError || summary.isFetching;
  const state = !snapshot
    ? summary.isFetching
      ? 'checking'
      : 'unknown'
    : summary.isFetching
      ? 'checking'
      : summary.isError
        ? 'unconfirmed'
        : 'verified';
  return (
    <p
      className="sys-alert-current-summary"
      role="status"
      aria-label="最近当前关注核对"
      aria-atomic="true"
      data-state={state}
    >
      {summary.isFetching && snapshot && '正在核对 · '}
      {snapshot ? (
        <>
          {`${previous ? '上次' : '最近'}核对的当前关注 ${snapshot.attention.counts.active + snapshot.attention.counts.waiting}`}
          {' · '}
          {stamp(snapshot.checked_at)} · 北京时间
          {previous && ' · 本次未确认'}
        </>
      ) : summary.isFetching ? (
        '正在核对当前关注'
      ) : (
        '当前关注尚未核验'
      )}
    </p>
  );
}

function AlertsList({
  scope,
  status,
  refreshSummary,
  currentSummary,
}: {
  scope: AlertScope;
  status: AlertFilter;
  refreshSummary: () => void;
  currentSummary: CurrentAlertSummary;
}) {
  const client = useQueryClient();
  const first = useQuery({
    queryKey: ['service', 'system-alerts', 'list', scope, status],
    queryFn: async ({ signal, queryKey }) => {
      try {
        return await getAlerts(scope, status, signal);
      } catch (error) {
        if (!signal.aborted) withdrawScope(client, scope, error, queryKey);
        throw error;
      }
    },
    retry: false,
    staleTime: 0,
    refetchOnWindowFocus: false,
    refetchOnMount: 'always',
  });
  const [extra, setExtra] = useState<{ first: AlertsPage; pages: AlertsPage[] } | null>(null);
  const [pageError, setPageError] = useState<{ first: AlertsPage; error: unknown } | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  const error = pageError?.first === first.data ? pageError?.error : null;
  const hidden = withdrawn(first.error) || withdrawn(error);
  useEffect(() => {
    if (hidden) controller.current?.abort();
  }, [hidden]);
  const snapshot = hidden ? undefined : first.data;
  const pages = snapshot ? [snapshot, ...(extra?.first === snapshot ? extra.pages : [])] : [];
  const items = pages.flatMap((page) => page.items);
  const attentions = pages.flatMap((page) => page.attention.items);
  const next = pages.at(-1)?.next_cursor;
  const changed = error instanceof AlertsApiError && error.status === 409;
  async function append() {
    if (!snapshot || !next || loadingMore || first.isFetching || changed) return;
    controller.current?.abort();
    const request = new AbortController();
    controller.current = request;
    setLoadingMore(true);
    setPageError(null);
    try {
      const page = await getAlerts(scope, status, request.signal, {
        cursor: next,
        first: snapshot,
        previous: items.at(-1)!,
        seenIds: items.map((item) => item.id),
      });
      if (request.signal.aborted) return;
      setExtra({ first: snapshot, pages: [...pages.slice(1), page] });
    } catch (caught) {
      if (!request.signal.aborted) {
        withdrawScope(client, scope, caught);
        setPageError({ first: snapshot, error: caught });
      }
    } finally {
      if (controller.current === request && !request.signal.aborted) {
        controller.current = null;
        setLoadingMore(false);
      }
    }
  }
  async function refresh() {
    controller.current?.abort();
    controller.current = null;
    setLoadingMore(false);
    const result = await first.refetch();
    if (result.isSuccess) {
      setPageError(null);
      setExtra(null);
    }
    refreshSummary();
  }
  return (
    <>
      <div className="sys-alert-list-toolbar">
        <div className="sys-alert-read-times">
          <CurrentAttentionCheck summary={currentSummary} />
          <p>
            {snapshot ? (
              <>以下固定读取截至 {stamp(snapshot.checked_at)} · 北京时间</>
            ) : (
              '仅查询已有后台任务记录'
            )}
          </p>
          <p>数量变化不代表单项恢复；刷新列表读取新正文。</p>
        </div>
        <Button
          variant="outline"
          size="small"
          disabled={first.isFetching}
          onClick={() => void refresh()}
        >
          <RefreshCw size={14} className={first.isFetching ? 'spin' : undefined} />
          {first.isFetching ? '正在刷新提醒' : '刷新提醒列表'}
        </Button>
      </div>
      {(first.isError || error) && (
        <div className="sys-alert-notice sys-alert-error" role="alert">
          <p>{alertsError(first.isError ? first.error : error)}</p>
          {snapshot && <p>保留的是上述时点的旧记录，不代表当前状态。</p>}
        </div>
      )}
      {snapshot && first.isFetching && (
        <p className="sys-alert-notice" role="status">
          正在检查最新状态，暂时保留原读取记录。
        </p>
      )}
      {!snapshot && first.isPending && (
        <p className="sys-alert-notice" role="status">
          正在读取后台任务提醒，其他页面功能仍可使用。
        </p>
      )}
      {snapshot && (
        <>
          <dl className="sys-alert-counts" aria-label="当前关注数量">
            <div>
              <dt>当前需核对</dt>
              <dd>{snapshot.attention.counts.active}</dd>
            </div>
            <div>
              <dt>当前待证据</dt>
              <dd>{snapshot.attention.counts.waiting}</dd>
            </div>
            <div>
              <dt>历史错过</dt>
              <dd>{snapshot.attention.counts.historical_missed}</dd>
            </div>
          </dl>
          <p className="sys-alert-count-note">
            历史错过可能同时关联当前后续缺口，三项不可相加。知悉不扣减当前关注；数字不是未读数或系统健康结论。
          </p>
          <details className="sys-alert-raw-counts">
            <summary>查看原始记录状态</summary>
            <dl aria-label="本次读取的提醒数量">
              <div>
                <dt>待处理</dt>
                <dd>{snapshot.counts.active}</dd>
              </div>
              <div>
                <dt>已恢复</dt>
                <dd>{snapshot.counts.recovered}</dd>
              </div>
              <div>
                <dt>已关闭</dt>
                <dd>{snapshot.counts.closed}</dd>
              </div>
              <div>
                <dt>待证据</dt>
                <dd>{snapshot.counts.waiting}</dd>
              </div>
            </dl>
          </details>
          {items.length ? (
            <ul className="sys-alert-records">
              {items.map((item, index) => (
                <AlertRecord
                  key={item.id}
                  item={item}
                  scope={scope}
                  attention={attentions[index]}
                />
              ))}
            </ul>
          ) : (
            <p className="sys-alert-notice">
              {status === 'active'
                ? '本次读取未发现当前关注事项；历史错过可在全部记录中查看。'
                : '本次读取没有后台任务提醒记录。'}
              这不代表整个系统正常。
            </p>
          )}
          <div className="sys-alert-pagination">
            <span>
              已显示 {items.length} / {snapshot.filtered_count} 条 · 固定读取上下文
            </span>
            {next && (
              <Button
                variant="outline"
                size="small"
                disabled={loadingMore || first.isFetching || changed}
                onClick={() => void append()}
              >
                {loadingMore ? '正在读取更多' : '再加载 20 条提醒'}
              </Button>
            )}
          </div>
        </>
      )}
    </>
  );
}

function ScopedAlerts({ scope }: { scope: AlertScope }) {
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<AlertFilter>('active');
  const trigger = useRef<HTMLButtonElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const scans = useScanStatus(scope);
  const monitor = useIncidentMonitor(scope);
  const summary = useQuery({
    queryKey: ['service', 'system-alerts', 'summary', scope],
    queryFn: async ({ signal, queryKey }) => {
      try {
        return await getAlerts(scope, 'active', signal);
      } catch (error) {
        if (!signal.aborted) withdrawScope(client, scope, error, queryKey);
        throw error;
      }
    },
    retry: false,
    staleTime: 30_000,
    refetchInterval: 60_000,
    refetchOnWindowFocus: false,
  });
  useEffect(() => {
    if (!open) return;
    revealHeading(heading.current);
  }, [open]);
  const range = scope === 'fixture' ? '测试范围' : '真实范围';
  const label = summary.isError
    ? '待核对'
    : summary.data
      ? String(summary.data.attention.counts.active + summary.data.attention.counts.waiting)
      : '读取中';
  const target = open ? document.getElementById('system-alerts-host') : null;
  const panel = (
    <section className="panel sys-alerts" aria-label="后台任务提醒" id="system-alerts-panel">
      <div className="sys-alert-heading">
        <div>
          <p className="sys-alert-eyebrow">后台运行 · {range}</p>
          <h2 ref={heading} tabIndex={-1}>
            后台任务提醒
          </h2>
        </div>
        <Button
          variant="ghost"
          size="small"
          onClick={() => {
            setOpen(false);
            trigger.current?.focus({ preventScroll: true });
          }}
        >
          <X size={15} />
          收起提醒
        </Button>
      </div>
      <p className="sys-alert-coverage">
        覆盖行情研究、注册策略观察、历史回测、订单确认，公司行动、账户估值和双侧比较的当前诊断，以及预测到期与评估修订、决策窗口登记；决策关注核验当前账户控制与登记，不展示金融账本。
        待证据不等于任务失败；评估修订不代表预测命中。{ALERT_COVERAGE.length}{' '}
        项任务提醒来源，后台扫描另列；两者均不代表任务成功或持续在线。
        顶部仅统计当前关注；历史错过独立保留，不是未读数或可重试任务数。暂停、停止、归档及新运行阶段不等于旧异常恢复。
      </p>
      {scope === 'fixture' && (
        <p className="sys-alert-scope">当前为 TEST 合成任务范围，不代表真实市场运行。</p>
      )}
      <ScanStatus status={scans} />
      <div className="sys-alert-filters" role="group" aria-label="提醒筛选">
        {(['active', 'all'] as const).map((filter) => (
          <Button
            key={filter}
            variant={status === filter ? 'default' : 'outline'}
            size="small"
            aria-pressed={status === filter}
            onClick={() => setStatus(filter)}
          >
            {filter === 'active' ? '当前关注' : '全部记录'}
          </Button>
        ))}
      </div>
      <AlertsList
        key={status}
        scope={scope}
        status={status}
        refreshSummary={() => void summary.refetch()}
        currentSummary={summary}
      />
      <IncidentMonitorStatus status={monitor} />
      <IncidentHistory scope={scope} />
    </section>
  );
  return (
    <>
      <Button
        ref={trigger}
        className="sys-alerts-trigger"
        variant="ghost"
        size="small"
        aria-label={`运行提醒 ${label} · ${range}${summary.isError ? ' · 更新失败' : ''}${scans.attention ? (scans.pending ? ' · 扫描读取中' : ' · 扫描待核对') : ''}`}
        aria-description={`本 API 异常监测：${monitorTopLabel(monitor)}；来源投递与其他采样独立核对，不改变当前关注数量。`}
        title={`本 API 异常监测：${monitorTopLabel(monitor)}`}
        data-monitor-state={monitor.response?.state ?? 'unverified'}
        aria-controls="system-alerts-panel"
        aria-expanded={open}
        onClick={() => (open ? revealHeading(heading.current) : setOpen(true))}
        data-attention={
          summary.isError ||
          (!!summary.data &&
            summary.data.attention.counts.active + summary.data.attention.counts.waiting > 0) ||
          scans.attention ||
          monitor.attention
        }
      >
        <Bell size={17} />
        <span className="sys-alerts-trigger-label">
          {summary.isError
            ? '运行待核对'
            : scans.attention
              ? scans.pending
                ? '扫描读取中'
                : '扫描待核对'
              : '运行提醒'}
          <small
            className="incident-monitor-top"
            data-attention={monitor.attention}
            aria-hidden="true"
          >
            {monitorTopLabel(monitor)}
          </small>
        </span>
        <span className="sys-alerts-trigger-count">
          {summary.isError
            ? '?'
            : summary.data
              ? summary.data.attention.counts.active + summary.data.attention.counts.waiting
              : '…'}
          {scans.attention && (
            <span className="sys-alerts-scan-attention">{scans.pending ? '…' : '!'}</span>
          )}
          {!scans.attention && monitor.attention && (
            <span className="sys-alerts-scan-attention" aria-hidden="true">
              !
            </span>
          )}
        </span>
      </Button>
      {target && createPortal(panel, target)}
    </>
  );
}

export function SystemAlerts({ scope }: { scope: AlertScope }) {
  return <ScopedAlerts key={scope} scope={scope} />;
}
