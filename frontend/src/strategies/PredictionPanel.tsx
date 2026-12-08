import { restorePreviewMode } from '../platform/restore-preview-mode';
import { useState } from 'react';
import { useInfiniteQuery } from '@tanstack/react-query';
import { ChevronDown, Download, FlaskConical, RefreshCw, ShieldAlert } from 'lucide-react';
import { Button } from '../components/ui/button';
import { HostJournalExportNotice } from '../platform/HostJournalExportNotice';
import {
  getHostJournalRegistration,
  type HostJournalRegistration,
} from '../platform/host-journal-export-registration';
import { useExportReader } from '../platform/use-export-reader';
import { StrategyApiError, type Release } from './api';
import { backtestTime as stamp } from './backtest-format';
import { PredictionTargetSummary } from './PredictionTargetFields';
import { PredictionInputPreview } from './PredictionInputPreview';
import { ReadonlyFields, WorkspaceNotice, WorkspaceSection } from './WorkspaceParts';
import {
  exportPrediction,
  getEvaluationPage,
  getPredictionPage,
  predictionError,
  type PredictionEvaluation,
  type PredictionIssuance,
  type PredictionRow,
  type PredictionScope,
  type PredictionSourceRef,
} from './prediction-api';
import './prediction.css';

const direction = { bullish: '偏多', bearish: '偏空', neutral: '中性' };
const status = {
  pending: '尚未成熟',
  awaiting_evaluation: '到期待评估',
  evaluated: '已评估',
  missing: '缺失数据',
  anomalous: '数据异常',
};
const ratio = (value: string | null) =>
  value === null
    ? '—'
    : `${new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(Number(value) * 100)}%`;
const resultText = (value: PredictionEvaluation | null) =>
  value?.hit === true ? '命中' : value?.hit === false ? '未命中' : '未计分';
function issuanceReason(value: PredictionIssuance): string {
  const reasons: Record<string, string> = {
    RESEARCH_DISABLED: '该品种仅开放行情，不允许新的预测发行；已有记录与到期评价仍保留。',
    PREDICTION_TARGET_REQUIRED: '此版本尚未配置明确预测目标。',
    REAL_PREDICTION_NOT_APPROVED: '真实来源尚未取得独立正式预测许可，日线或受限回测许可不能替代。',
    STRATEGY_NOT_RUNNING: '此版本没有运行意图，未确认新的正式预测发行资格。',
  };
  return (
    reasons[value.reason_code] ??
    (value.status === 'blocked'
      ? '当前门禁阻止新的正式预测发行，已有记录与评价仍可读取。'
      : '本次读取未确认正式发行所需的窗口与封存输入，不表示已就绪。')
  );
}
function IssuanceSnapshot({ value }: { value: PredictionIssuance }) {
  return (
    <div className="pr-issuance" aria-label="当前发行门禁快照">
      <ShieldAlert size={15} aria-hidden="true" />
      <div>
        <p>
          <strong>{value.status === 'blocked' ? '新发行受限' : '发行资格未核验'}</strong>
          {issuanceReason(value)}
        </p>
        <details>
          <summary>发行门禁检查时点与原因</summary>
          <p>
            {stamp(value.checked_at)} · <code>{value.reason_code}</code>
          </p>
          <p>这是本次读取的门禁检查快照，独立于统计截止；不证明后台在线、已发行或已成交。</p>
        </details>
      </div>
    </div>
  );
}
function FocusedPredictionContext({
  release,
  scope,
  issuance,
}: {
  release: Release;
  scope: PredictionScope;
  issuance?: PredictionIssuance;
}) {
  const fixture = release.config.instrument_ids[0].startsWith('TEST:');
  return (
    <div className="pr-focused-context">
      <div className="pr-focused-identity">
        <strong>
          v{release.version} · {release.config.name}
          {release.archived ? ' · 已归档（只读）' : ''}
        </strong>
        <span>{release.config.instrument_ids[0]}</span>
        <span>
          {fixture
            ? 'TEST 合成记录 · 不代表真实市场运行'
            : scope === 'formal'
              ? '真实行情 · 正式预测范围'
              : '真实行情 · 历史补算范围'}
        </span>
        {issuance && (
          <span className="pr-focused-gate">
            <ShieldAlert size={14} aria-hidden="true" />
            {issuance.status === 'blocked' ? '新发行受限' : '发行资格未核验'}
          </span>
        )}
      </div>
      {scope === 'backfill' && (
        <p className="pr-focused-backfill">历史回填研究 · 不作为当时真实发出的判断</p>
      )}
      <details className="pr-details pr-context-details">
        <summary>版本、范围与发行门禁</summary>
        <p className="sw-note">
          精确读取提醒对应的发布版本与记录类型；仅查看已有记录，不修改草稿或发行预测。
        </p>
        <p className="sw-note">
          {fixture
            ? 'TEST 合成记录 · 不代表真实市场运行'
            : '真实记录范围 · 不代表已获新预测发行许可'}{' '}
          · {scope === 'formal' ? '正式预测' : '历史回填'}
        </p>
        <p className="sw-note">
          指定发布版本 <code>{release.id}</code>
          ；提醒所列预测不一定在首屏，可在同页继续读取。
        </p>
        <p className="sw-note">
          固定记录类型：{scope === 'formal' ? '正式预测' : '历史回填'}；不会混入另一类预测。
        </p>
        <p className="sw-note">
          {fixture
            ? '合成夹具预测 · 非真实市场结果；仅验证预测与评价链路，不计入真实正式预测业绩。'
            : scope === 'formal'
              ? '这里只读取本版本的正式记录；空列表不表示已获发行许可，是否发行以实际记录为准。'
              : '真实价格不等于当时已发出预测；补算保留实际生成时间，不计入正式前瞻业绩。'}
        </p>
        {scope === 'backfill' && (
          <p className="sw-note">历史回填研究 · 与正式预测严格分开，不作为当时真实发出的判断。</p>
        )}
        {issuance && <IssuanceSnapshot value={issuance} />}
      </details>
    </div>
  );
}
function safeSourceLink(value: string): string | null {
  try {
    const url = new URL(value);
    return url.protocol === 'https:' && !url.username && !url.password ? url.href : null;
  } catch {
    return null;
  }
}
function PredictionSources({ sources }: { sources: PredictionSourceRef[] }) {
  return (
    <div className="pr-sources" aria-label="预测来源审核引用">
      <p className="sw-note">
        来源审核与覆盖仅说明对应证据，不自动授予预测发行或导出许可；不展示原始行情。
      </p>
      {!sources.length ? (
        <p className="sw-note">来源审核信息尚未记录，不能据此确认来源许可。</p>
      ) : (
        <ul>
          {sources.map((source, index) => (
            <li key={`${source.role}:${source.source_id}:${source.evidence_hash}:${index}`}>
              <strong>
                {source.role === 'input' ? '发行输入' : '到期评价'} · {source.source_id}
              </strong>
              <p>
                审核 {stamp(source.reviewed_at)} · 覆盖 {source.covered_start} →{' '}
                {source.covered_end}
              </p>
              <code>{source.evidence_hash}</code>
              <ul>
                {source.evidence_refs.map((ref, referenceIndex) => {
                  const href = safeSourceLink(ref);
                  return (
                    <li key={`${referenceIndex}:${ref}`}>
                      {href ? (
                        <a href={href} target="_blank" rel="noopener noreferrer">
                          {ref}
                        </a>
                      ) : (
                        <span>{ref}</span>
                      )}
                    </li>
                  );
                })}
              </ul>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
function PredictionReview({ row }: { row: PredictionRow }) {
  const review = row.use_review;
  if (review === null) return <p className="sw-note">合成夹具：未绑定真实用途复核</p>;
  const payload = review.payload;
  return (
    <section className="pr-use-review" aria-label="本条用途复核">
      <h4>本条已冻结用途复核 · 个人本地方向研究</h4>
      <p>
        {payload.instrument_id} · {payload.calendar_year} 年 · {payload.documents.length}{' '}
        份官方原文回执
      </p>
      <p className="sw-note">
        仅限个人本地方向研究；不包含公开托管、再分发、衍生导出、商业使用、下单或模拟执行。
        此复核不是官方授权函，原文条款仍有适用歧义；下载另按当前服务许可核验。
      </p>
      <details className="pr-details">
        <summary>查看完整用途复核与原文回执</summary>
        <ReadonlyFields
          fields={[
            ['用途复核哈希', <code>{review.review_hash}</code>],
            ['复核契约', <code>{payload.contract}</code>],
            ['复核原始时点', <code>{payload.reviewed_at}</code>],
            ['本条生成原始时点', <code>{row.generated_at}</code>],
            ['来源标识', <code>{payload.source_id}</code>],
            ['来源证据哈希', <code>{payload.source_evidence_hash}</code>],
            ['复核品种 / 年份', `${payload.instrument_id} / ${payload.calendar_year}`],
            ['用途（原文）', <code>{payload.purpose}</code>],
            [
              '范围标志（原文）',
              <code>
                {Object.entries(payload.scope)
                  .map(([name, allowed]) => `${name}: ${String(allowed)}`)
                  .join(' · ')}
              </code>,
            ],
            ['官方授权函', payload.official_authorization_letter ? '有' : '无'],
            ['复核依据（原文）', payload.basis],
            ['剩余歧义（原文）', payload.remaining_ambiguity],
          ]}
        />
        <ol className="pr-review-documents" aria-label="用途复核原文回执">
          {payload.documents.map((document) => (
            <li key={document.name}>
              <strong>{document.name}</strong>
              <p>
                {document.method} · {document.byte_length} 字节
              </p>
              <a href={document.url} target="_blank" rel="noopener noreferrer">
                {document.url}
              </a>
              <p>
                原始接收时点 <code>{document.received_at}</code>
              </p>
              <p>
                SHA-256 <code>{document.sha256}</code>
              </p>
            </li>
          ))}
        </ol>
      </details>
    </section>
  );
}
function EvaluationHistory({
  row,
  context,
  readonlyReader,
}: {
  row: PredictionRow;
  context: string;
  readonlyReader?: string;
}) {
  const query = useInfiniteQuery({
    queryKey: readonlyReader
      ? [
          'release-focus-predictions',
          'evaluations',
          row.release_id,
          row.id,
          context,
          readonlyReader,
        ]
      : ['predictions', 'evaluations', row.release_id, row.id, context],
    initialPageParam: null as string | null,
    queryFn: ({ pageParam, signal }) =>
      getEvaluationPage(row.id, context, pageParam ?? undefined, signal),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    staleTime: Infinity,
    gcTime: readonlyReader ? 0 : undefined,
    retry: false,
  });
  if (query.isPending)
    return (
      <p className="sw-note" role="status">
        正在读取同一快照中的评估版本…
      </p>
    );
  const withdrawn =
    Boolean(readonlyReader) &&
    query.isError &&
    query.error instanceof StrategyApiError &&
    ([403, 404].includes(query.error.status) || query.error.code === 'INVALID_RESPONSE');
  if (query.isError && (!query.data || withdrawn))
    return (
      <WorkspaceNotice title="评估修订读取失败" error retry={() => void query.refetch()}>
        {predictionError(query.error)}
      </WorkspaceNotice>
    );
  const versions = Array.from(
    new Map(
      (query.data?.pages.flatMap((page) => page.items) ?? []).map((item) => [item.id, item]),
    ).values(),
  );
  return (
    <>
      <p className="sw-note">旧评估不可覆盖；修订保留原因与引用。以下均属于当前记录区快照。</p>
      <ol className="pr-evaluations">
        {versions.map((item) => (
          <li key={item.id}>
            <strong>
              评估 v{item.version} · {status[item.status]} · {resultText(item)}
            </strong>
            <p>
              {stamp(item.evaluated_at)} · 实际方向{' '}
              {item.actual_direction ? direction[item.actual_direction] : '—'} · 价格变化{' '}
              {ratio(item.realized_return)}
            </p>
            <p>
              {item.revision_reason ?? '首次评估，无修订原因。'}
              {item.reason_code ? ` · ${item.reason_code}` : ''}
            </p>
            {item.revises_id && (
              <p>
                修订自 <code>{item.revises_id}</code>
              </p>
            )}
          </li>
        ))}
      </ol>
      {!versions.length && <p className="sw-note">当前快照尚无评估版本；未成熟不等于预测失败。</p>}
      {query.isFetchNextPageError && (
        <WorkspaceNotice
          title="更多评估修订读取失败"
          error
          retry={() => void query.fetchNextPage()}
        >
          {predictionError(query.error)}
        </WorkspaceNotice>
      )}
      {query.hasNextPage && (
        <Button
          variant="link"
          size="small"
          disabled={query.isFetchingNextPage}
          onClick={() => void query.fetchNextPage()}
        >
          再读取 20 条评估修订
        </Button>
      )}
    </>
  );
}
function PredictionRecord({
  release,
  row,
  context,
  asOf,
  readonlyReader,
}: {
  release: Release;
  row: PredictionRow;
  context: string;
  asOf: string;
  readonlyReader?: string;
}) {
  const [showHistory, setShowHistory] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [registration, setRegistration] = useState<HostJournalRegistration | null>(null);
  const exportAllowed = !restorePreviewMode && row.export_permission?.allowed === true;
  const reader = useExportReader(
    JSON.stringify([
      release.id,
      release.config_hash,
      release.code_hash,
      context,
      asOf,
      row.id,
      row.release_id,
      row.instrument_id,
      row.config_hash,
      row.kind,
      row.data_mode,
      row.evaluation?.id,
      row.evaluation?.version,
    ]),
    exportAllowed,
    () => {
      setExporting(false);
      setError(null);
      setRegistration(null);
    },
  );
  const download = async (format: 'json' | 'csv') => {
    const lease = reader.begin();
    if (lease === null) return;
    setExporting(true);
    setError(null);
    setRegistration(null);
    let url: string | undefined;
    try {
      const blob = await exportPrediction(
        release,
        row,
        context,
        asOf,
        format,
        lease.controller.signal,
      );
      if (!reader.current(lease)) return;
      setRegistration(getHostJournalRegistration(blob));
      url = URL.createObjectURL(blob);
      reader.retain(url);
      const link = document.createElement('a');
      link.href = url;
      link.download = `prediction-${row.id}.${format}`;
      document.body.append(link);
      try {
        if (reader.current(lease)) link.click();
      } finally {
        link.remove();
      }
      reader.retire(url);
    } catch (caught) {
      if (url !== undefined) reader.revoke(url);
      if (reader.current(lease)) setError(caught);
    } finally {
      if (reader.finish(lease)) setExporting(false);
    }
  };
  return (
    <article className="pr-record" aria-label={`预测记录 ${row.id}`}>
      <div className="pr-record-heading">
        <div>
          <strong>{row.decision_date}</strong>
          <span className="badge badge-neutral">{direction[row.direction]}</span>
          <span className="badge badge-neutral">{status[row.status]}</span>
        </div>
        <small>
          {row.start_date} → {row.end_date} · {row.target.horizon_sessions} 个交易日
        </small>
      </div>
      <p className="pr-explanation">{row.explanation}</p>
      <dl className="pr-row-metrics">
        <div>
          <dt>评价结果</dt>
          <dd>{resultText(row.evaluation)}</dd>
        </div>
        <div>
          <dt>实际方向</dt>
          <dd>
            {row.evaluation?.actual_direction ? direction[row.evaluation.actual_direction] : '—'}
          </dd>
        </div>
        <div>
          <dt>实际价格变化</dt>
          <dd>{ratio(row.evaluation?.realized_return ?? null)}</dd>
        </div>
        <div>
          <dt>成熟时点（UTC）</dt>
          <dd>{stamp(row.matures_at)}</dd>
        </div>
      </dl>
      <details className="pr-details">
        <summary>展开解释、时点与来源</summary>
        <PredictionTargetSummary target={row.target} />
        <PredictionReview row={row} />
        <ReadonlyFields
          fields={[
            ['目标仓位 / 现金比例', `${row.target_weight} / ${row.cash_weight}`],
            ['基准收盘', stamp(row.start_close_at)],
            ['生成 / 记录时点', `${stamp(row.generated_at)} / ${stamp(row.recorded_at)}`],
            [
              '数据截至 / 信息可用',
              `${stamp(row.data_as_of)} / ${stamp(row.information_available_at)}`,
            ],
            ['有效至', stamp(row.valid_until)],
            [
              '行动不得早于',
              `${stamp(row.action_not_before)} · ${row.action_condition === 'next_legal_open_after_generation' ? '生成后下一合法开盘；不是成交承诺' : row.action_condition}`,
            ],
            ['预测标识', <code>{row.id}</code>],
            ['来源快照', <code>{row.snapshot_id}</code>],
            ['输入哈希', <code>{row.input_hash}</code>],
            ['发布配置', <code>{row.config_hash}</code>],
            ['交易日历', <code>{row.calendar_id}</code>],
            [
              '策略实现 / 评估实现',
              <code>
                {row.strategy_code_hash} / {row.evaluation_code_hash}
              </code>,
            ],
            ['预测契约', <code>{row.schema_code_hash}</code>],
          ]}
        />
        <PredictionSources sources={row.source_refs} />
        {row.limitations.length > 0 && (
          <ul className="pr-limitations">
            {row.limitations.map((item, index) => (
              <li key={index}>{item}</li>
            ))}
          </ul>
        )}
        {row.evaluation?.reason_code && (
          <p className="sw-note">评估原因：{row.evaluation.reason_code}</p>
        )}
        <details
          className="pr-details"
          onToggle={(event) => setShowHistory(event.currentTarget.open)}
        >
          <summary>查看评估修订记录</summary>
          {showHistory && (
            <EvaluationHistory row={row} context={context} readonlyReader={readonlyReader} />
          )}
        </details>
        <div className="sw-action-row">
          <Button
            variant="outline"
            size="small"
            disabled={exporting || !exportAllowed}
            onClick={() => void download('json')}
          >
            <Download size={13} />
            下载本条 JSON
          </Button>
          <Button
            variant="outline"
            size="small"
            disabled={exporting || !exportAllowed}
            onClick={() => void download('csv')}
          >
            下载本条 CSV
          </Button>
          <small>
            {restorePreviewMode
              ? '恢复副本中的报告仅供阅读，导出已关闭。'
              : exportAllowed
                ? '本次读取已确认衍生导出许可，下载时服务仍重新核验；保留模式、时点与限制。'
                : '当前来源尚未允许衍生记录导出，未生成下载文件；不会通过下载试探权限。'}
          </small>
        </div>
        {error !== null && (
          <WorkspaceNotice title="预测记录导出未完成" error>
            {predictionError(error)}
          </WorkspaceNotice>
        )}
        {exporting && (
          <p className="sw-note" role="status">
            正在核验并准备导出正文…
          </p>
        )}
        <HostJournalExportNotice registration={exportAllowed ? registration : null} />
      </details>
    </article>
  );
}
function PredictionRecords({
  release,
  scope,
  readonly = false,
  focused = false,
}: {
  release: Release;
  scope: PredictionScope;
  readonly?: boolean;
  focused?: boolean;
}) {
  const [reader] = useState(() => crypto.randomUUID());
  const [refresh, setRefresh] = useState(0);
  const query = useInfiniteQuery({
    queryKey: readonly
      ? [
          'release-focus-predictions',
          release.id,
          release.strategy_version_id,
          release.config.instrument_ids[0],
          release.config_hash,
          release.code_hash,
          scope,
          reader,
          refresh,
        ]
      : ['predictions', 'records', release.id, scope, refresh],
    initialPageParam: null as { context: string; cursor: string } | null,
    queryFn: ({ pageParam, signal }) =>
      getPredictionPage(release, scope, pageParam ?? undefined, signal),
    getNextPageParam: (page) =>
      page.next_cursor ? { context: page.context, cursor: page.next_cursor } : undefined,
    retry: false,
    staleTime: Infinity,
    gcTime: readonly ? 0 : undefined,
  });
  const hidden =
    query.isError &&
    query.error instanceof StrategyApiError &&
    ([403, 404].includes(query.error.status) || query.error.code === 'INVALID_RESPONSE');
  const first = hidden ? undefined : query.data?.pages[0];
  const rows = Array.from(
    new Map(
      (query.data?.pages.flatMap((page) => page.items) ?? []).map((item) => [item.id, item]),
    ).values(),
  );
  return (
    <div className={focused ? 'pr-focused' : undefined}>
      {focused && (
        <FocusedPredictionContext release={release} scope={scope} issuance={first?.issuance} />
      )}
      <div className="pr-snapshot-heading">
        <p className="sw-note">
          {first
            ? `统计快照 ${stamp(first.as_of)} · 不受当前展开条数影响`
            : '统计和明细将使用同一评价快照。'}
        </p>
        <Button
          variant="ghost"
          size="small"
          disabled={query.isPending}
          onClick={() => setRefresh((value) => value + 1)}
        >
          <RefreshCw size={13} />
          刷新整个预测记录区
        </Button>
      </div>
      {query.isPending ? (
        <WorkspaceNotice title="正在读取预测记录" pending>
          切换版本或记录类型时不保留另一组命中率与明细。
        </WorkspaceNotice>
      ) : query.isError && !first ? (
        <WorkspaceNotice title="预测记录读取失败" error retry={() => void query.refetch()}>
          {predictionError(query.error)}
        </WorkspaceNotice>
      ) : (
        first && (
          <>
            {!focused && first.data_mode === 'fixture' && (
              <div className="pr-boundary">
                <FlaskConical size={16} />
                <span>
                  <strong>合成夹具预测 · 非真实市场结果</strong>
                  仅验证预测与评价链路，不计入真实正式预测业绩。
                </span>
              </div>
            )}
            {!focused && first.data_mode === 'real' && (
              <div className="pr-boundary pr-boundary-real">
                <span>
                  <strong>
                    {scope === 'formal' ? '真实行情 · 正式预测范围' : '真实行情 · 历史补算范围'}
                  </strong>
                  {scope === 'formal'
                    ? '这里只读取本版本的正式记录；空列表不表示已获发行许可，是否发行以实际记录为准。'
                    : '真实价格不等于当时已发出预测；补算保留实际生成时间，不计入正式前瞻业绩。'}
                </span>
              </div>
            )}
            {!focused && scope === 'backfill' && (
              <p className="pr-scope-note">
                历史回填研究 · 与正式预测严格分开，不作为当时真实发出的判断。
              </p>
            )}
            {!focused && <IssuanceSnapshot value={first.issuance} />}
            {first.reason_code === 'PREDICTION_TARGET_REQUIRED' ? (
              <WorkspaceNotice title="此版本仅做趋势观察">
                没有明确预测目标，不计算或展示命中率。可复制版本为新草稿后配置目标。
              </WorkspaceNotice>
            ) : (
              <>
                <dl className="pr-summary" aria-label="完整预测快照统计">
                  <div>
                    <dt>总记录</dt>
                    <dd>{first.summary.total}</dd>
                  </div>
                  <div>
                    <dt>已成熟</dt>
                    <dd>{first.summary.matured}</dd>
                  </div>
                  <div>
                    <dt>有效可评估</dt>
                    <dd>{first.summary.valid}</dd>
                  </div>
                  <div>
                    <dt>不可评价</dt>
                    <dd>{first.summary.unassessable}</dd>
                  </div>
                  <div>
                    <dt>命中率</dt>
                    <dd>{ratio(first.summary.hit_rate)}</dd>
                    <small>
                      {first.summary.hits} / {first.summary.valid} 有效样本
                    </small>
                  </div>
                </dl>
                <p className="pr-counts">
                  尚未成熟 {first.summary.pending} · 到期待评估 {first.summary.awaiting_evaluation}{' '}
                  · 缺失 {first.summary.missing} · 异常 {first.summary.anomalous}
                </p>
                <p className="pr-sample-note">
                  {first.summary.decision_date_groups} 个决策日期组；
                  {first.summary.overlapping_horizons
                    ? '预测期限重叠，样本并非独立。'
                    : '日期分组不等同独立样本数量。'}
                  不自动推断统计显著性。
                  {first.summary.small_sample ? '有效样本不足 30，观察样本较少。' : ''}
                </p>
              </>
            )}
          </>
        )
      )}
      {first && first.reason_code !== 'PREDICTION_TARGET_REQUIRED' && (
        <>
          {!rows.length && (
            <WorkspaceNotice title="暂无此类预测记录">
              发布只冻结配置，不产生预测；尚未成熟、缺失和延迟不会被填成错误预测或零命中率。
            </WorkspaceNotice>
          )}
          <div className="pr-records">
            {rows.map((row) => (
              <PredictionRecord
                key={`${first.context}:${row.id}`}
                release={release}
                row={row}
                context={first.context}
                asOf={first.as_of}
                readonlyReader={readonly ? `${reader}:${refresh}` : undefined}
              />
            ))}
          </div>
          {query.isFetchNextPageError && (
            <WorkspaceNotice
              title="更多预测记录读取失败"
              error
              retry={() => void query.fetchNextPage()}
            >
              {predictionError(query.error)}
            </WorkspaceNotice>
          )}
          {query.hasNextPage && (
            <Button
              variant="link"
              size="small"
              disabled={query.isFetchingNextPage}
              onClick={() => void query.fetchNextPage()}
            >
              <ChevronDown size={14} />
              再读取 20 条预测记录
            </Button>
          )}
        </>
      )}
      {/* This single stable slot remains mounted through all record query transitions. */}
      {!readonly && <PredictionInputPreview release={release} />}
      {first && (
        <details className="pr-details">
          <summary>当前统计上下文</summary>
          <code>{first.context}</code>
          <p className="sw-note">
            分页、评估修订与下载绑定同一上下文；刷新后整组替换。命中率来自服务完整汇总，不由当前可见记录重算。
          </p>
        </details>
      )}
    </div>
  );
}
export function ReleasePredictions({
  release,
  fixedScope,
  readonly = false,
  focused = false,
}: {
  release: Release;
  fixedScope?: PredictionScope;
  readonly?: boolean;
  focused?: boolean;
}) {
  const [selection, setScope] = useState<PredictionScope>('formal');
  const scope = fixedScope ?? selection;
  if (!release.config.prediction_target)
    return (
      <>
        {focused && <FocusedPredictionContext release={release} scope={scope} />}
        <WorkspaceNotice title="此版本仅做趋势观察">
          未设置明确预测目标，不计命中率。可复制为新草稿后设置目标；旧发布版本与记录不会被改写。
        </WorkspaceNotice>
        {!readonly && <PredictionInputPreview release={release} />}
      </>
    );
  return (
    <>
      {fixedScope ? (
        focused ? null : (
          <p className="sw-note">
            固定记录类型：{fixedScope === 'formal' ? '正式预测' : '历史回填'}；不会混入另一类预测。
          </p>
        )
      ) : (
        <div className="pr-tabs" role="tablist" aria-label="预测记录类型">
          {(['formal', 'backfill'] as const).map((item) => (
            <button
              key={item}
              role="tab"
              aria-selected={scope === item}
              onClick={() => setScope(item)}
            >
              {item === 'formal' ? '正式预测' : '历史回填'}
            </button>
          ))}
        </div>
      )}
      <PredictionRecords
        key={`${release.id}:${scope}`}
        release={release}
        scope={scope}
        readonly={readonly}
        focused={focused}
      />
    </>
  );
}
/** Exact immutable release only. Record scopes remain independently paginated. */
export function ReadonlyReleasePredictions({ release }: { release: Release }) {
  return (
    <ReleasePredictions
      key={`${release.id}:${release.strategy_version_id}:${release.config.instrument_ids[0]}:${release.config_hash}:${release.code_hash}`}
      release={release}
      readonly
    />
  );
}
export function PredictionPanel({ releases }: { releases: Release[] }) {
  const [selection, setSelection] = useState('');
  const release =
    releases.find((item) => item.id === selection) ??
    releases.find((item) => !item.archived) ??
    releases[0];
  return (
    <WorkspaceSection
      title="预测记录与评价"
      description="明确期限与评价口径，让判断可以回看。此处没有未来价格曲线、盈利概率或保证。"
    >
      {!release ? (
        <WorkspaceNotice title="发布后才能查看版本对应的预测">
          保存和发布配置都不会自动生成预测；趋势观察不计入命中率。
        </WorkspaceNotice>
      ) : (
        <>
          <label className="sw-field pr-release">
            预测发布版本
            <select value={release.id} onChange={(event) => setSelection(event.target.value)}>
              {releases.map((item) => (
                <option key={item.id} value={item.id}>
                  v{item.version} · {item.config.name}
                  {item.archived ? '（已归档）' : ''}
                </option>
              ))}
            </select>
          </label>
          <ReleasePredictions key={release.id} release={release} />
        </>
      )}
    </WorkspaceSection>
  );
}
