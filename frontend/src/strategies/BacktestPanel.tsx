import { useCallback, useRef, useState } from 'react';
import { useIsMutating, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { FlaskConical, RefreshCw, Square } from 'lucide-react';
import { Button } from '../components/ui/button';
import type { Release } from './api';
import { WorkspaceNotice, WorkspaceSection, ReadonlyFields } from './WorkspaceParts';
import {
  backtestError,
  cancelBacktest,
  createBacktest,
  getBacktestRuns,
  getDatasets,
  type BacktestRun,
} from './backtest-api';
import './backtest.css';
import { DatasetPreparation } from './DatasetPreparation';
import type { PreparedDataset } from './dataset-preparation-api';
import {
  HISTORICAL_BACKTEST_WRITE_KEY,
  hasUnconfirmedDatasetRegistration,
  useDatasetCommandState,
} from './dataset-preparation-command';
import { backtestDay, backtestTime as stamp } from './backtest-format';
import { backtestNumeric as numeric } from './backtest-report-format';
import { FixedBacktestReport } from './FixedBacktestReport';
import type { ReleaseReportTarget } from './strategy-links';
import { RealResearchBoundary, CostSummary, DatasetEvidence } from './BacktestReportView';

const WRITE_KEY = HISTORICAL_BACKTEST_WRITE_KEY;
const active = (run: BacktestRun) => ['queued', 'running', 'retry_wait'].includes(run.status);
const STATUS = {
  queued: '排队中',
  running: '计算中',
  retry_wait: '等待重试',
  succeeded: '报告已生成',
  failed: '失败',
  cancelled: '已取消',
};
function ReleaseBacktests({
  release,
  canOpenReport,
}: {
  release: Release;
  canOpenReport: boolean;
}) {
  const client = useQueryClient();
  const [datasetId, setDatasetId] = useState('');
  const [registeredDataset, setRegisteredDataset] = useState<PreparedDataset | null>(null);
  const [cash, setCash] = useState('100000');
  const [acceptedConfig, setAcceptedConfig] = useState<string | null>(null);
  const [selectedReport, setSelectedReport] = useState<ReleaseReportTarget | null>(null);
  const [limit, setLimit] = useState(20);
  const [error, setError] = useState<unknown>(null);
  const [unconfirmedCreate, setUnconfirmedCreate] = useState<string | null>(null);
  const commandRef = useRef<{ fingerprint: string; key: string } | null>(null);
  const datasets = useQuery({
    queryKey: ['historical-backtest', 'datasets', release.config.instrument_ids[0]],
    queryFn: ({ signal }) => getDatasets(release.config.instrument_ids[0], signal),
    retry: false,
  });
  const runs = useQuery({
    queryKey: ['historical-backtest', 'runs', release.id, limit],
    queryFn: ({ signal }) => getBacktestRuns(release.id, limit, signal),
    retry: false,
    refetchInterval: (query) => (query.state.data?.items.some(active) ? 5000 : false),
  });
  const mutation = useMutation({
    mutationKey: WRITE_KEY,
    mutationFn: (
      command:
        | { action: 'create'; dataset: string; cash: string; key: string }
        | { action: 'cancel'; id: string },
    ) =>
      command.action === 'create'
        ? createBacktest(release.id, command.dataset, command.cash, command.key)
        : cancelBacktest(command.id),
    retry: false,
    onSuccess: (_data, command) => {
      if (command.action === 'create' && commandRef.current?.key === command.key) {
        commandRef.current = null;
        setUnconfirmedCreate(null);
      }
      return client.invalidateQueries({ queryKey: ['historical-backtest', 'runs', release.id] });
    },
  });
  const commandState = useDatasetCommandState(client, release);
  const pending = useIsMutating({ mutationKey: WRITE_KEY }) > 0 || commandState.globallyUnconfirmed;
  const options = registeredDataset
    ? [
        registeredDataset,
        ...(datasets.data?.items ?? []).filter((item) => item.id !== registeredDataset.id),
      ]
    : (datasets.data?.items ?? []);
  // Only an untouched default selection may follow the directory's first row.
  // An explicit/registered target never falls through to another dataset.
  const dataset = datasetId ? options.find((item) => item.id === datasetId) : options[0];
  const registered = useCallback((value: PreparedDataset) => {
    setRegisteredDataset(value);
    setDatasetId(value.id);
    setAcceptedConfig(null);
  }, []);
  const configFingerprint = JSON.stringify([release.id, dataset?.id ?? null, cash]);
  const differentUnconfirmedCreate =
    unconfirmedCreate !== null && unconfirmedCreate !== configFingerprint;
  const accepted = acceptedConfig === configFingerprint;
  const timingMatches = dataset?.decision_delay_minutes === release.config.timing.delay_minutes;
  const validCash = /^\d+(?:\.\d{1,2})?$/.test(cash) && Number(cash) > 0 && Number(cash) <= 1e12;
  const create = async () => {
    if (
      !dataset ||
      !accepted ||
      !validCash ||
      !timingMatches ||
      differentUnconfirmedCreate ||
      client.isMutating({ mutationKey: WRITE_KEY }) ||
      hasUnconfirmedDatasetRegistration(client)
    )
      return;
    setError(null);
    const fingerprint = JSON.stringify([release.id, dataset.id, cash]);
    if (commandRef.current?.fingerprint !== fingerprint)
      commandRef.current = { fingerprint, key: crypto.randomUUID() };
    setUnconfirmedCreate(fingerprint);
    try {
      await mutation.mutateAsync({
        action: 'create',
        dataset: dataset.id,
        cash,
        key: commandRef.current.key,
      });
      setAcceptedConfig(null);
    } catch (caught) {
      setError(caught);
    }
  };
  const cancel = async (id: string) => {
    if (client.isMutating({ mutationKey: WRITE_KEY }) || hasUnconfirmedDatasetRegistration(client))
      return;
    setError(null);
    try {
      await mutation.mutateAsync({ action: 'cancel', id });
    } catch (caught) {
      setError(caught);
    }
  };
  return (
    <>
      <DatasetPreparation release={release} onRegistered={registered} />
      {datasets.isError ? (
        <WorkspaceNotice title="回测数据集读取失败" error retry={() => void datasets.refetch()}>
          {backtestError(datasets.error)}
        </WorkspaceNotice>
      ) : datasets.isPending ? (
        <WorkspaceNotice title="正在确认可用执行数据" pending>
          只提供通过对应使用条件与执行证据门槛的数据集。
        </WorkspaceNotice>
      ) : !options.length ? (
        <WorkspaceNotice title="尚未登记可用执行数据，暂不能创建回测">
          可先预览本地已封存行情；缺少封存数据时仍须满足前置条件，不使用示例行情兜底。
        </WorkspaceNotice>
      ) : (
        <div className="bt-create">
          <div className="sw-form-grid">
            <label className="sw-field">
              回测数据集
              <select
                value={dataset?.id ?? ''}
                disabled={pending}
                onChange={(event) => {
                  setDatasetId(event.target.value);
                  setAcceptedConfig(null);
                }}
              >
                {!dataset && (
                  <option value="" disabled>
                    原数据集暂不可读取，请重新选择
                  </option>
                )}
                {options.map((item) => (
                  <option value={item.id} key={item.id}>
                    {item.label} · {item.data_mode === 'fixture' ? '合成夹具' : '历史数据'}
                  </option>
                ))}
              </select>
            </label>
            <label className="sw-field">
              回测初始资金
              <input
                aria-label="回测初始资金"
                inputMode="decimal"
                value={cash}
                disabled={pending}
                onChange={(event) => {
                  setCash(event.target.value);
                  setAcceptedConfig(null);
                }}
              />
              <small>实验配置，不是真实账户资金；{dataset?.currency}，最多两位小数。</small>
            </label>
          </div>
          {dataset && (
            <p className="sw-note">
              固定完整区间 {stamp(dataset.start_at)} — {stamp(dataset.end_at)} ·{' '}
              {dataset.availability_policy === 'strict'
                ? '严格信息时点'
                : '收盘后可用性假设 · 受限研究'}
            </p>
          )}
          {dataset?.data_mode === 'fixture' && (
            <div className="bt-boundary">
              <FlaskConical size={16} />
              <span>
                <strong>合成夹具回测 · 非真实收益</strong>这是独立测试执行数据，不用于投资判断。
              </span>
            </div>
          )}
          {dataset?.data_mode === 'real' && (
            <RealResearchBoundary
              assumed={dataset.availability_policy === 'assume_after_close'}
              limited={dataset.availability_policy === 'assume_after_close'}
            />
          )}
          {dataset && <CostSummary rules={dataset.rules} />}
          {dataset && (
            <details className="bt-records">
              <summary>查看本次回测的执行假设</summary>
              <ReadonlyFields
                fields={[
                  ['冻结数据集', <code>{dataset.id}</code>],
                  ['品种 / 币种', `${dataset.instrument_id} / ${dataset.currency}`],
                  [
                    '买入 / 卖出费率',
                    `${dataset.rules.buy_fee_rate} / ${dataset.rules.sell_fee_rate}`,
                  ],
                  [
                    '最低费用 / 滑点',
                    `${dataset.rules.minimum_fee} ${dataset.currency} / ${dataset.rules.slippage_bps} bps`,
                  ],
                  [
                    '买入 / 卖出税率',
                    `${dataset.rules.buy_tax_rate} / ${dataset.rules.sell_tax_rate}`,
                  ],
                  ['手数 / 报价步长', `${dataset.rules.lot_size} / ${dataset.rules.tick_size}`],
                  ['单笔申报上限', dataset.rules.max_order_quantity ?? '未指定'],
                  [
                    '参与率 / 现金缓冲',
                    `${dataset.rules.participation} / ${dataset.rules.cash_buffer}`,
                  ],
                  ['货币舍入步长', `${dataset.rules.money_quantum} ${dataset.currency}`],
                  ['订单截止', `开盘前 ${dataset.rules.cutoff_minutes} 分钟；下一可执行开盘成交`],
                  [
                    '收盘后决策延迟',
                    `数据集 ${dataset.decision_delay_minutes} 分钟 / 发布版本 ${release.config.timing.delay_minutes} 分钟`,
                  ],
                  [
                    '公司行动覆盖',
                    `${dataset.corporate_action_coverage.complete ? '覆盖完整' : '覆盖不完整'} · ${stamp(dataset.corporate_action_coverage.starts_at)} — ${stamp(dataset.corporate_action_coverage.ends_at)}`,
                  ],
                  ['公司行动证据', <code>{dataset.corporate_action_coverage.evidence_hash}</code>],
                ]}
              />
              <h4>数据依据与接收记录</h4>
              <DatasetEvidence basis={dataset.basis} />
              <p className="sw-note">
                以上均为所选数据集的冻结规则，不推断其他市场费用；期末不强制清仓，分红不自动再投资。更改数据集、版本或初始资金须重新确认。
              </p>
            </details>
          )}
          {dataset && !timingMatches && (
            <WorkspaceNotice title="执行时点不一致，不能创建回测">
              当前发布版本收盘后 {release.config.timing.delay_minutes} 分钟决策，此数据集要求{' '}
              {dataset.decision_delay_minutes}{' '}
              分钟。请选择匹配数据集，或复制/新建草稿、调整延迟后校验并发布新版本；不会修改旧发布版本，也不会自动开启观察或模拟。
            </WorkspaceNotice>
          )}
          <label className="bt-accept">
            <input
              type="checkbox"
              checked={accepted}
              onChange={(event) =>
                setAcceptedConfig(event.target.checked ? configFingerprint : null)
              }
              disabled={pending}
            />
            我理解这是历史回测，不是前瞻模拟或真实交易。
          </label>
          <div className="sw-action-row">
            <Button
              disabled={
                pending ||
                !dataset ||
                !accepted ||
                !validCash ||
                !timingMatches ||
                differentUnconfirmedCreate
              }
              onClick={() => void create()}
            >
              <FlaskConical size={14} />
              创建历史回测
            </Button>
            <small>冻结版本 v{release.version}、数据和运行环境；由后台 Worker 执行。</small>
          </div>
        </div>
      )}
      {error !== null && (
        <div className="sw-subsection">
          <WorkspaceNotice title="回测操作未完成" error>
            {backtestError(error)}
          </WorkspaceNotice>
        </div>
      )}
      {unconfirmedCreate && !pending && (
        <p className="sw-note" role="status">
          原创建请求结果尚未确认；保留原版本、数据集与初始资金后重试，沿用原请求标识。
          取消其他任务不会确认这次创建；暂不打开报告直链。
        </p>
      )}
      <div className="sw-subsection">
        <div className="bt-run-heading">
          <h3>历史回测任务</h3>
          <Button
            variant="ghost"
            size="small"
            disabled={runs.isFetching}
            onClick={() => void runs.refetch()}
          >
            <RefreshCw size={13} />
            刷新回测记录
          </Button>
        </div>
        {runs.isError ? (
          <WorkspaceNotice title="回测任务读取失败" error retry={() => void runs.refetch()}>
            {backtestError(runs.error)}
          </WorkspaceNotice>
        ) : runs.isPending ? (
          <WorkspaceNotice title="正在读取回测任务" pending>
            任务保存在后台，关闭页面不会伪造完成状态。
          </WorkspaceNotice>
        ) : !runs.data.items.length ? (
          <p className="sw-note">此版本还没有历史回测任务。</p>
        ) : (
          <ul className="bt-runs">
            {runs.data.items.map((run) => (
              <li key={run.id}>
                <div>
                  <strong>{STATUS[run.status]}</strong>
                  <span className="badge badge-neutral">
                    {run.data_mode === 'fixture'
                      ? '合成夹具'
                      : options.some(
                            (item) =>
                              item.id === run.dataset_id &&
                              item.data_mode === 'real' &&
                              item.availability_policy === 'assume_after_close',
                          )
                        ? '真实价格 · 受限历史研究'
                        : '真实价格 · 历史回测'}
                  </span>
                  <p>
                    {backtestDay(run.start_at)} — {backtestDay(run.end_at)} ·{' '}
                    {numeric(run.initial_cash)} {run.currency}
                  </p>
                  <small>
                    {stamp(run.created_at)} · 尝试 {run.attempt}
                    {run.reason_code ? ` · ${run.reason_code}` : ''}
                  </small>
                </div>
                <div className="bt-run-actions">
                  {run.report_id && (
                    <Button
                      variant="link"
                      size="small"
                      aria-pressed={
                        selectedReport?.runId === run.id &&
                        selectedReport.reportId === run.report_id
                      }
                      onClick={() => setSelectedReport({ runId: run.id, reportId: run.report_id! })}
                    >
                      查看回测报告
                    </Button>
                  )}
                  {active(run) && (
                    <Button
                      variant="ghost"
                      size="small"
                      disabled={pending}
                      onClick={() => void cancel(run.id)}
                    >
                      <Square size={12} />
                      取消回测
                    </Button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
        {runs.data?.items.length === limit && limit < 100 && (
          <Button variant="link" size="small" onClick={() => setLimit(limit + 20)}>
            再读取 20 条回测任务
          </Button>
        )}
        {limit === 100 && (
          <p className="sw-note">当前显示最近 100 条任务，报告本身不会因列表窗口被删除。</p>
        )}
      </div>
      {selectedReport && (
        <FixedBacktestReport
          key={`${release.id}:${release.config_hash}:${release.code_hash}:${selectedReport.runId}:${selectedReport.reportId}`}
          release={release}
          target={selectedReport}
          onClose={() => setSelectedReport(null)}
          workspace
          canOpenLink={canOpenReport && !pending && !mutation.isError && unconfirmedCreate === null}
        />
      )}
    </>
  );
}

export function BacktestPanel({
  releases,
  canOpenReport = true,
}: {
  releases: Release[];
  canOpenReport?: boolean;
}) {
  const [selection, setSelection] = useState('');
  const release =
    releases.find((item) => item.id === selection) ??
    releases.find((item) => !item.archived) ??
    releases[0];
  return (
    <WorkspaceSection
      title="历史回测"
      description="独立历史时钟，冻结发布版本、执行数据与环境。历史报告不属于前瞻模拟账户业绩。"
    >
      {!release ? (
        <WorkspaceNotice title="发布版本后再创建历史实验">
          回测只使用不可变发布版本，不读取你正在修改的草稿。
        </WorkspaceNotice>
      ) : (
        <>
          <label className="sw-field bt-release-field">
            回测发布版本
            <select value={release.id} onChange={(event) => setSelection(event.target.value)}>
              {releases.map((item) => (
                <option value={item.id} key={item.id}>
                  v{item.version} · {item.config.name}
                  {item.archived ? '（已归档）' : ''}
                </option>
              ))}
            </select>
          </label>
          <ReleaseBacktests
            key={`${release.id}:${release.config_hash}:${release.code_hash}:${release.config.instrument_ids[0]}`}
            release={release}
            canOpenReport={canOpenReport}
          />
        </>
      )}
    </WorkspaceSection>
  );
}
