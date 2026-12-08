import { ChevronDown, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import type { Instrument } from './api';
import { MarketAnalysisMarkersApiError, type MarketAnalysisMarkers } from './analysis-markers-api';
import { analysisForInstrument } from './catalog-analysis-identity';
import type { useMarketAnalysisMarkers } from './use-analysis-markers';

type MarkerState = ReturnType<typeof useMarketAnalysisMarkers>;
type MarkerItem = MarketAnalysisMarkers['items'][number];
const kinds = { formal: '正式', initialization: '初始化', backfill: '回补', revision: '修订' };
const statuses = { bullish: '偏多', neutral: '中性', unavailable: '样本不足' };
const emptyStates = {
  not_collected: '固定 MA 尚无记录',
  not_applicable: '固定 MA 不适用',
  not_permitted: '固定 MA 未开放',
};

export function CatalogAnalysisSummary({
  item,
  current,
}: {
  item: MarkerItem | undefined;
  current: boolean;
}) {
  if (!item) return <span className="catalog-analysis-markers">分析标记待核对</span>;
  const ma = item.fixed_ma;
  return (
    <span
      className="catalog-analysis-markers"
      data-current={current}
      aria-label="注册发布与固定MA摘要"
    >
      <span className="catalog-release-count">注册发布 {item.registered_release_count}</span>
      <span className="catalog-ma-marker">
        {ma.observation ? (
          <>
            固定 MA · {ma.quality?.status === 'older_snapshot' ? '历史' : ''}
            {kinds[ma.observation.kind]} / {statuses[ma.observation.status]}
            <span className="catalog-analysis-date">{ma.observation.decision_date}</span>
          </>
        ) : (
          emptyStates[ma.state as keyof typeof emptyStates]
        )}
      </span>
      {!current && <span className="catalog-analysis-unconfirmed">原记录 · 当前未核对</span>}
    </span>
  );
}

export function CatalogAnalysisStatus({ state }: { state: MarkerState }) {
  const { query, snapshot, current, expired } = state;
  const capacity =
    query.error instanceof MarketAnalysisMarkersApiError &&
    query.error.code === 'CAPACITY_EXCEEDED';
  return (
    <div className="catalog-analysis-status" data-current={current}>
      <div aria-live="polite">
        {capacity ? (
          <span>登记候选超过200，未返回截断数量；归档候选也占容量。</span>
        ) : snapshot && !current ? (
          <span>{expired ? '分析核对已过期' : '分析本次未核对'} · 所列仅为原记录</span>
        ) : !snapshot && !query.isFetching ? (
          <span>分析标记暂不可用，不影响报价和自选。</span>
        ) : (
          <span>注册发布 ≠ 在线策略 · 固定 MA 独立记录</span>
        )}
      </div>
      <Button
        variant="link"
        size="small"
        onClick={() => void query.refetch()}
        disabled={query.isFetching}
      >
        <RefreshCw size={13} className={query.isFetching ? 'spin' : undefined} />
        {query.isFetching ? '正在核对分析' : '核对分析标记'}
      </Button>
    </div>
  );
}

function Stamp({ value }: { value: string }) {
  return (
    <>
      <span>
        {new Intl.DateTimeFormat('zh-CN', {
          timeZone: 'Asia/Shanghai',
          dateStyle: 'short',
          timeStyle: 'medium',
          hour12: false,
        }).format(new Date(value))}{' '}
        · 北京时间
      </span>
      <code>{value}</code>
    </>
  );
}

export function CatalogAnalysisEvidence({
  state,
  instruments,
}: {
  state: MarkerState;
  instruments: Instrument[];
}) {
  const { snapshot, current } = state;
  if (!snapshot) return null;
  const items = instruments.flatMap((instrument) => {
    const item = analysisForInstrument(snapshot, instrument);
    return item ? [item] : [];
  });
  if (!items.length) return null;
  return (
    <details className="catalog-quote-evidence catalog-analysis-evidence">
      <summary>
        分析标记口径与依据 <ChevronDown size={14} />
      </summary>
      <p>
        注册发布按同品种、同范围的未归档发布版本计数；同一草稿的v1、v2分别计数。未启用、暂停、停止仍是登记，不表示在线、研究就绪或交易许可。固定MA不计入发布数量。
      </p>
      <p>
        最多核对{snapshot.capacity}
        个候选，归档也占容量。固定MA仅复现最新原观察，不回退较旧的好结果；回补、修订和初始化均不是新的正式信号。
      </p>
      <dl className="catalog-quote-read-clock">
        <div>
          <dt>{current ? '分析摘要核对' : '原分析核对 · 当前未确认'}</dt>
          <dd>
            <Stamp value={snapshot.checked_at} />
          </dd>
        </div>
        <div>
          <dt>登记范围</dt>
          <dd>真实范围 · 仅当前已配置品种</dd>
        </div>
      </dl>
      {items.map((item) => {
        const ma = item.fixed_ma;
        const observation = ma.observation;
        return (
          <section key={item.instrument.id} aria-label={`${item.instrument.name} 分析标记依据`}>
            <h3>
              {item.instrument.name} <small>{item.instrument.id}</small>
            </h3>
            <dl>
              <div>
                <dt>{current ? '注册发布版本数' : '原注册发布版本数 · 当前未核对'}</dt>
                <dd>{item.registered_release_count}</dd>
              </div>
              <div>
                <dt>固定 MA</dt>
                <dd>
                  {observation
                    ? `${kinds[observation.kind]} / ${statuses[observation.status]}`
                    : emptyStates[ma.state as keyof typeof emptyStates]}
                  {!current ? ' · 原记录，当前未重新核对' : ''}
                </dd>
              </div>
              {observation && (
                <>
                  <div>
                    <dt>原判断日期</dt>
                    <dd>{observation.decision_date}</dd>
                  </div>
                  <div>
                    <dt>日历覆盖核对</dt>
                    <dd>
                      {ma.quality?.reason_code === 'LATEST_COMPLETED_SESSION'
                        ? '对应最近已完成日线，不表示现在仍为有效信号'
                        : ma.quality?.reason_code === 'LATER_COMPLETED_SESSION'
                          ? '存在更新的已完成日线；所列为历史观察'
                          : '已超出原核验日历覆盖；所列为历史观察'}
                    </dd>
                  </div>
                  <div>
                    <dt>原观察生成</dt>
                    <dd>
                      <Stamp value={observation.observed_at} />
                    </dd>
                  </div>
                  <div>
                    <dt>固定规则版本</dt>
                    <dd>{observation.strategy_version_id}</dd>
                  </div>
                  {observation.reason_code && (
                    <div>
                      <dt>原不可用原因</dt>
                      <dd>INSUFFICIENT_SAMPLES · 样本不足，不使用较早判断补位</dd>
                    </div>
                  )}
                  {(
                    [
                      ['原观察', observation.id],
                      ['封存快照', observation.snapshot_id],
                      ['封存输入', observation.input_hash],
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
            </dl>
          </section>
        );
      })}
    </details>
  );
}
