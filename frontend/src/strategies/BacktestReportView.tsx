import {
  lazy,
  Suspense,
  useEffect,
  useRef,
  useState,
  type ComponentProps,
  type ReactNode,
} from 'react';
import { ChevronDown, Download, FlaskConical, Info } from 'lucide-react';
import { Button } from '../components/ui/button';
import {
  getHostJournalRegistration,
  type HostJournalRegistration,
} from '../platform/host-journal-export-registration';
import { HostJournalExportNotice } from '../platform/HostJournalExportNotice';
import { WorkspaceNotice, ReadonlyFields } from './WorkspaceParts';
import {
  backtestError,
  type BacktestReport,
  type Dataset,
  type DatasetBasis,
} from './backtest-api';
import { backtestDay, backtestTime as stamp } from './backtest-format';
import { backtestNumeric as numeric, backtestPercent as percent } from './backtest-report-format';
import {
  emptyReportReading,
  readReportReading,
  reportCountPreference,
  reportReadingKey,
  reportVisibleCount,
  saveReportReading,
  type ReportDetailKey,
  type ReportReadingIdentity,
  type ReportRowKey,
} from './strategy-report-reading';
import './backtest.css';

const BacktestChart = lazy(() => import('./BacktestChart'));
type ExportFormat = 'json' | 'csv';
type ReportExportProps = {
  requestExport?: (format: ExportFormat, signal: AbortSignal) => Promise<Blob>;
  exportErrorMessage?: (error: unknown) => string;
  exportNotice?: string;
};

function ReportExportControls({
  report,
  dataset,
  requestExport,
  exportErrorMessage,
  exportNotice,
}: { report: BacktestReport; dataset?: Dataset } & ReportExportProps) {
  const [pending, setPending] = useState<ExportFormat | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [registration, setRegistration] = useState<HostJournalRegistration | null>(null);
  const mounted = useRef(false);
  const active = useRef<{ controller: AbortController } | null>(null);
  const urls = useRef(new Map<string, ReturnType<typeof setTimeout> | undefined>());
  const allowed = requestExport !== undefined;
  const releaseUrl = (url: string) => {
    const timer = urls.current.get(url);
    clearTimeout(timer);
    if (urls.current.delete(url)) URL.revokeObjectURL(url);
  };
  useEffect(() => {
    mounted.current = true;
    const cancel = () => {
      active.current?.controller.abort();
      active.current = null;
      for (const [url, timer] of urls.current) {
        clearTimeout(timer);
        URL.revokeObjectURL(url);
      }
      urls.current.clear();
    };
    const hidden = () => {
      if (!document.hidden) return;
      cancel();
      setPending(null);
      setError(null);
      setRegistration(null);
    };
    document.addEventListener('visibilitychange', hidden);
    return () => {
      mounted.current = false;
      document.removeEventListener('visibilitychange', hidden);
      cancel();
    };
  }, []);
  const download = async (format: ExportFormat) => {
    if (!allowed || active.current || !mounted.current || document.hidden) return;
    const lease = { controller: new AbortController() };
    active.current = lease;
    setPending(format);
    setError(null);
    setRegistration(null);
    const current = () =>
      mounted.current &&
      active.current === lease &&
      !lease.controller.signal.aborted &&
      !document.hidden;
    let url: string | undefined;
    try {
      if (!requestExport) return;
      const blob = await requestExport(format, lease.controller.signal);
      if (!current()) return;
      setRegistration(getHostJournalRegistration(blob));
      url = URL.createObjectURL(blob);
      urls.current.set(url, undefined);
      const link = document.createElement('a');
      try {
        link.href = url;
        link.download = `backtest-${report.id}.${format}`;
        document.body.append(link);
        if (current()) link.click();
      } finally {
        link.remove();
      }
      const created = url;
      urls.current.set(
        created,
        setTimeout(() => releaseUrl(created), 1000),
      );
    } catch (caught) {
      if (url !== undefined) releaseUrl(url);
      if (current()) {
        let message = '本次导出未完成，请重新点击核验；未生成替代文件。';
        try {
          message = exportErrorMessage ? exportErrorMessage(caught) : backtestError(caught);
        } catch {
          // A formatter failure must not render an arbitrary exception body.
        }
        setError(message);
      }
    } finally {
      if (current()) {
        active.current = null;
        setPending(null);
      }
    }
  };
  return (
    <>
      <div className="sw-action-row bt-report-export" aria-busy={pending !== null}>
        <Button
          variant="outline"
          size="small"
          disabled={!allowed || pending !== null}
          onClick={() => void download('json')}
        >
          <Download size={13} />
          {pending === 'json'
            ? requestExport
              ? '正在核验并下载 JSON'
              : '正在导出 JSON'
            : '导出衍生报告 JSON'}
        </Button>
        <Button
          variant="outline"
          size="small"
          disabled={!allowed || pending !== null}
          onClick={() => void download('csv')}
        >
          {pending === 'csv'
            ? requestExport
              ? '正在核验并下载 CSV'
              : '正在导出 CSV'
            : '导出净值 CSV'}
        </Button>
        <small>
          {requestExport
            ? (exportNotice ?? '点击后核验本次许可并下载；每次重新核验，不预先认定已获允许。')
            : dataset?.derived_export_allowed
              ? '当前展示未绑定可核验的发布版本与报告，不能准备下载。'
              : '该数据集的衍生导出权限尚未确认。'}
        </small>
      </div>
      {pending !== null && (
        <p className="sw-note" role="status">
          {requestExport ? '正在核验本次导出许可' : '正在导出'} · {pending.toUpperCase()}
        </p>
      )}
      {error !== null && (
        <WorkspaceNotice title="导出未完成" error>
          {error}
        </WorkspaceNotice>
      )}
      <HostJournalExportNotice registration={registration} />
    </>
  );
}

export function RealResearchBoundary({ assumed, limited }: { assumed: boolean; limited: boolean }) {
  return (
    <div className="bt-boundary bt-real-boundary">
      <Info size={16} aria-hidden="true" />
      <span>
        <strong>{limited ? '真实价格 · 受限历史研究' : '真实价格 · 历史回测'}</strong>
        真实价格不证明历史决策时点已知，实际接收时间不能回填为历史可用时间。
        {assumed && '本实验采用收盘后可用性假设。'}
        仅用于历史研究，不授予正式预测或前瞻模拟权限，也不是真实交易。
      </span>
    </div>
  );
}
export function CostSummary({ rules }: { rules: Record<string, string | number | null> }) {
  const knownDecimal = (value: unknown): value is string =>
    typeof value === 'string' && /^-?\d+(?:\.\d+)?$/.test(value) && Number.isFinite(Number(value));
  const ratio = (key: string) => {
    const value = rules[key];
    return knownDecimal(value)
      ? new Intl.NumberFormat('zh-CN', {
          style: 'percent',
          maximumFractionDigits: 4,
        }).format(Number(value))
      : '—';
  };
  const slippage = rules.slippage_bps;
  return (
    <dl className="bt-cost-summary" aria-label="冻结成本摘要">
      <div>
        <dt>买 / 卖费率</dt>
        <dd>{`${ratio('buy_fee_rate')} / ${ratio('sell_fee_rate')}`}</dd>
      </div>
      <div>
        <dt>滑点</dt>
        <dd>{knownDecimal(slippage) ? `${numeric(slippage)} bps` : '—'}</dd>
      </div>
      <div>
        <dt>参与率上限</dt>
        <dd>{ratio('participation')}</dd>
      </div>
    </dl>
  );
}
export function DatasetEvidence({ basis }: { basis?: DatasetBasis | null }) {
  if (!basis)
    return (
      <p className="sw-note">
        此记录未保存完整数据依据；来源、实际接收范围与源发布时间情况未知，不从当前目录补造。
      </p>
    );
  return (
    <>
      <ReadonlyFields
        fields={[
          ['冻结数据集名称', basis.label],
          ['价格口径', '未复权价格'],
          ['报价输入条数', `${basis.bar_count} 条；不提供原始 OHLC`],
          [
            '实际接收范围（UTC）',
            basis.captured_from && basis.captured_through ? (
              <span className="bt-receipt-range">
                <time dateTime={basis.captured_from}>{basis.captured_from}</time>
                <span> — </span>
                <time dateTime={basis.captured_through}>{basis.captured_through}</time>
              </span>
            ) : (
              '无报价输入；没有实际接收时间'
            ),
          ],
          ['未知源发布时间', `${basis.unknown_publication_count} / ${basis.bar_count} 条`],
          ['执行价格模型', '日线开盘价仅是假设执行代理，不是逐笔成交证明'],
        ]}
      />
      <h4>公开来源与审核引用</h4>
      {basis.source_refs.length ? (
        <ul className="bt-source-refs">
          {basis.source_refs.map((ref, index) => (
            <li key={`${ref}:${index}`}>
              {ref.startsWith('https://') ? (
                <a href={ref} target="_blank" rel="noopener noreferrer">
                  {ref}
                </a>
              ) : (
                <span>{ref}</span>
              )}
            </li>
          ))}
        </ul>
      ) : (
        <p className="sw-note">此记录未提供公开来源引用。</p>
      )}
    </>
  );
}
function Rows<T>({
  title,
  columns,
  rows,
  values,
  detail,
  initialCount,
  onCountChange,
}: {
  title: string;
  columns: string[];
  rows: T[];
  values: (row: T) => ReactNode[];
  detail?: Pick<ComponentProps<'details'>, 'open' | 'onToggle'>;
  initialCount?: number;
  onCountChange?: (count: number) => void;
}) {
  const [count, setCount] = useState(() =>
    initialCount === undefined ? 20 : reportVisibleCount(initialCount, rows.length),
  );
  return (
    <details className="bt-records" {...detail}>
      <summary>
        {title} <span>{rows.length} 条</span>
      </summary>
      {rows.length ? (
        <>
          <div className="bt-table-wrap">
            <table aria-label={title}>
              <thead>
                <tr>
                  {columns.map((column) => (
                    <th key={column}>{column}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.slice(0, count).map((row, index) => (
                  <tr key={index}>
                    {values(row).map((value, column) => (
                      <td key={column}>{value}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {rows.length > count && (
            <Button
              variant="link"
              size="small"
              onClick={() => {
                const next = count + 20;
                setCount(next);
                onCountChange?.(next);
              }}
            >
              <ChevronDown size={13} />
              再展开 20 条{title}
            </Button>
          )}
        </>
      ) : (
        <p className="sw-note">本报告没有{title}；不代表运行失败。</p>
      )}
    </details>
  );
}

export function BacktestReportView({
  report,
  dataset,
  rememberDetails = false,
  requestExport,
  exportErrorMessage,
  exportNotice,
}: {
  report: BacktestReport;
  dataset?: Dataset;
  rememberDetails?: boolean;
} & ReportExportProps) {
  const identity: ReportReadingIdentity = {
    scope: report.data_mode,
    instrumentId: report.result.manifest.input.instrument_id,
    releaseId: report.release_id,
    reportHash: report.id,
  };
  return (
    <ReportBody
      key={rememberDetails ? (reportReadingKey(identity) ?? `unpersisted:${report.id}`) : 'default'}
      report={report}
      dataset={dataset}
      rememberDetails={rememberDetails}
      readingIdentity={identity}
      requestExport={requestExport}
      exportErrorMessage={exportErrorMessage}
      exportNotice={exportNotice}
    />
  );
}
function ReportBody({
  report,
  dataset,
  rememberDetails,
  readingIdentity,
  requestExport,
  exportErrorMessage,
  exportNotice,
}: {
  report: BacktestReport;
  dataset?: Dataset;
  rememberDetails: boolean;
  readingIdentity: ReportReadingIdentity;
} & ReportExportProps) {
  const [reading, setReading] = useState(() =>
    rememberDetails ? readReportReading(readingIdentity) : emptyReportReading(),
  );
  const currentReading = useRef(reading);
  const detail = (key: ReportDetailKey): Pick<ComponentProps<'details'>, 'open' | 'onToggle'> =>
    rememberDetails
      ? {
          open: reading.details[key],
          onToggle: (event) => {
            if (event.target !== event.currentTarget) return;
            const open = event.currentTarget.open;
            const previous = currentReading.current;
            if (previous.details[key] === open) return;
            const next = { ...previous, details: { ...previous.details, [key]: open } };
            currentReading.current = next;
            saveReportReading(readingIdentity, next);
            setReading(next);
          },
        }
      : {};
  const rowReading = (key: ReportRowKey) =>
    rememberDetails
      ? {
          detail: detail(key),
          initialCount: reading.counts[key],
          onCountChange: (count: number) => {
            const previous = currentReading.current;
            const next = {
              ...previous,
              counts: { ...previous.counts, [key]: reportCountPreference(count) },
            };
            currentReading.current = next;
            saveReportReading(readingIdentity, next);
            setReading(next);
          },
        }
      : {};
  const { result } = report;
  const input = result.manifest.input;
  const assumed = input.availability_policy === 'assume_after_close';
  const limited = assumed || result.research_quality === 'limited';
  const metadata: [string, ReactNode][] = [
    [
      '报告性质',
      report.data_mode === 'fixture'
        ? '合成夹具 · 历史研究，不是真实交易'
        : limited
          ? '真实价格 · 受限历史研究，不是前瞻模拟'
          : '真实价格 · 历史回测，不是前瞻模拟',
    ],
    ['固定区间', `${stamp(input.start_at)} — ${stamp(input.end_at)}`],
    ['品种 / 币种', `${input.instrument_id} / ${input.currency}`],
    ['初始资金', `${numeric(input.initial_cash)} ${input.currency}`],
    [
      '数据可用性',
      input.availability_policy === 'strict'
        ? '按已知可用时点执行'
        : '历史可用性采用收盘后假设；受限研究',
    ],
    ['报价输入摘要', `${input.bars_summary.count} 条；原始 OHLC 不在浏览器报告或下载中提供`],
    ['报告 ID', <code>{report.id}</code>],
    ['策略发布版本', <code>{report.release_id}</code>],
    ['数据集版本', <code>{report.dataset_id}</code>],
    ['输入哈希', <code>{result.input_hash}</code>],
  ];
  return (
    <section className="bt-report" aria-label="历史回测报告">
      <div className="bt-report-heading">
        <div>
          <h3>历史回测报告</h3>
          <p>
            {backtestDay(input.start_at)} — {backtestDay(input.end_at)} · 固定完整区间（UTC） ·{' '}
            {input.currency}
          </p>
        </div>
        <span className="badge badge-neutral">
          {result.status === 'completed'
            ? '历史报告'
            : result.status === 'incomplete'
              ? '估值不完整'
              : '已取消'}
        </span>
      </div>
      {report.data_mode === 'fixture' && (
        <div className="bt-boundary">
          <FlaskConical size={16} />
          <span>
            <strong>合成夹具回测 · 非真实收益</strong>
            此结果仅验证历史时钟与核算链路，不对应真实市场表现。
          </span>
        </div>
      )}
      {report.data_mode === 'real' && <RealResearchBoundary assumed={assumed} limited={limited} />}
      {(result.research_quality === 'limited' || result.status !== 'completed') && (
        <WorkspaceNotice title="研究结果有限制">
          历史信息可用性、样本或估值覆盖存在限制；缺失数据不会填零，也不能把本报告用于正式前瞻决策。
        </WorkspaceNotice>
      )}
      <dl className="bt-metrics">
        <div>
          <dt>策略区间收益</dt>
          <dd>{percent(result.strategy_metrics.interval_return)}</dd>
          <small>净值 {numeric(result.strategy_metrics.nav, 4)}</small>
        </div>
        <div>
          <dt>独立基准区间收益</dt>
          <dd>{percent(result.benchmark_metrics.interval_return)}</dd>
          <small>买入持有 · 含自身成本</small>
        </div>
        <div>
          <dt>策略最大回撤</dt>
          <dd>{percent(result.strategy_metrics.maximum_drawdown)}</dd>
          <small>同一报告区间</small>
        </div>
        <div>
          <dt>策略费用合计</dt>
          <dd>{numeric(result.strategy_metrics.fees)}</dd>
          <small>
            {input.currency} · {result.strategy_metrics.fill_count} 笔成交
          </small>
        </div>
      </dl>
      <div className="bt-curve-heading">
        <strong>净值对照</strong>
        <span>
          <i />
          策略 <i className="bt-benchmark" />
          独立基准
        </span>
      </div>
      {result.series.length ? (
        <Suspense
          fallback={
            <WorkspaceNotice title="正在载入净值图" pending>
              图表与摘要来自同一固定报告。
            </WorkspaceNotice>
          }
        >
          <BacktestChart series={result.series} reportId={report.id} />
        </Suspense>
      ) : (
        <WorkspaceNotice title="此报告没有可绘制净值">
          不会插入随机数据或连接未知估值。
        </WorkspaceNotice>
      )}
      <p className="sw-note">
        净值与摘要引用同一报告、同一完整起止区间。缺失点断开显示；不与前瞻账户净值拼接。
      </p>
      <CostSummary rules={input.rules} />
      <details className="bt-records" {...detail('manifest')}>
        <summary>数据、成本与可复现清单</summary>
        <ReadonlyFields fields={metadata} />
        <h4>冻结数据依据与接收记录</h4>
        <DatasetEvidence basis={report.dataset_basis} />
        <h4>冻结执行规则</h4>
        <ReadonlyFields
          fields={[
            ['买入 / 卖出费率', `${input.rules.buy_fee_rate} / ${input.rules.sell_fee_rate}`],
            [
              '最低费用 / 滑点',
              `${input.rules.minimum_fee} ${input.currency} / ${input.rules.slippage_bps} bps`,
            ],
            ['买入 / 卖出税率', `${input.rules.buy_tax_rate} / ${input.rules.sell_tax_rate}`],
            ['手数 / 报价步长', `${input.rules.lot_size} / ${input.rules.tick_size}`],
            ['单笔申报上限', input.rules.max_order_quantity ?? '未指定'],
            ['参与率 / 现金缓冲', `${input.rules.participation} / ${input.rules.cash_buffer}`],
            ['固定订单截止', `开盘前 ${input.rules.cutoff_minutes} 分钟；下一可执行开盘成交`],
          ]}
        />
        <p className="sw-note">
          固定假设来自此数据集，不宣称适用于其他市场；期末不强制清仓，分红不自动再投资。
        </p>
        {result.warnings.length > 0 && (
          <p className="sw-note">报告限制代码：{result.warnings.join('、')}</p>
        )}
        <details {...detail('environment')}>
          <summary>展开冻结运行环境</summary>
          <pre>{JSON.stringify(report.environment, null, 2)}</pre>
        </details>
      </details>
      <Rows
        {...rowReading('strategyTrades')}
        title="策略成交与成本"
        columns={['假定成交时点', '确认时点', '方向', '数量', '价格', '佣金', '税费']}
        rows={result.strategy_trades}
        values={(row) => [
          stamp(row.assumed_executed_at),
          stamp(row.confirmed_at),
          row.side === 'buy' ? '买入' : '卖出',
          numeric(row.quantity, 0),
          numeric(row.price, 4),
          numeric(row.commission),
          numeric(row.tax),
        ]}
      />
      <Rows
        {...rowReading('strategyPositions')}
        title="期末策略持仓"
        columns={['品种', '数量', '总成本', '平均成本']}
        rows={result.strategy_positions}
        values={(row) => [
          row.instrument_id,
          numeric(row.quantity, 0),
          numeric(row.total_cost),
          numeric(row.average_cost, 4),
        ]}
      />
      <Rows
        {...rowReading('strategyEvents')}
        title="策略记账事件"
        columns={['生效时点', '记账时点', '事件', '现金变动', '数量变动', '佣金', '税费']}
        rows={result.strategy_account.events}
        values={(row) => [
          stamp(row.effective_at),
          stamp(row.booked_at),
          row.kind,
          numeric(row.cash),
          numeric(row.quantity, 0),
          numeric(row.commission),
          numeric(row.tax),
        ]}
      />
      <Rows
        {...rowReading('benchmarkTrades')}
        title="基准成交与成本"
        columns={['假定成交时点', '方向', '数量', '价格', '佣金', '税费']}
        rows={result.benchmark_trades}
        values={(row) => [
          stamp(row.assumed_executed_at),
          row.side === 'buy' ? '买入' : '卖出',
          numeric(row.quantity, 0),
          numeric(row.price, 4),
          numeric(row.commission),
          numeric(row.tax),
        ]}
      />
      <ReportExportControls
        key={reportReadingKey(readingIdentity) ?? report.id}
        report={report}
        dataset={dataset}
        requestExport={requestExport}
        exportErrorMessage={exportErrorMessage}
        exportNotice={exportNotice}
      />
    </section>
  );
}
