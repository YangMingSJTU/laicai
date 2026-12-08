import { useEffect, useId, useMemo, useRef, useState, type RefObject } from 'react';
import { useInfiniteQuery, useQueryClient, type InfiniteData } from '@tanstack/react-query';
import { ChevronDown, Database, ExternalLink, LoaderCircle, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import { apiErrorMessage, MarketApiError } from './api';
import {
  getDistributions,
  validateDistributionPages,
  type DistributionPageRequest,
  type Distributions,
  type FundDistribution,
  type PublishedDistributions,
} from './distributions-api';
import './distributions.css';
import { useMarketDisclosure } from './market-disclosures';
import {
  useMarketAppendReading,
  useOwnedMarketReader,
  useRemovedMarketFocus,
} from './market-query-reader';

const receivedTime = (value: string) =>
  new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    dateStyle: 'short',
    timeStyle: 'medium',
    hour12: false,
  }).format(new Date(value));

function DistributionRecord({
  record,
  heading,
}: {
  record: FundDistribution;
  heading: RefObject<HTMLHeadingElement | null>;
}) {
  const [expanded, setExpanded] = useMarketDisclosure(`fund.distribution-record:${record.id}`);
  const removedFocus = useRemovedMarketFocus(heading);
  const detailId = `fund-distribution-${record.id}`;
  return (
    <li ref={removedFocus} className="fund-distribution-record">
      <div className="fund-distribution-record-heading">
        <div>
          <strong>{record.cash_per_unit} 元 / 份</strong>
          <span>除息日 {record.ex_date}</span>
        </div>
        <Button
          variant="link"
          size="small"
          aria-expanded={expanded}
          aria-controls={detailId}
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? '收起公告依据' : '展开公告依据'}
          <ChevronDown size={14} className={expanded ? 'rotate' : ''} />
        </Button>
      </div>
      <p className="fund-distribution-announced">公告日 {record.announced_on}</p>
      {expanded && (
        <div className="fund-distribution-evidence" id={detailId}>
          <dl>
            <div>
              <dt>权益登记日</dt>
              <dd>{record.record_date}</dd>
            </div>
            <div>
              <dt>除息日</dt>
              <dd>{record.ex_date}</dd>
            </div>
            <div>
              <dt>公告派息日</dt>
              <dd>{record.payment_date}</dd>
            </div>
            <div>
              <dt>实际收取</dt>
              <dd>{receivedTime(record.received_at)} · 上海时间</dd>
            </div>
            <div>
              <dt>公告文件</dt>
              <dd>
                <code>{new URL(record.document_url).pathname}</code>
              </dd>
            </div>
            <div>
              <dt>文件指纹</dt>
              <dd>
                <code>{record.document_sha256}</code>
              </dd>
            </div>
          </dl>
          <p>以上日期来自公告约定，不是账户资格、扣税结果或实际到账凭证。</p>
          <a
            href="https://www.sse.com.cn"
            target="_blank"
            rel="noopener noreferrer"
            referrerPolicy="no-referrer"
          >
            上海证券交易所 <ExternalLink size={12} />
          </a>
        </div>
      )}
    </li>
  );
}

function DistributionContent({ id }: { id: string }) {
  const client = useQueryClient();
  const reader = useId();
  const [generation, setGeneration] = useState(0);
  type Page = { request?: DistributionPageRequest; previous: Distributions[] };
  const [retained, setRetained] = useState<InfiniteData<Distributions>>();
  const family = useMemo(() => ['service', 'v1', id, 'distributions', 'disclosure-v1'], [id]);
  const queryKey = useMemo(() => [...family, reader, generation], [family, reader, generation]);
  useOwnedMarketReader(client, queryKey);
  const [coverageExpanded, setCoverageExpanded] = useMarketDisclosure('fund.distribution-coverage');
  const [checkedAt, setCheckedAt] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setCheckedAt(Date.now()), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  const query = useInfiniteQuery({
    queryKey,
    initialPageParam: { previous: [] } as Page,
    queryFn: async ({ pageParam, signal, queryKey: currentKey }) => {
      try {
        const page = await getDistributions(id, pageParam.request, signal);
        if (signal.aborted) throw new DOMException('Request aborted', 'AbortError');
        validateDistributionPages([...pageParam.previous, page], id);
        return page;
      } catch (error) {
        if (signal.aborted) throw new DOMException('Request aborted', 'AbortError');
        if (error instanceof MarketApiError && error.status === 403) {
          setRetained(undefined);
          for (const owned of client.getQueryCache().findAll({ queryKey: family })) {
            if (JSON.stringify(owned.queryKey) !== JSON.stringify(currentKey))
              void owned.cancel({ silent: true, revert: false });
            owned.setState({
              data: undefined,
              dataUpdatedAt: 0,
              status: 'error',
              error,
              fetchStatus: 'idle',
            });
          }
        }
        throw error;
      }
    },
    getNextPageParam: (last, pages) => {
      const first = pages[0];
      if (last.data_mode !== 'real' || first.data_mode !== 'real' || !last.next_cursor)
        return undefined;
      return {
        request: {
          cursor: last.next_cursor,
          snapshot: first,
          seenIds: pages.flatMap((page) => page.items.map((record) => record.id)),
          lastItem: last.items[last.items.length - 1],
        },
        previous: pages,
      };
    },
    retry: false,
    staleTime: Infinity,
  });
  // Only this mounted reader may retain an explicitly unconfirmed refresh fallback.
  // A successful fresh first page replaces it; it never supplies continuation parameters.
  const data = query.data ?? retained;
  const first = data?.pages[0];
  const withdrawn = query.error instanceof MarketApiError && query.error.status === 403;
  const disabled =
    query.error instanceof MarketApiError &&
    query.error.status === 403 &&
    query.error.code === 'DISTRIBUTIONS_DISABLED';
  const snapshot: PublishedDistributions | undefined =
    !withdrawn && first?.data_mode === 'real' ? first : undefined;
  const stale =
    snapshot && Math.max(checkedAt, Date.now()) - Date.parse(snapshot.as_of) > 36 * 60 * 60 * 1000;
  const records = withdrawn ? [] : (data?.pages.flatMap((page) => page.items) ?? []);
  const changed =
    query.error instanceof MarketApiError &&
    (query.error.status === 409 ||
      (query.isFetchNextPageError && query.error.code === 'INVALID_RESPONSE'));
  const control = useRef<HTMLButtonElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const removedFocus = useRemovedMarketFocus(heading);
  const append = useMarketAppendReading({
    control,
    context: query.data ? JSON.stringify(queryKey) : '',
    enabled: !!query.data && !withdrawn && !changed,
    pageCount: query.data?.pages.length ?? 0,
    fetching: query.isFetching,
    nextError: query.isFetchNextPageError,
    next: !!query.hasNextPage,
    error: query.isError,
    fetchingNow: () => client.getQueryState(queryKey)?.fetchStatus === 'fetching',
  });
  const restart = () => {
    if (query.isFetching) return;
    append.cancel();
    void client.cancelQueries({ queryKey, exact: true }, { revert: true });
    setRetained(withdrawn ? undefined : data);
    setGeneration((value) => value + 1);
  };
  return (
    <section
      className="panel detail-section real-detail fund-distributions"
      id="real-distributions"
      aria-label="收益分配"
      data-market-distribution-history={
        snapshot || (query.isPending && !withdrawn) ? 'fund' : undefined
      }
      data-market-layout-pending={query.isPending && !snapshot ? '' : undefined}
    >
      <div className="section-heading">
        <div>
          <h2 ref={heading} tabIndex={-1} data-market-distribution-reading-start="">
            收益分配
          </h2>
          <p className="real-section-caption">官方公告 · 每份金额与独立资料时点</p>
        </div>
        <div className="fund-distribution-actions">
          <span className="badge badge-neutral">
            {snapshot ? '公告记录 · 覆盖有限' : '独立数据口径'}
          </span>
          <Button
            variant="ghost"
            size="small"
            onClick={restart}
            disabled={query.isFetching}
            aria-label="刷新分配资料"
          >
            <RefreshCw size={14} className={query.isFetching ? 'spin' : ''} /> 刷新
          </Button>
        </div>
      </div>
      {query.isError && (
        <div className="service-notice service-notice-error" role="alert">
          <Database size={18} />
          <div>
            <h3>
              {disabled
                ? '收益分配展示已停用'
                : withdrawn
                  ? '收益分配暂不可展示'
                  : snapshot
                    ? '分配资料更新未完成'
                    : '收益分配读取失败'}
            </h3>
            <p>
              {disabled
                ? '来源展示能力已撤回，本页不再显示已收取的分配记录；历史资料未删除。'
                : apiErrorMessage(query.error)}
              {snapshot ? ' 已显示的公告仍保留原快照，不与其他批次拼接。' : ''}
            </p>
            {(!query.isFetchNextPageError || changed) && (
              <Button variant="link" size="small" onClick={restart} disabled={query.isFetching}>
                <RefreshCw size={14} /> 重试此区块
              </Button>
            )}
          </div>
        </div>
      )}
      {query.isPending && !snapshot ? (
        <div className="service-notice" role="status" data-market-layout-pending="">
          <LoaderCircle size={18} className="spin" />
          <div>
            <h3>正在读取收益分配</h3>
            <p>不根据行情推断分配，也不使用演示记录补齐。</p>
          </div>
        </div>
      ) : snapshot ? (
        <div ref={removedFocus} data-market-layout-pending={query.isFetching ? '' : undefined}>
          <p className="fund-distribution-snapshot">
            快照截至 {receivedTime(snapshot.as_of)} · 上海时间 · 公告资料非实时行情
          </p>
          {query.isFetching && !query.data && (
            <p className="published-warning" role="status">
              正在重新读取首批公告，暂保留原快照；当前是否新增公告尚未核验。
            </p>
          )}
          {stale && (
            <div className="published-warning" role="status">
              资料快照超过 36 小时，保留已收取记录；当前是否新增公告尚未核验。
            </div>
          )}
          <dl className="fund-distribution-summary">
            <div>
              <dt>最新公告每份分配</dt>
              <dd>
                {records[0] ? (
                  <>
                    {records[0].cash_per_unit}
                    <small>元 / 份</small>
                  </>
                ) : (
                  '—'
                )}
              </dd>
            </div>
            <div>
              <dt>对应除息日</dt>
              <dd>{records[0]?.ex_date ?? '—'}</dd>
            </div>
            <div>
              <dt>本区间分配公告</dt>
              <dd>
                {snapshot.summary.record_count}
                <small>条</small>
              </dd>
            </div>
          </dl>
          <p className="fund-distribution-boundary">
            仅展示已检索并解析的分配公告；未核验完整历史，不计算 TTM 分配率，不代表实际到账。
          </p>
          {records.length ? (
            <ul className="fund-distribution-records" aria-label="分配公告记录">
              {records.map((record) => (
                <DistributionRecord key={record.id} record={record} heading={heading} />
              ))}
            </ul>
          ) : (
            <p className="fund-distribution-empty">
              本检索区间未找到可解析的分配公告，不等于没有分配。
            </p>
          )}
          {append.show && (
            <Button
              ref={control}
              className="published-more"
              data-market-distribution-append="fund"
              variant="outline"
              size="small"
              aria-disabled={changed || append.completed ? true : undefined}
              tabIndex={changed || append.completed ? -1 : undefined}
              onClick={() => {
                if (!changed) append.append(() => query.fetchNextPage());
              }}
            >
              {query.isFetchingNextPage && <LoaderCircle size={14} className="spin" />}
              {changed
                ? '本批分配公告不可继续'
                : append.completed
                  ? '已读完本批分配公告'
                  : query.isFetchingNextPage
                    ? '正在读取更多分配公告'
                    : query.isFetchNextPageError
                      ? '重试此区块'
                      : '再加载 20 条分配公告'}
            </Button>
          )}
          <div className="fund-distribution-coverage">
            <Button
              variant="link"
              size="small"
              aria-expanded={coverageExpanded}
              aria-controls="fund-distribution-coverage"
              onClick={() => setCoverageExpanded(!coverageExpanded)}
            >
              {coverageExpanded ? '收起检索范围与来源' : '展开检索范围与来源'}
              <ChevronDown size={14} className={coverageExpanded ? 'rotate' : ''} />
            </Button>
            {coverageExpanded && (
              <div className="fund-distribution-evidence" id="fund-distribution-coverage">
                <dl>
                  <div>
                    <dt>公告检索区间</dt>
                    <dd>
                      {snapshot.summary.coverage_start} 至 {snapshot.summary.coverage_end}
                    </dd>
                  </div>
                  <div>
                    <dt>快照收取完成</dt>
                    <dd>{receivedTime(snapshot.as_of)} · 上海时间</dd>
                  </div>
                  <div>
                    <dt>已显示公告</dt>
                    <dd>
                      {records.length} / {snapshot.summary.record_count} 条
                    </dd>
                  </div>
                  <div>
                    <dt>固定快照</dt>
                    <dd>
                      <code>{snapshot.snapshot_id}</code>
                    </dd>
                  </div>
                  <div>
                    <dt>资料边界</dt>
                    <dd>{snapshot.quality.reason}</dd>
                  </div>
                </dl>
                <p>
                  检索区间不是完整公司行动覆盖；不授予未来行动、预测或模拟权限。金额按 ETF
                  每份口径，不套用股票每股指标。
                </p>
                <a
                  href="https://www.sse.com.cn"
                  target="_blank"
                  rel="noopener noreferrer"
                  referrerPolicy="no-referrer"
                >
                  上海证券交易所 <ExternalLink size={12} />
                </a>
              </div>
            )}
          </div>
        </div>
      ) : !query.isError && first ? (
        <div className="service-notice" role="status">
          <Database size={18} />
          <div>
            <h3>分配记录尚未接入</h3>
            <p>本区尚未提供基金分配记录；缺少记录不等于没有分红。</p>
            <p className="fund-distribution-empty">{first.quality.reason}</p>
          </div>
        </div>
      ) : null}
    </section>
  );
}

export function FundDistributions({ id }: { id: string }) {
  // Identity changes discard open details and cancel old page requests.
  return <DistributionContent key={id} id={id} />;
}
