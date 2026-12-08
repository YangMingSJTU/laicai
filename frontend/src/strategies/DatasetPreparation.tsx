import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useIsMutating, useQueryClient } from '@tanstack/react-query';
import { CheckCircle2, Database, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import type { Release } from './api';
import { CostSummary, DatasetEvidence } from './BacktestReportView';
import { ReadonlyFields } from './WorkspaceParts';
import {
  DatasetPreparationApiError,
  datasetPreparationError,
  getDatasetPreparation,
  type DatasetPreparation as Preview,
  type PreparedDataset,
  type PreparationReason,
} from './dataset-preparation-api';
import {
  HISTORICAL_BACKTEST_WRITE_KEY,
  clearSettledDatasetCommand,
  datasetPreparationOwnerKey,
  hasUnconfirmedDatasetRegistration,
  retryDatasetRegistration,
  startDatasetRegistration,
  useDatasetCommandState,
} from './dataset-preparation-command';
import './dataset-preparation.css';

const REASONS: Record<PreparationReason, string> = {
  SEALED_INPUT_REQUIRED:
    '本机尚无可用的完整封存行情。请先取得合法封存数据，再重新预览；这里不会联网采集。',
  DATASET_INSTRUMENT_UNSUPPORTED:
    '当前发布品种没有已审执行配方。现有配方仅适用于沪深300ETF，不会替换品种。',
  FROZEN_STRATEGY_UNAVAILABLE: '原发布版本的策略代码与当前执行环境不匹配，不会改写旧版本。',
  DATASET_TIMING_MISMATCH: '原发布版本的决策延迟与180分钟要求不一致，请选择或发布匹配版本。',
  DATASET_INTERVAL_MISMATCH: '执行区间没有与原发布时点对齐，不会静默缩短期间。',
  IDENTITY_NOT_VERIFIED: '品种身份尚不能按这份配方核验，不使用示例身份兜底。',
  CALENDAR_NOT_APPROVED: '封存日历未通过本配方核验，不按工作日补造交易日。',
  SEALED_INPUT_MISMATCH: '本次封存输入未通过一致性核验，不改用较旧的数据。',
  TRADING_DAY_GAP: '固定区间的交易日行情不完整，不能补零或跳过缺日。',
  EXECUTION_DATA_NOT_APPROVED: '当前执行证据不符合原审核范围，不能沿用相同来源名称登记。',
  REVIEWED_SOURCE_MISMATCH: '封存行情与原来源审核不匹配，不能登记这份输入。',
};
type Props = { release: Release; onRegistered: (dataset: PreparedDataset) => void };
export function DatasetPreparation(props: Props) {
  return <Preparation key={datasetPreparationOwnerKey(props.release)} {...props} />;
}
function Preparation({ release, onRegistered }: Props) {
  const client = useQueryClient();
  const { id, config_hash, code_hash } = release;
  const instrument = release.config.instrument_ids[0],
    delay = release.config.timing.delay_minutes;
  const owner = useMemo(
    () => ({
      id,
      config_hash,
      code_hash,
      config: { instrument_ids: [instrument], timing: { delay_minutes: delay } },
    }),
    [id, config_hash, code_hash, instrument, delay],
  );
  const state = useDatasetCommandState(client, owner);
  const writing = useIsMutating({ mutationKey: HISTORICAL_BACKTEST_WRITE_KEY }) > 0;
  const [preview, setPreview] = useState<Preview | null>(null);
  const [reading, setReading] = useState(false);
  const [readError, setReadError] = useState<unknown>(null);
  const [accepted, setAccepted] = useState(false);
  const reader = useRef<{ controller: AbortController; live: boolean } | null>(null);
  const readIntent = useRef(false);
  const notified = useRef<number | null>(null);
  const load = useCallback(async () => {
    if (hasUnconfirmedDatasetRegistration(client)) return;
    clearSettledDatasetCommand(client, owner);
    if (reader.current) {
      reader.current.live = false;
      reader.current.controller.abort();
    }
    const lease = { controller: new AbortController(), live: true };
    reader.current = lease;
    readIntent.current = true;
    setPreview(null);
    setReadError(null);
    setAccepted(false);
    setReading(true);
    try {
      const value = await getDatasetPreparation(owner, lease.controller.signal);
      if (reader.current === lease && lease.live && !lease.controller.signal.aborted)
        setPreview(value);
    } catch (error) {
      if (reader.current === lease && lease.live && !lease.controller.signal.aborted)
        setReadError(error);
    } finally {
      if (reader.current === lease) {
        reader.current = null;
        readIntent.current = false;
        setReading(false);
      }
    }
  }, [client, owner]);
  useEffect(() => {
    // Only a cancelled, unfinished explicit read may resume with Activity.
    if (readIntent.current && reader.current === null) void load();
    return () => {
      if (reader.current) {
        reader.current.live = false;
        reader.current.controller.abort();
        reader.current = null;
      }
    };
  }, [load]);
  const command = state.command;
  const result = command?.state.status === 'success' ? command.state.data : undefined;
  useEffect(() => {
    if (result && command && notified.current !== command.mutationId) {
      notified.current = command.mutationId;
      onRegistered(result.dataset);
    }
  }, [result, command, onRegistered]);
  const failure = command?.state.status === 'error' ? command.state.error : null;
  const withdrawn = failure instanceof DatasetPreparationApiError && failure.status === 403;
  const shown = withdrawn
    ? null
    : (preview ??
      (state.unconfirmed || result ? (command?.state.variables?.preview ?? null) : null));
  const selected = shown?.candidate;
  const canRegister = shown && ['ready', 'registered'].includes(shown.state) && !command;
  return (
    <section
      className="dp-prepare"
      aria-label="准备历史执行数据"
      aria-busy={reading || command?.state.status === 'pending'}
    >
      <div className="dp-heading">
        <div>
          <p className="dp-eyebrow">
            <Database size={14} aria-hidden="true" />
            本地封存数据
          </p>
          <h3>准备历史执行数据</h3>
        </div>
        <Button
          variant="outline"
          className="dp-read"
          disabled={reading || writing || state.globallyUnconfirmed}
          onClick={() => void load()}
        >
          <RefreshCw size={14} aria-hidden="true" />
          {reading
            ? '正在预览'
            : shown || command || readError
              ? '重新预览封存数据'
              : '预览本地封存数据'}
        </Button>
      </div>
      <p className="dp-intro">只读取本机已封存、已审范围内的行情；预览不会联网、登记或开始回测。</p>
      {state.globallyUnconfirmed && !state.unconfirmed && (
        <p className="dp-note" role="status">
          另一个发布版本有未确认的登记请求。请返回原版本核对结果，再提交新的操作。
        </p>
      )}
      {reading && (
        <p className="dp-note" role="status">
          正在核对原发布、封存快照与执行依据。
        </p>
      )}
      {readError !== null && (
        <p className="dp-error" role="alert">
          {datasetPreparationError(readError)}
        </p>
      )}
      {shown?.reason_code && (
        <p className="dp-note" role="status">
          {REASONS[shown.reason_code]}
          {shown.reason_code === 'DATASET_TIMING_MISMATCH' &&
            ' 当前发布延迟为' + delay + '分钟；不会修改原发布。'}
        </p>
      )}
      {selected && (
        <>
          <div className="dp-boundary">
            <strong>真实价格 · 受限历史研究</strong>
            <span>不可导出 · 不开放前瞻模拟</span>
          </div>
          <dl className="dp-core">
            <div>
              <dt>品种</dt>
              <dd>
                沪深300ETF <span>{shown.instrument_id}</span>
              </dd>
            </div>
            <div>
              <dt>固定核算区间</dt>
              <dd>2026-02-02 — 2026-06-30</dd>
              <small>收盘后180分钟决策 · 2026-01-05起预热</small>
            </div>
            <div>
              <dt>封存报价输入</dt>
              <dd>{selected.basis.bar_count} 条</dd>
              <small>历史源发布时间均未知，保留真实收取时点。</small>
            </div>
            <div className="dp-received">
              <dt>实际接收范围（UTC）</dt>
              <dd>
                <time dateTime={selected.basis.captured_from ?? ''}>
                  {selected.basis.captured_from}
                </time>
                {selected.basis.captured_through !== selected.basis.captured_from && (
                  <>
                    <span>至</span>
                    <time dateTime={selected.basis.captured_through ?? ''}>
                      {selected.basis.captured_through}
                    </time>
                  </>
                )}
              </dd>
            </div>
          </dl>
          <p className="dp-note">
            使用事后收到的未复权历史价格与行动覆盖，不代表当时已知信息；下一日开盘价仅为研究执行代理。
          </p>
          <details className="dp-evidence">
            <summary>费用、覆盖与完整依据</summary>
            <CostSummary rules={selected.rules} />
            <ReadonlyFields
              fields={[
                ['核算起止（UTC）', selected.start_at + ' — ' + selected.end_at],
                ['公司行动', '原事后报告核验该区间无分红、拆合；不外推其他日期。'],
                [
                  '覆盖起止（UTC）',
                  selected.corporate_action_coverage.starts_at +
                    ' — ' +
                    selected.corporate_action_coverage.ends_at,
                ],
                ['冻结快照', <code>{selected.snapshot_id}</code>],
                ['预期数据集', <code>{shown.dataset_id}</code>],
                ['封存上下文', <code>{shown.view_context_id}</code>],
                ['审核摘要', <code>{shown.review_hash}</code>],
                ['本次核对（UTC）', shown.checked_at],
              ]}
            />
            <DatasetEvidence basis={selected.basis} />
          </details>
        </>
      )}
      {canRegister && (
        <div className="dp-confirm">
          <label>
            <input
              type="checkbox"
              checked={accepted}
              disabled={writing || state.globallyUnconfirmed}
              onChange={(event) => setAccepted(event.target.checked)}
            />
            我确认仅按这份固定范围登记，不会开始回测。
          </label>
          <Button
            disabled={!accepted || writing || state.globallyUnconfirmed}
            onClick={() => {
              if (accepted) startDatasetRegistration(client, owner, shown);
            }}
          >
            {shown.state === 'registered' ? '确认并选择已登记数据集' : '登记这份数据集'}
          </Button>
        </div>
      )}
      {command?.state.status === 'pending' && (
        <p className="dp-note" role="status">
          正在登记原封存数据。请求已提交，离开页面不会取消；请等待确认。
        </p>
      )}
      {failure && (
        <div className="dp-error" role="alert">
          {state.unconfirmed && <strong>原登记结果仍未确认。</strong>}
          <p>{datasetPreparationError(failure)}</p>
          {state.unconfirmed ? (
            <Button
              variant="outline"
              disabled={writing}
              onClick={() => retryDatasetRegistration(client, owner)}
            >
              重试同一登记请求
            </Button>
          ) : (
            <p>请明确重新预览并核对条件；不会自动更换目标重试。</p>
          )}
        </div>
      )}
      {state.unconfirmed && command?.state.variables && (
        <details className="dp-evidence dp-command">
          <summary>原登记目标</summary>
          <p>这是已提交请求的固定引用，不表示当前具备新的使用许可。</p>
          <code>{command.state.variables.body.expected_dataset_id}</code>
          <code>{command.state.variables.body.view_context_id}</code>
        </details>
      )}
      {result && (
        <p className="dp-success" role="status">
          <CheckCircle2 size={16} aria-hidden="true" />
          数据集登记已确认并选中。下一步仍需单独核对初始资金与执行假设，再创建历史回测。
        </p>
      )}
    </section>
  );
}
