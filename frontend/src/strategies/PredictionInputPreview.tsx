import { useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { ClipboardCheck, FlaskConical, LoaderCircle } from 'lucide-react';
import { Button } from '../components/ui/button';
import { StrategyApiError, type Release } from './api';
import { backtestTime as stamp } from './backtest-format';
import {
  getObservationRuntime,
  isObservationRuntime,
  observationRuntimeKey,
  type ObservationRuntime,
} from './observation-api';
import {
  getPredictionInputPreview,
  inputPreviewError,
  type InputCheckCategory,
  type InputCheckReason,
  type PredictionInputPreview as Preview,
} from './prediction-input-api';
import './prediction-input.css';

const category: Record<InputCheckCategory, string> = {
  target: '预测目标',
  sealed_input: '封存行情与日历',
  registered_observation: '精确注册观察',
  calendar_target: '目标交易日',
  formal_window: '正式观察时窗',
  prediction_use: '独立预测用途',
  strategy_intent: '策略运行意图',
};
const reasons: Record<InputCheckReason, string> = {
  PREDICTION_TARGET_REQUIRED: '尚未配置明确预测目标。',
  SEALED_INPUT_INVALID: '所选观察的封存输入未通过完整校验。',
  SOURCE_NOT_VERIFIED: '封存来源尚未核验。',
  CALENDAR_NOT_APPROVED: '日历尚未获准。',
  IDENTITY_NOT_VERIFIED: '输入身份未通过核验。',
  SOURCE_COVERAGE_INCOMPLETE: '来源覆盖不完整。',
  SEALED_INPUT_UNAVAILABLE: '无法读取本观察的封存输入。',
  REGISTERED_PROOF_INVALID: '注册观察的原始证明不一致。',
  FORMAL_OBSERVATION_REQUIRED: '初始化观察不能替代正式观察。',
  OBSERVATION_INSUFFICIENT: '观察样本不足。',
  INSTANCE_REVISION_MISMATCH: '观察所属实例版本已变化。',
  OBSERVATION_EXPIRED: '原注册观察已过期。',
  REGISTERED_INPUT_NOT_CHECKED: '尚未核验注册观察的完整输入。',
  TARGET_NOT_CONFIGURED: '无明确目标，不推算目标日期。',
  CALENDAR_INPUT_NOT_CHECKED: '尚未核验目标所需日历。',
  FUTURE_CALENDAR_INCOMPLETE: '后续交易日历不足，保留跨度但不猜日期。',
  TARGET_CALENDAR_INVALID: '目标日历校验未通过。',
  CALENDAR_COVERAGE_ENDED: '目标超出已核验日历覆盖。',
  FORMAL_WINDOW_NOT_CHECKED: '正式发行时窗尚未核验。',
  OUTSIDE_FORMAL_WINDOW: '当前不在原配置的正式时窗内。',
  HISTORICAL_REQUIRES_BACKFILL: '历史观察不能补作当时的正式预测。',
  FIXTURE_PREVIEW_ONLY: '仅 TEST 工程核对，不授予真实预测许可。',
  REAL_PREDICTION_NOT_APPROVED: '实际来源尚无独立正式预测用途许可。',
  SOURCE_INPUT_NOT_CHECKED: '来源输入尚未核验，不推断预测许可。',
  STRATEGY_NOT_RUNNING: '当前策略没有运行意图。',
  RESEARCH_DISABLED: '当前品种未开放研究用途。',
  INSTANCE_UNAVAILABLE: '当前策略实例尚不可读取。',
};
const checkStatus = { verified: '已核验事实', blocked: '受阻', not_checked: '未核验' };
const recordStatus = { verified: '封存已核验', invalid: '封存无效', not_checked: '尚未核验' };
const originalTime = (value: string | null) => (value === null ? '未核验' : stamp(value));
const coverage = (start: string | null, end: string | null) =>
  start === null || end === null ? '未核验' : `${start} → ${end}`;
function PreviewFacts({ value }: { value: Preview }) {
  const fields = [
    ['行情样本', value.market.sample_count === null ? '未核验' : String(value.market.sample_count)],
    ['行情封存', recordStatus[value.market.record_status]],
    ['行情覆盖', coverage(value.market.coverage_start, value.market.coverage_end)],
    ['原行情收取时点', originalTime(value.market.received_at)],
    ['日历封存', recordStatus[value.calendar.record_status]],
    [
      '日历覆盖 / 场次',
      `${coverage(value.calendar.coverage_start, value.calendar.coverage_end)} / ${value.calendar.session_count === null ? '未核验' : value.calendar.session_count}`,
    ],
    ['日历截至（非收取时间）', originalTime(value.calendar.as_of)],
    [
      '目标跨度',
      value.target.horizon_sessions === null
        ? '未配置目标，不推算日期'
        : `${value.target.horizon_sessions} 个交易日`,
    ],
    [
      '目标日期',
      value.target.status === 'resolved'
        ? coverage(value.target.start_date, value.target.end_date)
        : '尚未解出，不猜工作日',
    ],
    [
      '目标收盘时点',
      value.target.status === 'resolved'
        ? `${originalTime(value.target.start_close_at)} → ${originalTime(value.target.end_close_at)}`
        : '未核验',
    ],
    [
      '观察类型 / 状态',
      `${value.observation.kind === 'formal' ? '正式观察' : '初始化'} / ${value.observation.status === 'valid' ? '有效' : '样本不足'}`,
    ],
    ['观察决策日期', value.observation.decision_date],
    [
      '原生成 / 记录时点',
      `${stamp(value.observation.generated_at)} / ${stamp(value.observation.recorded_at)}`,
    ],
    ['原观察有效至', stamp(value.observation.valid_until)],
    [
      '当前 / 观察实例版本',
      `${value.instance_revision === null ? '未记录' : `v${value.instance_revision}`} / v${value.observation_instance_revision}`,
    ],
  ];
  const identifiers = [
    ['精确注册观察', value.strategy_observation_id],
    ['本观察行情快照', value.snapshot_id],
    ['原始来源观察', value.source_observation_id],
    ['日历快照', value.calendar_snapshot_id],
    ['已核验日历标识', value.calendar.calendar_id],
    ['日历证据哈希', value.calendar.evidence_hash],
    ['本次输入上下文', value.input_context_hash],
    ['发布配置', value.config_hash],
    ['发布代码', value.code_hash],
  ];
  return (
    <>
      <dl className="pi-facts" aria-label="所选观察的封存事实">
        {fields.map(([label, text]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{text}</dd>
          </div>
        ))}
      </dl>
      <details className="pi-identifiers">
        <summary>查看精确标识与证据引用</summary>
        <dl className="pi-facts">
          {identifiers.map(([label, text]) => (
            <div key={label!}>
              <dt>{label}</dt>
              <dd>{text === null ? '未核验' : <code>{text}</code>}</dd>
            </div>
          ))}
        </dl>
      </details>
    </>
  );
}
type Session = {
  phase: 'idle' | 'pending' | 'missing' | 'error' | 'expired' | 'result';
  value: Preview | null;
  deadline?: number;
  error?: string;
};
const expired: Session = { phase: 'expired', value: null };
type Selection = { id: string; revision: number | null; checkedAt: string; desired: string };
const timeOrder = (value: string) =>
  `${value.slice(0, 19)}.${(value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0')}`;
function changedContext(runtime: ObservationRuntime, selection: Selection) {
  const accessWithdrawn =
    runtime.instance.actual_state === 'blocked' &&
    [
      'RESEARCH_DISABLED',
      'SOURCE_NOT_VERIFIED',
      'CALENDAR_NOT_APPROVED',
      'SOURCE_COVERAGE_INCOMPLETE',
    ].includes(runtime.instance.reason_code ?? '');
  return (
    timeOrder(runtime.checked_at) >= timeOrder(selection.checkedAt) &&
    (accessWithdrawn ||
      runtime.latest_observation?.id !== selection.id ||
      runtime.instance.revision !== selection.revision ||
      runtime.instance.desired_state !== selection.desired)
  );
}
const contextChanged = '当前注册观察或实例已变化，已撤下旧核对；请手动重新核对。';
function PreviewSession({ release }: { release: Release }) {
  const queryClient = useQueryClient();
  const [session, setSession] = useState<Session>({ phase: 'idle', value: null });
  const controller = useRef<AbortController | null>(null);
  const selection = useRef<Selection | null>(null);
  useEffect(
    () => () => {
      controller.current?.abort();
      controller.current = null;
    },
    [],
  );
  useEffect(() => {
    const queryKey = JSON.stringify(observationRuntimeKey(release));
    return queryClient.getQueryCache().subscribe((event) => {
      if (JSON.stringify(event.query.queryKey) !== queryKey) return;
      const withdraw = (message: string) => {
        controller.current?.abort();
        controller.current = null;
        selection.current = null;
        setSession({ phase: 'error', value: null, error: message });
      };
      if (event.type === 'updated' && event.action.type === 'error') {
        const error = event.query.state.error;
        if (
          controller.current &&
          error instanceof StrategyApiError &&
          ([403, 404].includes(error.status) || error.code === 'INVALID_RESPONSE')
        )
          withdraw(inputPreviewError(error));
        return;
      }
      if (
        !selection.current ||
        !(event.type === 'removed' || (event.type === 'updated' && event.action.type === 'success'))
      )
        return;
      const runtime: unknown = event.query.state.data;
      if (!isObservationRuntime(runtime, release)) {
        if (event.type === 'updated')
          withdraw(inputPreviewError(new StrategyApiError(0, 'INVALID_RESPONSE')));
        return;
      }
      if (timeOrder(runtime.checked_at) < timeOrder(selection.current.checkedAt)) return;
      if (event.type === 'removed' || changedContext(runtime, selection.current))
        withdraw(contextChanged);
    });
  }, [queryClient, release]);
  useEffect(() => {
    if (!session.value || session.deadline === undefined) return;
    const value = session.value;
    const deadline = session.deadline;
    const withdraw = () => setSession((current) => (current.value === value ? expired : current));
    const resume = () => {
      if (Date.now() >= deadline) withdraw();
    };
    const timer = window.setTimeout(withdraw, Math.max(0, deadline - Date.now()));
    window.addEventListener('focus', resume);
    document.addEventListener('visibilitychange', resume);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener('focus', resume);
      document.removeEventListener('visibilitychange', resume);
    };
  }, [session.value, session.deadline]);

  const check = async () => {
    controller.current?.abort();
    const active = new AbortController();
    controller.current = active;
    selection.current = null;
    const current = () => controller.current === active && !active.signal.aborted;
    setSession({ phase: 'pending', value: null });
    try {
      for (let attempt = 0; attempt < 2; attempt++) {
        const runtime = await getObservationRuntime(release, active.signal);
        if (!current()) return;
        if (!runtime.latest_observation) {
          setSession({ phase: 'missing', value: null });
          return;
        }
        selection.current = {
          id: runtime.latest_observation.id,
          revision: runtime.instance.revision,
          checkedAt: runtime.checked_at,
          desired: runtime.instance.desired_state,
        };
        try {
          const value = await getPredictionInputPreview(
            release,
            runtime.latest_observation,
            active.signal,
          );
          if (!current()) return;
          if (
            timeOrder(value.checked_at) < timeOrder(runtime.checked_at) ||
            (value.instance_revision !== null &&
              value.instance_revision < runtime.instance.revision)
          )
            throw new StrategyApiError(0, 'INVALID_RESPONSE');
          const finalSelection = {
            ...selection.current!,
            revision: value.instance_revision,
            checkedAt: value.checked_at,
          };
          const cached: unknown = queryClient.getQueryData(observationRuntimeKey(release));
          if (isObservationRuntime(cached, release) && changedContext(cached, finalSelection)) {
            active.abort();
            setSession({ phase: 'error', value: null, error: contextChanged });
            return;
          }
          selection.current = finalSelection;
          const deadline = Math.min(Date.parse(value.expires_at), Date.now() + 60_000);
          setSession(deadline <= Date.now() ? expired : { phase: 'result', value, deadline });
          return;
        } catch (error) {
          if (!current()) return;
          if (
            attempt === 0 &&
            error instanceof StrategyApiError &&
            error.status === 409 &&
            error.code === 'INPUT_SELECTION_CHANGED'
          )
            continue;
          throw error;
        }
      }
    } catch (error) {
      if (current()) setSession({ phase: 'error', value: null, error: inputPreviewError(error) });
    }
  };
  const value = session.value;
  const counts = value
    ? {
        verified: value.checks.filter((item) => item.status === 'verified').length,
        blocked: value.checks.filter((item) => item.status === 'blocked').length,
      }
    : null;
  return (
    <section className="pi-preview" aria-label="当前封存输入核对">
      <div className="pi-heading">
        <div>
          <h3>
            <ClipboardCheck size={16} aria-hidden="true" />
            当前封存输入
          </h3>
          <p>核对所选版本最新注册观察的原始封存事实，不生成预测。</p>
        </div>
        <Button
          variant="outline"
          size="small"
          disabled={session.phase === 'pending'}
          onClick={() => void check()}
        >
          {session.phase === 'pending' && (
            <LoaderCircle size={13} className="spin" aria-hidden="true" />
          )}
          {session.phase === 'pending' ? '正在核对…' : '核对当前封存输入'}
        </Button>
      </div>
      {release.config.instrument_ids[0].startsWith('TEST:') && (
        <p className="pi-fixture">
          <FlaskConical size={14} aria-hidden="true" />
          <strong>TEST 工程核对 · 非真实预测许可</strong>
        </p>
      )}
      <div
        className="pi-status"
        role={session.phase === 'error' ? 'alert' : 'status'}
        aria-live="polite"
      >
        {session.phase === 'idle' && '尚未核对。仅在点击后重新读取当前观察；不会沿用旧正式记录。'}
        {session.phase === 'pending' && '正在重新读取当前注册观察与精确封存输入…'}
        {session.phase === 'missing' && '当前尚无注册观察，未发送输入预检。'}
        {session.phase === 'expired' && '核对快照已过期，已撤下事实；请手动重新核对。'}
        {session.phase === 'error' && session.error}
        {value && counts && (
          <div aria-label="本次输入核对结果">
            <strong>{counts.blocked ? `${counts.blocked} 项受阻` : '事实核对完成'}</strong>
            <span>{counts.verified}/7 项事实已核验 · 未执行发行事务</span>
            <small>
              本次读取 {stamp(value.checked_at)} · 核对有效至 {stamp(value.expires_at)}
            </small>
          </div>
        )}
      </div>
      {value && (
        <details className="pi-details">
          <summary>展开七项核对与封存事实</summary>
          <p className="pi-boundary">
            只读预检不是发行或交易许可；所有事实仍属于本条观察，不会补选旧
            formal、采集行情或写入记录。
          </p>
          <ol className="pi-checks" aria-label="七项输入核对">
            {value.checks.map((item) => (
              <li key={item.category} data-status={item.status}>
                <div>
                  <strong>{category[item.category]}</strong>
                  <span>{checkStatus[item.status]}</span>
                </div>
                <p>
                  {item.reason_code === null
                    ? '仅此项事实已核验，不代表整体验证或发行就绪。'
                    : reasons[item.reason_code]}
                </p>
                {item.reason_code && <code>{item.reason_code}</code>}
              </li>
            ))}
          </ol>
          <PreviewFacts value={value} />
          <ul className="pi-limitations">
            {value.limitations.map((item, index) => (
              <li key={index}>{item}</li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}
export function PredictionInputPreview({ release }: { release: Release }) {
  const identity = JSON.stringify([
    release.id,
    release.config_hash,
    release.code_hash,
    release.config.instrument_ids,
    release.config.prediction_target ?? null,
    release.instance.revision,
    release.instance.desired_state,
    release.archived,
  ]);
  return <PreviewSession key={identity} release={release} />;
}
