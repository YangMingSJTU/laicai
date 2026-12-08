import { ChevronDown, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import type { StockDailyRefresh } from './stock-daily-refresh-api';
import type { useStockDailyRefresh } from './use-stock-daily-refresh';
import { RememberedMarketDetails } from './market-disclosures';

const labels: Record<StockDailyRefresh['state'], string> = {
  disabled: '本接口日线核查配置关闭',
  not_recorded: '等待首次日线核查记录',
  in_progress: '正在核查日线来源',
  unconfirmed: '上次日线核查尚未确认结束',
  scheduled: '日线来源按计划核查',
  retry_wait: '上次日线核查未完成，等待重试',
  overdue: '日线核查计划已到期，待核对',
};
const reasons = {
  STOCK_DAILY_REFRESH_IN_PROGRESS: '本次尝试尚无结束记录，不代表已取得新日线。',
  STOCK_DAILY_REFRESH_PUBLISHED: '本次核验内容发生变化，已关联独立事实快照与收取收据。',
  STOCK_DAILY_REFRESH_UNCHANGED: '来源内容未变；首次事实时点保留，本次核查另有独立收据。',
  STOCK_DAILY_REFRESH_SOURCE_REJECTED: '来源未通过核验；保留所列日期的已核验日线，不猜测新报价。',
  STOCK_DAILY_REFRESH_ACCESS_WITHDRAWN: '日线展示权限已撤回，本次尝试不重新授予权限。',
  STOCK_DAILY_REFRESH_FAILED: '本次尝试未完成；扫描返回不等于采集成功。',
};
const stamp = (value: string | null) =>
  value === null
    ? '尚无记录'
    : `${new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'medium', hour12: false }).format(new Date(value))} · 北京时间`;
export function StockDailyRefreshStatus({
  status,
  withdrawn = false,
}: {
  status: ReturnType<typeof useStockDailyRefresh>;
  withdrawn?: boolean;
}) {
  if (withdrawn) return null;
  const { response, query, expired } = status;
  return (
    <div className="stock-refresh-status stock-daily-refresh-status">
      <p
        className="stock-refresh-summary"
        role="status"
        data-state={response?.state ?? 'unavailable'}
      >
        <span>
          {response
            ? labels[response.state]
            : query.isError || expired
              ? '日线核查状态待确认'
              : '正在读取日线核查状态'}
        </span>
        <span>
          {response?.last_success_at
            ? `最近核查成功 ${stamp(response.last_success_at)}`
            : response
              ? '尚无成功核查记录'
              : '所列日期日线独立保留，不用旧状态代替'}
        </span>
      </p>
      <RememberedMarketDetails
        disclosureKey="stock.daily-refresh-evidence"
        className="stock-inline-detail stock-refresh-details"
      >
        <summary>
          展开日线核查记录与计划
          <ChevronDown size={14} />
        </summary>
        <Button
          variant="ghost"
          size="small"
          onClick={() => void query.refetch()}
          disabled={query.isFetching}
        >
          <RefreshCw size={13} className={query.isFetching ? 'spin' : undefined} />
          重新读取日线核查状态
        </Button>
        {response ? (
          <dl className="stock-facts">
            <div>
              <dt>接口采集配置</dt>
              <dd>{response.collection_enabled ? '已开启' : '已关闭'}；不证明Worker配置或在线</dd>
            </div>
            <div>
              <dt>最近核查开始</dt>
              <dd>
                <time dateTime={response.last_attempt_at ?? undefined}>
                  {stamp(response.last_attempt_at)}
                </time>
              </dd>
            </div>
            <div>
              <dt>最近核查结束</dt>
              <dd>
                <time dateTime={response.last_finished_at ?? undefined}>
                  {stamp(response.last_finished_at)}
                </time>
              </dd>
            </div>
            <div>
              <dt>最近核查成功</dt>
              <dd>
                <time dateTime={response.last_success_at ?? undefined}>
                  {stamp(response.last_success_at)}
                </time>
              </dd>
            </div>
            <div>
              <dt>下次核查计划</dt>
              <dd>
                <time dateTime={response.next_attempt_at ?? undefined}>
                  {stamp(response.next_attempt_at)}
                </time>
                {response.next_attempt_at && '；仅是计划，不是执行保证'}
              </dd>
            </div>
            <div>
              <dt>连续未成功次数</dt>
              <dd>
                {response.consecutive_failures === 6 ? '6+' : response.consecutive_failures}
                ；进行中的尝试尚未计入
              </dd>
            </div>
            <div>
              <dt>本次核查依据</dt>
              <dd>{response.reason_code ? reasons[response.reason_code] : '尚无实际尝试依据'}</dd>
            </div>
            {response.snapshot_id && (
              <div>
                <dt>最近成功日线快照</dt>
                <dd>
                  <code>{response.snapshot_id}</code>
                </dd>
              </div>
            )}
            {response.receipt_id && (
              <div>
                <dt>最近成功日线收据</dt>
                <dd>
                  <code>{response.receipt_id}</code>
                </dd>
              </div>
            )}
          </dl>
        ) : (
          <p>当前核查状态尚未确认，不把旧成功或进行状态当成当前依据。</p>
        )}
        <p>
          这里只读取本机已有记录，不发起来源采集。核查完成、收取收据和首次事实登记各自保留原时点；计划不证明Worker在线，也不授予研究、预测、模拟或交易许可。
        </p>
      </RememberedMarketDetails>
    </div>
  );
}
