import { ChevronDown, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import type { StockProfileRefresh } from './stock-profile-refresh-api';
import type { useStockProfileRefresh } from './use-stock-profile-refresh';
import { RememberedMarketDetails } from './market-disclosures';

const labels: Record<StockProfileRefresh['state'], string> = {
  disabled: '本接口核查配置关闭',
  not_recorded: '等待首次股票核查记录',
  in_progress: '正在核查股票资料来源',
  unconfirmed: '上次股票核查尚未确认结束',
  scheduled: '按计划核查股票资料来源',
  retry_wait: '上次股票核查未完成，等待重试',
  overdue: '股票核查计划已过期，待核对',
};
const reasons = {
  STOCK_PROFILE_REFRESH_IN_PROGRESS: '本次尝试尚无结束记录，不代表已取得新资料。',
  STOCK_PROFILE_REFRESH_PUBLISHED: '本次核验资料与上次展示不同；已关联事实快照及独立收据。',
  STOCK_PROFILE_REFRESH_UNCHANGED: '已核验来源，显示事实未变；保留原始快照时点，本次收取另有收据。',
  STOCK_PROFILE_REFRESH_SOURCE_REJECTED: '来源未通过核验；保留已核验日期资料，不猜测新数据。',
  STOCK_PROFILE_REFRESH_ACCESS_WITHDRAWN: '资料展示权限已撤回；本次尝试不会重新授予权限。',
  STOCK_PROFILE_REFRESH_FAILED: '本次尝试未完成；扫描返回或服务可达不作为采集成功。',
};
const stamp = (value: string | null) =>
  value === null
    ? '尚无记录'
    : `${new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'medium', hour12: false }).format(new Date(value))} · 北京时间`;

export function StockProfileRefreshStatus({
  status,
  withdrawn = false,
}: {
  status: ReturnType<typeof useStockProfileRefresh>;
  withdrawn?: boolean;
}) {
  if (withdrawn) return null;
  const { response, query, expired } = status;
  return (
    <div className="stock-refresh-status">
      <p
        className="stock-refresh-summary"
        role="status"
        data-state={response?.state ?? 'unavailable'}
      >
        <span>
          {response
            ? labels[response.state]
            : query.isError || expired
              ? '股票核查状态待确认'
              : '正在读取股票核查状态'}
        </span>
        <span>
          {response?.last_success_at
            ? `最近核查成功 ${stamp(response.last_success_at)}`
            : response
              ? '尚无成功核查记录'
              : '不展示旧状态；已核验日期资料独立保留'}
        </span>
      </p>
      <RememberedMarketDetails
        disclosureKey="stock.profile-refresh-evidence"
        className="stock-inline-detail stock-refresh-details"
      >
        <summary>
          展开股票核查记录与计划
          <ChevronDown size={14} />
        </summary>
        <Button
          variant="ghost"
          size="small"
          onClick={() => void query.refetch()}
          disabled={query.isFetching}
        >
          <RefreshCw size={13} className={query.isFetching ? 'spin' : undefined} />
          重新读取核查状态
        </Button>
        {response ? (
          <dl className="stock-facts">
            <div>
              <dt>接口采集配置</dt>
              <dd>
                {response.collection_enabled ? '已开启' : '已关闭'}；不代表Worker实际配置或在线
              </dd>
            </div>
            <div>
              <dt>最近尝试</dt>
              <dd>{stamp(response.last_attempt_at)}</dd>
            </div>
            <div>
              <dt>最近尝试结束</dt>
              <dd>{stamp(response.last_finished_at)}</dd>
            </div>
            <div>
              <dt>最近核查成功</dt>
              <dd>{stamp(response.last_success_at)}</dd>
            </div>
            <div>
              <dt>下次核查计划</dt>
              <dd>
                {stamp(response.next_attempt_at)}
                {response.next_attempt_at && '；仅是计划'}
              </dd>
            </div>
            <div>
              <dt>连续未成功次数</dt>
              <dd>
                {response.consecutive_failures === 6 ? '6+' : response.consecutive_failures}
                ；进行中的尝试尚未计入，不是缺失资料或业务任务数量
              </dd>
            </div>
            <div>
              <dt>核查依据</dt>
              <dd>{response.reason_code ? reasons[response.reason_code] : '尚无实际尝试依据'}</dd>
            </div>
            {response.snapshot_id && (
              <div>
                <dt>最近成功快照</dt>
                <dd>
                  <code>{response.snapshot_id}</code>
                </dd>
              </div>
            )}
            {response.receipt_id && (
              <div>
                <dt>最近成功收据</dt>
                <dd>
                  <code>{response.receipt_id}</code>
                </dd>
              </div>
            )}
          </dl>
        ) : (
          <p>当前状态尚未确认，不用旧的成功或进行状态代替。</p>
        )}
        <p>
          重新读取仅查询已有记录，不发起来源采集。核查结束、来源收取与原始资料收取是独立时点；扫描返回不代表采集成功，也不证明股票历史、TTM或交易许可。
        </p>
      </RememberedMarketDetails>
    </div>
  );
}
