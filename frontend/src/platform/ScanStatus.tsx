import { ChevronDown, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import { SCAN_COVERAGE, scansError, type ScanItem } from './scans-api';
import type { useScanStatus } from './use-scan-status';

const names: Record<ScanItem['key'], string> = {
  market_collection: '行情采集',
  registered_observation: '注册策略观察',
  market_research: '行情研究派发',
  fund_distributions: '基金分配采集',
  fund_profiles: '基金资料核查',
  fund_cash_sources: '基金现金资料核查',
  stock_profiles: '股票资料核查',
  stock_daily: '股票日线核查',
  backtest: '历史回测',
  prediction: '预测到期评价',
  corporate_action: '公司行动',
  account_valuation: '账户估值',
  account_comparison: '双侧比较',
  decision_window: '决策窗口',
  order_confirmation: '订单确认',
};
const scopes = { real: '真实范围', fixture: 'TEST 隔离范围', shared: '共享扫描（非私有任务结果）' };
const labels: Record<ScanItem['state'], string> = {
  fresh: '近期完成扫描',
  late: '扫描已超时',
  missing: '尚无扫描记录',
  invalid: '扫描记录异常',
  disabled: '组件已停用',
  not_scheduled: '本次范围未安排',
  pending: '尚未开始',
  running: '扫描进行中',
  failed: '扫描异常返回',
};
const outcomes = {
  returned: '本次扫描已返回，不代表业务任务成功。',
  dispatch_errors: '调用返回，部分发现、登记或调度失败；仍需核对，不表示扫描器抛出异常或业务成功。',
  raised: '本次扫描抛出异常；不伪造业务处理结果。',
};
type ScanStatusState = ReturnType<typeof useScanStatus>;
const needsAttention = (item: ScanItem) =>
  ['failed', 'late', 'missing', 'invalid'].includes(item.state) ||
  item.outcome === 'dispatch_errors';
function label(item: ScanItem) {
  if (item.reason_code === 'SCAN_CONFIGURATION_MISMATCH') return '配置不一致';
  if (item.outcome === 'dispatch_errors' && item.state === 'fresh')
    return '扫描已返回 · 部分处理失败';
  if (item.reason_code === 'COMPONENT_OTHER_SCOPE') return '属于真实范围，本次不读取';
  if (item.reason_code === 'REAL_SIMULATION_NOT_SCHEDULED') return '真实金融模拟未安排';
  if (item.reason_code === 'RESEARCH_ONLY_NOT_SCHEDULED') return '研究模式未安排金融扫描';
  return labels[item.state];
}
function stamp(value: string) {
  return (
    <time dateTime={value} title={value}>
      {new Intl.DateTimeFormat('zh-CN', {
        timeZone: 'Asia/Shanghai',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false,
      }).format(new Date(value))}
    </time>
  );
}
export function ScanStatus({ status }: { status: ScanStatusState }) {
  const { query, response, expired, attention } = status;
  const unavailable = query.isError || expired;
  const issues = response?.items.filter(needsAttention) ?? [];
  const counts = response
    ? {
        completed: response.items.filter(
          (item) => item.state === 'fresh' && item.outcome === 'returned',
        ).length,
        inProgress: response.items.filter(
          (item) => item.state === 'pending' || item.state === 'running',
        ).length,
        attention: issues.length,
        unscheduled: response.items.filter(
          (item) => item.state === 'disabled' || item.state === 'not_scheduled',
        ).length,
      }
    : null;
  return (
    <section className="sys-scans" aria-label="后台扫描状态" data-attention={attention}>
      <div className="sys-scans-heading">
        <h3>后台扫描</h3>
        <Button
          variant="ghost"
          size="small"
          disabled={query.isFetching}
          onClick={() => void query.refetch()}
        >
          <RefreshCw size={13} className={query.isFetching ? 'spin' : undefined} />
          {query.isFetching ? '正在读取扫描' : '刷新扫描状态'}
        </Button>
      </div>
      <dl className="sys-scans-summary" aria-label="后台扫描汇总">
        {(
          [
            ['completed', '近期完成'],
            ['inProgress', '待扫/进行中'],
            ['attention', '待核对'],
            ['unscheduled', '未安排'],
          ] as const
        ).map(([key, text]) => (
          <div key={key}>
            <dt>{text}</dt>
            <dd>{counts ? counts[key] : '—'}</dd>
          </div>
        ))}
      </dl>
      {!response && !unavailable && (
        <p className="sys-scans-unavailable" role="status">
          正在读取 {SCAN_COVERAGE.length} 项扫描范围；尚不能判断当前完成情况。
        </p>
      )}
      {response && (
        <>
          <p className="sys-scans-mode">
            {response.worker_mode === 'research_only'
              ? '后台记录为研究模式；本模式未安排金融扫描，不等于金融离线。'
              : response.worker_mode === 'full'
                ? '后台记录为完整模式；近期扫描不代表任务成功或持续在线。'
                : '尚无后台周期记录；不据此推断整个系统离线。'}
          </p>
          {response.scope === 'fixture' && (
            <p className="sys-scans-mode">
              仅读取隔离测试库自身的共享及金融扫描；不读取真实范围记录，共享扫描不等于 TEST
              私有任务成功。
            </p>
          )}
          {response.configuration_match === 'mismatch' && (
            <p className="sys-scans-unavailable" role="status">
              接口配置与后台记录不一致；当前接口开关不代表后台实际开关状态。
            </p>
          )}
          {!!issues.length && (
            <p className="sys-scans-issues">
              需核对：
              {issues
                .slice(0, 3)
                .map((item) => names[item.key])
                .join('、')}
              {issues.length > 3 ? '，另 ' + (issues.length - 3) + ' 项' : ''}。请展开查看实际记录。
            </p>
          )}
        </>
      )}
      {unavailable && (
        <p className="sys-scans-unavailable" role="status">
          {query.isError
            ? scansError(query.error)
            : '扫描读取已过期，当前状态待核对；请刷新，旧的完成或进行状态不再作为当前依据。'}
        </p>
      )}
      <details className="sys-scans-details">
        <summary>
          查看全部 {SCAN_COVERAGE.length} 项扫描与判定依据 <ChevronDown size={13} />
        </summary>
        <p>
          仅覆盖固定 {SCAN_COVERAGE.length} 项后台扫描；阈值 180 秒，每 60
          秒及返回窗口时重新读取。近期完成只表示扫描返回，待扫尚未开始；不代表任务成功、持续在线或整个系统健康，不生成恢复历史。
          共享扫描范围不授予金融操作或来源许可。
        </p>
        {response && (
          <p>
            周期开始{' '}
            {response.cycle_started_at ? (
              <>{stamp(response.cycle_started_at)} · 北京时间</>
            ) : (
              '未记录'
            )}
            ；读取于 {stamp(response.checked_at)} · 有效至 {stamp(response.expires_at)} · 北京时间
          </p>
        )}
        <dl className="sys-scans-components" aria-label={`${SCAN_COVERAGE.length} 项后台扫描状态`}>
          {SCAN_COVERAGE.map((key, index) => {
            const item = response?.items[index];
            return (
              <div
                key={key}
                data-state={item?.state ?? 'unverified'}
                data-attention={item ? needsAttention(item) : true}
              >
                <dt>
                  {names[key]}
                  {item && <span>{scopes[item.execution_scope]}</span>}
                </dt>
                <dd>
                  <strong>{item ? label(item) : unavailable ? '待核对' : '读取中'}</strong>
                  {item?.started_at && <p>实际开始 {stamp(item.started_at)} · 北京时间</p>}
                  {item?.last_scan && <p>实际完成 {stamp(item.last_scan)} · 北京时间</p>}
                  {item?.outcome ? (
                    <p>{outcomes[item.outcome]}</p>
                  ) : item?.state === 'pending' ? (
                    <p>本周期尚未开始此项扫描，未产生完成时间。</p>
                  ) : item?.state === 'running' || (item?.state === 'late' && item.started_at) ? (
                    <p>此项扫描尚未返回，不能把开始时间当作完成时间。</p>
                  ) : item?.state === 'late' ? (
                    <p>本周期此项尚无开始或完成记录。</p>
                  ) : null}
                </dd>
              </div>
            );
          })}
        </dl>
      </details>
    </section>
  );
}
