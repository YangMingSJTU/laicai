import { useCallback, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronDown, Database, LoaderCircle, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import { decimalText } from '../execution/account-format';
import {
  getStockQuery,
  stockQueryKey,
  StockQueryApiError,
  type StockQueryRequest,
  type StockQueryPage,
  type StockQueryItem,
} from './stock-distribution-query-api';
import './stock-distribution-query.css';
import { useStockQueryWithdrawal } from './use-stock-distribution-query';
import { useMarketQueryIntent } from './market-query-intents';
import { dispatchMarketQueryReadingFocus } from './market-query-reading-focus';
import { RememberedMarketDetails } from './market-disclosures';

const time = (value: string) =>
  new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    dateStyle: 'short',
    timeStyle: 'medium',
    hour12: false,
  }).format(new Date(value));
const withdrawn = (error: unknown): error is StockQueryApiError =>
  error instanceof StockQueryApiError &&
  ([403, 404, 409].includes(error.status) || error.code === 'INVALID_RESPONSE');
function errorText(error: unknown) {
  if (!(error instanceof StockQueryApiError)) return '查询读取未完成，请重试。';
  if (error.code === 'INVALID_RESPONSE')
    return '响应未通过核验，已撤下该批历史；不会拼接未经核验的记录。';
  if (error.status === 403) return '查询展示权限已撤回，已撤下历史记录。';
  if (error.status === 404) return '当前服务未提供此查询入口，已撤下该批历史。';
  if (error.status === 409) return '固定查询上下文已不可继续，已撤下该批历史；请重新读取。';
  return '独立查询服务暂不可用；不会临时联网或用资料首页代替全部查询记录。';
}
export function StockDistributionHistory({
  instrumentId,
  disabled = false,
}: {
  instrumentId: string;
  disabled?: boolean;
}) {
  const client = useQueryClient();
  const [open, setOpen] = useMarketQueryIntent('stock.distribution-history');
  const reader = useId();
  const [generation, setGeneration] = useState(0);
  const [appendedFor, setAppendedFor] = useState('');
  const summary = useRef<HTMLElement>(null);
  const appendControl = useRef<HTMLButtonElement>(null);
  const appendFlight = useRef<{ key: string } | null>(null);
  const visibilityFlight = useRef<{
    token: { key: string };
    context: string;
    pageCount: number;
    control: HTMLButtonElement;
  } | null>(null);
  const cancelVisibility = useCallback(() => {
    const flight = visibilityFlight.current;
    if (!flight) return;
    visibilityFlight.current = null;
    dispatchMarketQueryReadingFocus({
      phase: 'cancel',
      token: flight.token,
      control: flight.control,
    });
  }, []);
  const family = useMemo(() => stockQueryKey(instrumentId), [instrumentId]);
  const queryKey = useMemo(() => [...family, reader, generation], [family, reader, generation]);
  const retainRemovedFocus = useCallback((element: HTMLDivElement | null) => {
    if (!element) return;
    return () => {
      if (element.contains(element.ownerDocument.activeElement) && summary.current?.isConnected)
        summary.current.focus({ preventScroll: true });
    };
  }, []);
  useStockQueryWithdrawal(instrumentId, disabled);
  const query = useInfiniteQuery({
    queryKey,
    initialPageParam: undefined as StockQueryRequest | undefined,
    queryFn: async ({ signal, pageParam }) => {
      try {
        return await getStockQuery(instrumentId, signal, pageParam);
      } catch (error) {
        if (!signal.aborted && withdrawn(error)) {
          for (const cached of client.getQueryCache().findAll({ queryKey: family })) {
            void cached.cancel({ silent: true, revert: false });
            cached.setState({
              data: undefined,
              dataUpdatedAt: 0,
              error,
              status: 'error',
              fetchStatus: 'idle',
            });
          }
        }
        throw error;
      }
    },
    getNextPageParam: (last) =>
      last.data_mode === 'real' && last.next_cursor
        ? { cursor: last.next_cursor, previous: last }
        : undefined,
    enabled: open && !disabled,
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });
  const pages = !disabled && !withdrawn(query.error) ? query.data?.pages : undefined;
  const first = pages?.[0];
  const current = first?.data_mode === 'real' ? first : undefined;
  const items = pages?.flatMap((page) => (page.data_mode === 'real' ? page.items : [])) ?? [];
  const context = current
    ? JSON.stringify([queryKey, current.context.snapshot_id, current.context.receipt_id])
    : '';
  const completed =
    context !== '' &&
    appendedFor === context &&
    !query.hasNextPage &&
    !query.isFetching &&
    !query.isError;
  useLayoutEffect(() => {
    const flight = visibilityFlight.current;
    if (!flight) return;
    if (
      !open ||
      disabled ||
      flight.context !== context ||
      flight.control !== appendControl.current ||
      !flight.control.isConnected ||
      flight.control.ownerDocument.activeElement !== flight.control
    ) {
      cancelVisibility();
      return;
    }
    // A local render may precede the query observer's pending notification.
    // Check its current fetch state too, rather than mistaking old pages for a result.
    if (query.isFetching || client.getQueryState(queryKey)?.fetchStatus === 'fetching') return;
    if ((pages?.length ?? 0) > flight.pageCount || query.isFetchNextPageError) {
      visibilityFlight.current = null;
      dispatchMarketQueryReadingFocus({
        phase: 'settled',
        token: flight.token,
        control: flight.control,
      });
    } else {
      // Cancellation can resolve successfully with the old, reverted prefix.
      cancelVisibility();
    }
  });
  // Activity hides disconnect layout effects without discarding this reader's state.
  useLayoutEffect(() => () => cancelVisibility(), [cancelVisibility]);
  const append = () => {
    if (
      !open ||
      disabled ||
      !current ||
      !query.hasNextPage ||
      query.isFetching ||
      appendFlight.current?.key === context
    )
      return;
    const flight = { key: context };
    appendFlight.current = flight;
    const control = appendControl.current;
    if (control && control.ownerDocument.activeElement === control) {
      visibilityFlight.current = {
        token: flight,
        context,
        pageCount: pages?.length ?? 0,
        control,
      };
      dispatchMarketQueryReadingFocus({ phase: 'start', token: flight, control });
    }
    setAppendedFor(context);
    // Cancellation can resolve with reverted old data. Only admitted pages above,
    // not this promise's completion, determine the completed-control state.
    void query.fetchNextPage().then(
      () => {
        if (appendFlight.current === flight) appendFlight.current = null;
      },
      () => {
        if (appendFlight.current === flight) appendFlight.current = null;
      },
    );
  };
  const refresh = () => {
    cancelVisibility();
    for (const cached of client.getQueryCache().findAll({ queryKey: family })) {
      void cached.cancel({ silent: true, revert: false });
      cached.setState({
        data: undefined,
        dataUpdatedAt: 0,
        status: 'pending',
        fetchStatus: 'idle',
      });
    }
    appendFlight.current = null;
    setAppendedFor('');
    setGeneration((value) => value + 1);
  };
  return (
    <details
      className="stock-inline-detail stock-query-history"
      open={open}
      onToggle={(event) => {
        const next = event.currentTarget.open;
        if (next === open) return;
        setOpen(next);
        if (!next) {
          cancelVisibility();
          appendFlight.current = null;
          void client.cancelQueries({ queryKey, exact: true }, { revert: true });
        }
      }}
    >
      <summary ref={summary} data-market-query-reading-start={open ? '' : undefined}>
        <span>
          展开查询所得历史 <small>独立快照 · 不触发采集</small>
        </span>
        <ChevronDown size={14} />
      </summary>
      {open && (
        <div className="stock-query-content" role="region" aria-label="独立分红查询历史">
          <div className="stock-query-heading">
            <div>
              <h3>查询所得历史</h3>
              <p>只读取已保存的独立查询；与资料首页的批次、来源收取时点分开。</p>
            </div>
            <Button
              variant="ghost"
              size="small"
              onClick={refresh}
              disabled={disabled || query.isFetching}
            >
              <RefreshCw size={13} className={query.isFetching ? 'spin' : ''} /> 重新读取查询
            </Button>
          </div>
          {disabled ? (
            <p role="status">查询展示已停用；历史未删除，本页不再展示。</p>
          ) : (
            <>
              {query.isPending && (
                <p className="stock-query-notice" role="status" data-market-layout-pending="true">
                  <LoaderCircle size={15} className="spin" /> 正在读取已保存的查询记录
                </p>
              )}
              {query.isError && (
                <div className="stock-query-notice stock-query-error" role="alert">
                  <Database size={16} />
                  <div>
                    <p>{errorText(query.error)}</p>
                    {items.length > 0 && (
                      <p>仍保留下列固定批次已读记录；后续页尚未加载完成，不是完整列表。</p>
                    )}
                    {!(query.isFetchNextPageError && current) && (
                      <Button
                        variant="link"
                        size="small"
                        onClick={refresh}
                        disabled={query.isFetching}
                      >
                        重试查询读取
                      </Button>
                    )}
                  </div>
                </div>
              )}
              {first?.data_mode === 'unavailable' && (
                <p className="stock-query-empty" role="status">
                  {first.quality.reason}
                </p>
              )}
              {current && (
                <div ref={retainRemovedFocus}>
                  <div className="stock-query-status">
                    <span className="badge badge-neutral">
                      已读 {items.length} / 查询 {current.snapshot.total_reported} 条
                    </span>
                    <span>
                      {query.hasNextPage || query.isFetchNextPageError
                        ? '此批尚有后续记录'
                        : '本次固定查询已列全'}
                    </span>
                  </div>
                  <p className="stock-query-boundary">
                    来源报告，实施与支付状态未核验；查完该查询不代表完整经济历史，TTM仍未知。
                  </p>
                  <dl className="stock-query-times">
                    <div>
                      <dt>原快照查询完成</dt>
                      <dd>{time(current.snapshot.completed_at)}</dd>
                    </div>
                    <div>
                      <dt>本批来源查询完成</dt>
                      <dd>{time(current.receipt.completed_at)}</dd>
                    </div>
                    <div>
                      <dt>本批保存</dt>
                      <dd>{time(current.receipt.recorded_at)}</dd>
                    </div>
                  </dl>
                  <div className="stock-distribution-list stock-query-list">
                    {items.map((record) => (
                      <QueryRow
                        key={`${current.context.snapshot_id}-${record.position}`}
                        record={record}
                        snapshotId={current.context.snapshot_id}
                      />
                    ))}
                  </div>
                  {(query.hasNextPage || completed) && (
                    <Button
                      ref={appendControl}
                      variant="outline"
                      size="small"
                      className="stock-query-more"
                      onClick={append}
                      aria-disabled={query.isFetching || completed}
                      tabIndex={completed ? -1 : undefined}
                    >
                      {query.isFetchingNextPage ? (
                        <LoaderCircle size={14} className="spin" />
                      ) : (
                        <ChevronDown size={14} />
                      )}
                      {completed
                        ? '已读完本批记录'
                        : query.isFetchingNextPage
                          ? '正在读取本批记录'
                          : query.isFetchNextPageError
                            ? '重试本批下一页'
                            : '继续读取本批记录'}
                    </Button>
                  )}
                  <QueryEvidence page={current} />
                </div>
              )}
            </>
          )}
        </div>
      )}
    </details>
  );
}
function QueryRow({ record, snapshotId }: { record: StockQueryItem; snapshotId: string }) {
  return (
    <article className="stock-query-row">
      <div>
        <span>除息日 · 查询第{record.position}条</span>
        <strong>{record.ex_date}</strong>
      </div>
      <div>
        <span>每股税前现金</span>
        <strong>
          {decimalText(record.gross_cash_per_share, 12, true)}
          <small> 元 / 股</small>
        </strong>
      </div>
      <div>
        <span>登记日</span>
        <strong>{record.record_date}</strong>
      </div>
      <RememberedMarketDetails
        disclosureKey={`stock.query-row:${snapshotId}:${record.position}`}
        className="stock-query-raw"
      >
        <summary>
          原始字段与口径 <ChevronDown size={12} />
        </summary>
        <p>
          以下是来源原字段，不另行解释为支付确认、税后到账、精确股本或当前价格。查询位次不是稳定经济事件ID。
        </p>
        <dl>
          {record.raw_fields.map(([key, value]) => (
            <div key={key}>
              <dt>{key}</dt>
              <dd>{value === null ? '来源空值' : value === '' ? '来源空字符串' : value}</dd>
            </div>
          ))}
        </dl>
      </RememberedMarketDetails>
    </article>
  );
}
function QueryEvidence({ page }: { page: StockQueryPage }) {
  return (
    <RememberedMarketDetails
      disclosureKey={`stock.query-evidence:${page.context.snapshot_id}:${page.context.receipt_id}`}
      className="stock-inline-detail stock-query-evidence"
    >
      <summary>
        展开独立查询依据 <ChevronDown size={14} />
      </summary>
      <p>
        双轮完整分页仅证明固定查询所见记录稳定，不是服务器原子快照或金融入账许可。全部时间为北京时间。
      </p>
      <dl className="stock-query-identifiers">
        <div>
          <dt>固定快照</dt>
          <dd>
            <code>{page.context.snapshot_id}</code>
          </dd>
        </div>
        <div>
          <dt>固定收据</dt>
          <dd>
            <code>{page.context.receipt_id}</code>
          </dd>
        </div>
        <div>
          <dt>原快照保存</dt>
          <dd>{time(page.snapshot.recorded_at)}</dd>
        </div>
        <div>
          <dt>本批查询开始</dt>
          <dd>{time(page.receipt.started_at)}</dd>
        </div>
      </dl>
      {page.receipt.rounds.map((round) => (
        <div key={round.number} className="stock-query-round">
          <h4>
            第{round.number}轮 · {round.pages.length}页
          </h4>
          {round.pages.map((proof) => (
            <RememberedMarketDetails
              key={proof.page_no}
              disclosureKey={`stock.query-page:${page.context.receipt_id}:${round.number}:${proof.page_no}`}
              className="stock-query-page-proof"
            >
              <summary>
                第{proof.page_no}页 · {proof.raw_size}字节 · {time(proof.received_at)}{' '}
                <ChevronDown size={12} />
              </summary>
              <code>{proof.request_url}</code>
              <code>SHA-256 {proof.raw_sha256}</code>
              <code>元数据 {proof.metadata_digest}</code>
            </RememberedMarketDetails>
          ))}
        </div>
      ))}
    </RememberedMarketDetails>
  );
}
