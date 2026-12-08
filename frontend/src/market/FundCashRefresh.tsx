import { ChevronDown, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import { FUND_CASH_YIELD_ID } from './fund-cash-yield-api';
import type { FundCashRefresh } from './fund-cash-refresh-api';
import { useFundCashRefresh } from './use-fund-cash-refresh';

const labels: Record<FundCashRefresh['state'], string> = {
  disabled: '本接口来源核查配置关闭',
  not_recorded: '等待首次来源核查记录',
  in_progress: '正在核查现金分配来源',
  unconfirmed: '上次来源核查未确认，自动重试已暂停',
  scheduled: '现金分配来源按计划核查',
  retry_wait: '上次来源核查未完成，等待重试',
  overdue: '来源核查计划已到期，待核对',
};
const reasons = {
  FUND_CASH_REFRESH_IN_PROGRESS: '本次尝试尚无确认结束记录，不代表已取得新来源。',
  FUND_CASH_REFRESH_PUBLISHED: '来源内容或检索覆盖发生变化，已关联新事实依据和收取收据。',
  FUND_CASH_REFRESH_UNCHANGED: '来源内容未变，首次事实时间保留，本次核查保存独立收据。',
  FUND_CASH_REFRESH_SOURCE_REJECTED: '来源未通过核验，不以旧成功代替本次结果。',
  FUND_CASH_REFRESH_ACCESS_WITHDRAWN: '资料展示权限已撤回，本次尝试不重新授予权限。',
  FUND_CASH_REFRESH_FAILED: '本次核查未完成；后台扫描返回不等于来源采集成功。',
};
const recoveryLabels = {
  scheduled: '已登记未来核查计划',
  due: '计划时点已到，待后台核验',
  consumed: '已按恢复许可开始新核查',
};
const stamp = (value: string | null) =>
  value === null
    ? '尚无记录'
    : `${new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'medium', hour12: false }).format(new Date(value))} · 北京时间`;

export function FundCashRefreshStatus({ disabled = false }: { disabled?: boolean }) {
  const status = useFundCashRefresh(FUND_CASH_YIELD_ID, disabled);
  if (disabled || status.withdrawn) return null;
  const { response, query } = status;
  const recovery = response?.recovery;
  return (
    <div className="fcy-refresh" aria-label="现金分配来源核查">
      <p className="fcy-refresh-summary" role="status" aria-label="来源核查状态">
        <span data-state={response?.state ?? 'unavailable'}>
          {response
            ? recovery && response.state === 'unconfirmed'
              ? '来源核查等待新结果'
              : labels[response.state]
            : status.checking
              ? '正在读取来源核查状态'
              : '来源核查状态待确认'}
        </span>
        <span>
          {response?.last_success_at
            ? `最近成功 ${stamp(response.last_success_at)}`
            : response
              ? '尚无成功核查记录'
              : '分配率与价格依据独立核验'}
        </span>
      </p>
      {recovery && (
        <p className="fcy-recovery-summary" aria-label="恢复计划">
          <span aria-label="原核查结果">原核查结果仍未确认</span>
          <span>
            <strong>{recoveryLabels[recovery.state]}</strong>
            {' · '}
            <time dateTime={recovery.consumed_at ?? recovery.next_attempt_at}>
              {stamp(recovery.consumed_at ?? recovery.next_attempt_at)}
            </time>
          </span>
        </p>
      )}
      <details className="fcy-evidence fcy-refresh-details">
        <summary>
          展开来源核查记录与计划
          <ChevronDown size={14} aria-hidden="true" />
        </summary>
        <Button
          variant="ghost"
          size="small"
          onClick={() => void query.refetch()}
          disabled={status.checking}
        >
          <RefreshCw size={13} className={status.checking ? 'spin' : undefined} />
          重新读取核查状态
        </Button>
        {response ? (
          <dl>
            <div>
              <dt>本接口采集配置</dt>
              <dd>{response.collection_enabled ? '已开启' : '已关闭'}；不证明后台配置或在线</dd>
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
                {response.outcome === 'in_progress' ? (
                  recovery ? (
                    recovery.state === 'consumed' ? (
                      '本次新核查尚无确认结果；原核查的恢复登记不代表本次成功。'
                    ) : (
                      '原尝试不会自动重试；独立恢复计划见下方，计划到点仍需后台重新核验。'
                    )
                  ) : (
                    '上次尝试尚无确认结果，未安排自动重试；需先核实原进程和登记结果。'
                  )
                ) : response.next_attempt_at ? (
                  <>
                    <time dateTime={response.next_attempt_at}>
                      {stamp(response.next_attempt_at)}
                    </time>
                    ；仅是计划，不是执行保证
                  </>
                ) : (
                  '尚无计划'
                )}
              </dd>
            </div>
            {response.current_attempt_id && (
              <div>
                <dt>当前核查标识</dt>
                <dd>
                  <code>{response.current_attempt_id}</code>
                </dd>
              </div>
            )}
            {recovery && (
              <>
                <div>
                  <dt>恢复登记标识</dt>
                  <dd>
                    <code>{recovery.request_id}</code>
                  </dd>
                </div>
                <div>
                  <dt>原核查标识与开始</dt>
                  <dd className="fcy-refresh-paired">
                    <code>{recovery.original_attempt_id}</code>
                    <time dateTime={recovery.original_attempt_at}>
                      {stamp(recovery.original_attempt_at)}
                    </time>
                  </dd>
                </div>
                <div>
                  <dt>恢复登记时间</dt>
                  <dd>
                    <time dateTime={recovery.approved_at}>{stamp(recovery.approved_at)}</time>
                  </dd>
                </div>
                <div>
                  <dt>独立恢复计划时点</dt>
                  <dd>
                    <time dateTime={recovery.next_attempt_at}>
                      {stamp(recovery.next_attempt_at)}
                    </time>
                    ；仅是计划，不是执行保证
                  </dd>
                </div>
                {recovery.consumed_at && (
                  <div>
                    <dt>恢复许可使用时间与新核查</dt>
                    <dd className="fcy-refresh-paired">
                      <time dateTime={recovery.consumed_at}>{stamp(recovery.consumed_at)}</time>
                      <code>{recovery.new_attempt_id}</code>
                    </dd>
                  </div>
                )}
                <div>
                  <dt>恢复状态边界</dt>
                  <dd>
                    这里只展示登记与使用记录，不证明原进程已退出、后台在线或当前可以执行；到点仍需后台重新核验。原核查的未知结果不会改写为成功。
                  </dd>
                </div>
              </>
            )}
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
                <dt>最近成功来源快照</dt>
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
          <p className="fcy-boundary">当前状态未确认，不沿用旧成功或进行状态。</p>
        )}
        <p className="fcy-boundary">
          此处只读取本机记录，不触发外部采集。来源核查成功不代表分配率已经重新计算；行情日期、经济覆盖和支付状态仍需独立核验。
        </p>
      </details>
    </div>
  );
}
