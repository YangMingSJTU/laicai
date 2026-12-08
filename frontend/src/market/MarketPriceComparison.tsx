import { Component, lazy, Suspense, useId, useMemo, useState, type ReactNode } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronDown, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import type { Instrument, PublishedMode } from './api';
import { RememberedMarketDetails } from './market-disclosures';
import { useOwnedMarketReader } from './market-query-reader';
import { useMarketCoverage } from './use-market-coverage';
import { buildPriceComparison } from './price-comparison';
import {
  canCompareInstrument,
  loadPriceComparisonSource,
  type PriceComparisonSource,
} from './price-comparison-source';
import './price-comparison.css';

const ComparisonChart = lazy(() => import('./PriceComparisonChart'));
const indexText = (value: number) =>
  Math.abs(value) >= 1_000_000 || (value !== 0 && Math.abs(value) < 0.01)
    ? value.toExponential(2)
    : value.toFixed(2);

class PlotBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? (
      <p className="pc-error" role="alert">
        比较图组件未能加载，数值与依据仍可查看。请保存编辑后刷新页面。
      </p>
    ) : (
      this.props.children
    );
  }
}

function SourceEvidence({ source }: { source: PriceComparisonSource }) {
  const { expired } = useMarketCoverage(source.coverage);
  return (
    <article>
      <h4>
        {source.instrument.name} · {source.instrument.symbol}
      </h4>
      <p>
        本侧读取范围 {source.bars[0].date} 至 {source.bars.at(-1)!.date} · {source.bars.length} 条
      </p>
      <p>
        原快照完整范围 {source.coverage.range.first_date} 至 {source.coverage.range.last_date} ·{' '}
        {source.coverage.range.observed_count} 条
      </p>
      <p>
        覆盖核验：
        {expired
          ? '已到期，保留原历史价格'
          : source.coverage.status === 'complete'
            ? '所选快照已覆盖当时完成日'
            : source.coverage.status === 'later_completed_sessions'
              ? '所选快照后有已完成但未收录日期'
              : '原日历外覆盖未知'}
      </p>
      <dl>
        {source.references.map(({ label, value }) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>
              <code>{value}</code>
            </dd>
          </div>
        ))}
        <div>
          <dt>原覆盖检查时间</dt>
          <dd>
            <time>{source.coverage.checked_at}</time>
          </dd>
        </div>
        <div>
          <dt>原覆盖到期时间</dt>
          <dd>
            <time>{source.coverage.expires_at}</time>
          </dd>
        </div>
      </dl>
    </article>
  );
}

function ComparisonReader({
  primary,
  primaryChecking,
  instrument,
  mode,
}: {
  primary: PriceComparisonSource | undefined;
  primaryChecking: boolean;
  instrument: Instrument;
  mode: PublishedMode;
}) {
  const client = useQueryClient();
  const readerId = useId();
  const fingerprint = JSON.stringify(instrument);
  const queryKey = useMemo(
    () => ['service', 'price-comparison', readerId, mode, fingerprint] as const,
    [readerId, mode, fingerprint],
  );
  const enabled = Boolean(primary) && !primaryChecking;
  useOwnedMarketReader(client, queryKey, enabled);
  const query = useQuery({
    queryKey,
    queryFn: ({ signal }) => loadPriceComparisonSource(instrument, mode, signal),
    enabled,
    retry: false,
    staleTime: 30_000,
    structuralSharing: false,
  });
  // A cancelled/error/refetch cannot make old secondary data appear newly verified.
  const secondary = primary && !query.isError ? query.data : undefined;
  const checking = primaryChecking || query.isFetching;
  const leftState = useMarketCoverage(primary?.coverage);
  const rightState = useMarketCoverage(secondary?.coverage);
  const result = useMemo(
    () => (primary && secondary ? buildPriceComparison(primary.bars, secondary.bars) : undefined),
    [primary, secondary],
  );
  const identity = JSON.stringify([primary?.identity, secondary?.identity]);
  return (
    <div className="pc-content">
      <div className="pc-read-status">
        <p role="status">
          {primaryChecking
            ? '正在重新核验主图；旧比较暂不展示。'
            : !primary
              ? '等待主图已核验日线；不使用旧主图数据拼接。'
              : query.isFetching || query.isPending
                ? '正在读取对比品种已保存的日线…'
                : query.isError
                  ? '对比品种读取未通过，已撤下旧比较；主图不受影响。'
                  : '历史快照价格比较 · 非实时行情'}
        </p>
        <Button
          variant="ghost"
          size="small"
          disabled={!primary || checking}
          onClick={() => void query.refetch()}
        >
          <RefreshCw size={14} className={query.isFetching ? 'spin' : ''} />
          重新读取对比品种
        </Button>
      </div>
      <div hidden={checking}>
        {result?.status === 'ready' && primary && secondary && (
          <>
            {(leftState.expired || rightState.expired) && (
              <p className="pc-caution">
                至少一侧覆盖核验已到期；仅展示原日期历史价格，不作当前覆盖判断。
              </p>
            )}
            <div className="pc-summary">
              {([primary, secondary] as const).map((source, index) => {
                const value = (index === 0 ? result.left : result.right).at(-1)!;
                return (
                  <div key={source.instrument.id} className={index === 0 ? 'pc-left' : 'pc-right'}>
                    <span>
                      {source.instrument.name} · {source.instrument.symbol}
                    </span>
                    <strong title={String(value)}>{indexText(value!)}</strong>
                    <small>
                      同期价格变化 {value! >= 100 ? '+' : ''}
                      {indexText(value! - 100)}%
                    </small>
                  </div>
                );
              })}
            </div>
            <p className="pc-range">
              共同区间 {result.basis.date} 至 {result.dates.at(-1)} · {result.commonCount}{' '}
              个共同记录日
              {result.missingLeft + result.missingRight > 0
                ? ` · ${result.missingLeft + result.missingRight} 个单侧无记录日保留断点`
                : ''}
            </p>
            <PlotBoundary key={identity}>
              <Suspense
                fallback={
                  <p role="status" data-market-layout-pending="true">
                    正在准备比较图…
                  </p>
                }
              >
                <ComparisonChart
                  result={result}
                  leftLabel={primary.instrument.name}
                  rightLabel={secondary.instrument.name}
                  identity={identity}
                />
              </Suspense>
            </PlotBoundary>
          </>
        )}
        {result?.status === 'insufficient' && (
          <p className="pc-caution">共同记录不足两个日期，无法比较；没有补价或延用上一交易日。</p>
        )}
        {result?.status === 'unavailable' && (
          <p className="pc-error" role="alert">
            比较数值未通过核验，未绘制曲线。
          </p>
        )}
        {primary && secondary && (
          <RememberedMarketDetails
            disclosureKey="chart.price-comparison-evidence"
            className="pc-evidence"
          >
            <summary>
              展开双方范围、来源与比较口径
              <ChevronDown size={14} />
            </summary>
            <p>
              只比较人民币、北京时间的已接入日线；两侧快照与读取时点独立，不是同一事务或完整市场覆盖。按实际记录日期并集绘制，单侧无记录断线，双方都无记录的日期不猜测为休市或停牌。
            </p>
            <SourceEvidence source={primary} />
            <SourceEvidence source={secondary} />
          </RememberedMarketDetails>
        )}
      </div>
      <p className="pc-disclaimer">
        不复权价格相对变化，不含分红、费用、持仓及汇率变化；不是账户NAV或投资收益。比较区缩放独立，不改变主图。
      </p>
    </div>
  );
}

export function MarketPriceComparison({
  instrument,
  mode,
  primary,
  primaryChecking = false,
  instruments,
  standalone = false,
}: {
  instrument: Instrument;
  mode: PublishedMode;
  primary: PriceComparisonSource | undefined;
  primaryChecking?: boolean;
  instruments: readonly Instrument[];
  standalone?: boolean;
}) {
  const [selectedId, setSelectedId] = useState('');
  const selectId = useId();
  const current = instruments.find((item) => item.id === instrument.id);
  const candidates = instruments.filter(
    (item) => item.id !== instrument.id && canCompareInstrument(item, mode),
  );
  if (!current || !canCompareInstrument(current, mode) || !candidates.length) return null;
  const selected = candidates.find((item) => item.id === selectedId);
  return (
    <section
      className={`pc-panel${standalone ? ' panel pc-standalone' : ''}`}
      aria-label="跨品种价格比较"
    >
      <div className="pc-heading">
        <div>
          <h3>
            跨品种比较 <span className="tiny-tag">起点=100</span>
          </h3>
          <p>同一页面比较已接入品种，主行情保持原样。</p>
        </div>
        <label htmlFor={selectId}>
          对比品种
          <select
            id={selectId}
            value={selected?.id ?? ''}
            onChange={(event) => setSelectedId(event.target.value)}
          >
            <option value="">不比较</option>
            {candidates.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name} · {item.symbol}
              </option>
            ))}
          </select>
        </label>
      </div>
      {selected && (
        <ComparisonReader
          key={selected.id}
          primary={primary}
          primaryChecking={primaryChecking}
          instrument={selected}
          mode={mode}
        />
      )}
    </section>
  );
}
