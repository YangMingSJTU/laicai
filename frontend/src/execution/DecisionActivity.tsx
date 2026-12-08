import { useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import type { AccountDetail, AccountScope } from './accounts-api';
import { quantity, stamp } from './account-format';
import {
  DecisionApiError,
  decisionError,
  getDecisions,
  type CurrentDecisionSchedule,
  type DecisionHistory,
  type DecisionRecord,
} from './decisions-api';
import './decision-activity.css';

const scheduleLabels = {
  waiting: '等待后台检查',
  waiting_input: '等待正式输入',
  submitted: '已提交决策订单',
  no_trade: '本次无需交易',
  missed: '已错过本次窗口',
  blocked: '决策被阻断',
  superseded: '已被后续登记替代',
  coverage_missing: '后续覆盖不足',
};
const reasons = {
  TARGET_ALREADY_MET: '目标仓位已满足',
  CASH_RESERVE_LIMIT: '现金储备约束',
  BELOW_LOT_SIZE: '不足最小交易单位',
};
function resultReason(record: DecisionRecord) {
  return record.kind === 'submitted'
    ? '已生成并提交订单，尚不代表成交'
    : reasons[record.reason_code!];
}
function DecisionEvidence({ item }: { item: DecisionRecord }) {
  const source = item.source;
  const registered = source.registered_observation;
  return (
    <details className="da-evidence">
      <summary>展开本次消费依据</summary>
      <p className="sa-muted">
        仅显示本次保存的原始来源编号，不借用最新观察补齐旧记录。参考目标用于决策，不是收益或执行价格。
      </p>
      <dl className="sa-details">
        <div>
          <dt>{item.kind === 'no_trade' ? '消费回执指纹' : '提交事实指纹'}</dt>
          <dd>{item.id}</dd>
        </div>
        <div>
          <dt>当时账户修订号（非决策计数）</dt>
          <dd>{item.account_revision}</dd>
        </div>
        <div>
          <dt>对应窗口</dt>
          <dd>{item.window_id ?? '手动 TEST 提交，未绑定自动窗口'}</dd>
        </div>
        <div>
          <dt>对应订单</dt>
          <dd>{item.order_id ?? '本次未生成订单'}</dd>
        </div>
        <div>
          <dt>当次输入快照</dt>
          <dd>{source.snapshot_id}</dd>
        </div>
        <div>
          <dt>当次交易日历</dt>
          <dd>{source.calendar_id}</dd>
        </div>
        <div>
          <dt>原始来源观察</dt>
          <dd>{source.observation_id}</dd>
        </div>
        <div>
          <dt>参考目标仓位（比例）</dt>
          <dd>{quantity(source.target_weight)}</dd>
        </div>
        <div>
          <dt>来源观察时点</dt>
          <dd>{stamp(source.source_observed_at)}</dd>
        </div>
        <div>
          <dt>决策生成时点</dt>
          <dd>{stamp(source.decision_generated_at)}</dd>
        </div>
        <div>
          <dt>输入截止时点</dt>
          <dd>{stamp(source.input_cutoff)}</dd>
        </div>
        <div>
          <dt>处理原因码</dt>
          <dd>{item.reason_code ?? '已提交订单'}</dd>
        </div>
        {registered ? (
          <>
            <div>
              <dt>当次注册策略观察</dt>
              <dd>{registered.id}</dd>
            </div>
            <div>
              <dt>原发布任务 / 尝试</dt>
              <dd>
                {registered.run_id} · 第 {registered.attempt} 次
              </dd>
            </div>
            <div>
              <dt>当时研究实例修订号</dt>
              <dd>{registered.instance_revision}</dd>
            </div>
            <div>
              <dt>观察生成 / 登记时间</dt>
              <dd>
                {stamp(registered.generated_at)}
                <br />
                {stamp(registered.recorded_at)}
              </dd>
            </div>
            <div>
              <dt>观察有效截止</dt>
              <dd>{stamp(registered.valid_until)}</dd>
            </div>
            <div>
              <dt>观察输入指纹</dt>
              <dd>{registered.input_hash}</dd>
            </div>
            <div>
              <dt>观察输出指纹</dt>
              <dd>{registered.result_hash}</dd>
            </div>
            <div>
              <dt>观察契约指纹</dt>
              <dd>{registered.contract_hash}</dd>
            </div>
          </>
        ) : (
          <div>
            <dt>注册观察</dt>
            <dd>原记录未保存注册观察，不补造最新观察。</dd>
          </div>
        )}
      </dl>
    </details>
  );
}
function Schedule({
  schedule,
  account,
}: {
  schedule: CurrentDecisionSchedule | null;
  account: AccountDetail;
}) {
  return (
    <div className="da-schedule">
      <div className="sa-row">
        <h3>下一窗口与后台检查</h3>
        <span className="sa-status">{schedule ? scheduleLabels[schedule.status] : '尚未登记'}</span>
      </div>
      <p className="sa-muted">
        期望运行不代表后台已在线。恢复只登记窗口，后台需取得正式输入后才会决定是否下单。
      </p>
      {schedule ? (
        <>
          {(account.archived || account.desired_state !== 'running') && (
            <p className="sa-warning">
              账户
              {account.archived
                ? '已归档'
                : account.desired_state === 'stopped'
                  ? '已永久停止'
                  : '已暂停'}
              ，已登记窗口不会产生新订单；锁定订单仍按原流程确认。
            </p>
          )}
          {schedule.status === 'waiting' &&
            account.desired_state === 'running' &&
            !account.archived && (
              <p className="sa-warning">窗口已登记，等待后台检查；尚不能据此确认后台正在运行。</p>
            )}
          {['blocked', 'waiting_input', 'missed', 'coverage_missing'].includes(schedule.status) && (
            <p className="sa-warning">
              此窗口尚无已消费结果；等待输入、阻断或错过窗口都不等于策略选择不交易。
            </p>
          )}
          {schedule.successor_reason_code === 'NEXT_COVERAGE_MISSING' && (
            <p className="sa-warning">后续日历覆盖不足，暂未登记新窗口；上次处理结果仍保留。</p>
          )}
          <dl className="da-next-metrics">
            <div>
              <dt>决策收盘</dt>
              <dd>{stamp(schedule.decision_close)}</dd>
            </div>
            <div>
              <dt>后台最近检查</dt>
              <dd>{schedule.last_checked_at ? stamp(schedule.last_checked_at) : '尚未扫描'}</dd>
            </div>
            <div>
              <dt>下次计划检查</dt>
              <dd>{schedule.next_check_at ? stamp(schedule.next_check_at) : '暂无计划'}</dd>
            </div>
          </dl>
          <details>
            <summary>查看登记与处理依据</summary>
            <dl className="sa-details">
              <div>
                <dt>登记标识</dt>
                <dd>{schedule.epoch}</dd>
              </div>
              <div>
                <dt>窗口标识</dt>
                <dd>{schedule.id}</dd>
              </div>
              <div>
                <dt>决策窗口</dt>
                <dd>
                  {stamp(schedule.window_start)} — {stamp(schedule.window_end)}
                </dd>
              </div>
              <div>
                <dt>执行开盘 / 收盘</dt>
                <dd>
                  {stamp(schedule.opens_at)}
                  <br />
                  {stamp(schedule.execution_closes_at)}
                </dd>
              </div>
              <div>
                <dt>窗口处理原因</dt>
                <dd>{schedule.reason_code ?? '无'}</dd>
              </div>
              <div>
                <dt>后续登记原因</dt>
                <dd>{schedule.successor_reason_code ?? '无'}</dd>
              </div>
              <div>
                <dt>窗口关联订单</dt>
                <dd>{schedule.order_id ?? '尚无订单'}</dd>
              </div>
            </dl>
          </details>
        </>
      ) : (
        <p className="sa-empty-line">尚未登记后续决策窗口；账户状态本身不代表会自动产生订单。</p>
      )}
    </div>
  );
}
function DecisionActivityView({ account, scope }: { account: AccountDetail; scope: AccountScope }) {
  const query = useQuery({
    queryKey: ['service', 'account-decisions', scope, account.id, account.binding_hash],
    queryFn: ({ signal }) => getDecisions(account, scope, signal),
    refetchInterval: 60_000,
    refetchOnWindowFocus: false,
    retry: false,
  });
  const [pages, setPages] = useState<DecisionHistory[] | null>(null);
  const [pageError, setPageError] = useState<unknown>(null);
  const [appending, setAppending] = useState(false);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  const withdrawn = [query.error, pageError].some(
    (error) => error instanceof DecisionApiError && [403, 404].includes(error.status),
  );
  const head = withdrawn ? undefined : query.data;
  const history = head ? (pages ?? [head]) : [];
  const first = history[0];
  const last = history[history.length - 1];
  const records = history.flatMap((page) => page.items);
  const latest = head?.items[0];
  const newHistory =
    pages &&
    head &&
    Object.keys(head.watermarks).some(
      (key) =>
        head.watermarks[key as keyof DecisionHistory['watermarks']] !==
        pages[0].watermarks[key as keyof DecisionHistory['watermarks']],
    );
  const retryPage =
    pageError &&
    !(
      pageError instanceof DecisionApiError &&
      ([403, 404, 409, 422].includes(pageError.status) ||
        [
          'DECISION_RESPONSE_INVALID',
          'DECISION_HISTORY_CONTEXT_MISMATCH',
          'DECISION_RECEIPT_INVALID',
          'INVALID_DECISION_CURSOR',
        ].includes(pageError.code))
    );
  const refresh = async () => {
    controller.current?.abort();
    setAppending(false);
    const result = await query.refetch();
    if (result.isSuccess) {
      setPages(null);
      setPageError(null);
    }
  };
  const append = async () => {
    if (!head || !last?.next_cursor || !last.items.length || appending || query.isFetching) return;
    const frozen = history;
    setPages(frozen);
    setPageError(null);
    setAppending(true);
    const abort = new AbortController();
    controller.current = abort;
    try {
      const result = await getDecisions(account, scope, abort.signal, {
        cursor: last.next_cursor,
        first: frozen[0],
        last: last.items[last.items.length - 1],
        seenIds: records.map((record) => record.id),
      });
      if (!abort.signal.aborted) setPages([...frozen, result]);
    } catch (error) {
      if (!abort.signal.aborted) setPageError(error);
    } finally {
      if (!abort.signal.aborted) setAppending(false);
    }
  };
  return (
    <section className="panel sa-section da-section" aria-label="决策活动">
      <div className="sa-row">
        <div>
          <h2>决策活动</h2>
          <p className="sa-muted">已消费结果与下一窗口分开保留 · 每 60 秒核验</p>
        </div>
        <Button
          variant="outline"
          size="small"
          disabled={query.isFetching || appending}
          onClick={() => void refresh()}
        >
          <RefreshCw size={14} /> 刷新决策
        </Button>
      </div>
      {(query.isError || Boolean(pageError)) && (
        <div className="sa-notice sa-error" role="alert">
          {decisionError(pageError ?? query.error)}
          {head && (
            <p>以下为旧读取记录，不代表当前状态；截至 {stamp(head.checked_at)}，未补造新结果。</p>
          )}
          <Button
            variant="outline"
            size="small"
            disabled={query.isFetching || appending}
            onClick={() => (retryPage && head ? void append() : void refresh())}
          >
            重试决策区块
          </Button>
        </div>
      )}
      {query.isPending ? (
        <p className="sa-empty-line" role="status">
          正在读取已保存的决策活动，不根据订单数量猜测是否处理…
        </p>
      ) : head ? (
        <>
          <p className="da-read-time">
            读取截至 {stamp(head.checked_at)}
            {query.isFetching ? ' · 正在核验，以下保留上次读取状态' : ' · 不代表后台持续在线'}
          </p>
          <article className="da-latest" aria-label="最近完成决策">
            <p className="sa-eyebrow">最近完成的消费结果</p>
            {latest ? (
              <>
                <div className="sa-row">
                  <h3>{latest.kind === 'submitted' ? '已提交订单' : '本次无需下单'}</h3>
                  <span className="da-result-kind">
                    {latest.kind === 'submitted' ? '订单已登记' : '已处理 · 无订单'}
                  </span>
                </div>
                <p className="da-result-reason">{resultReason(latest)}</p>
                <dl className="da-result-metrics">
                  <div>
                    <dt>对应决策收盘</dt>
                    <dd>{stamp(latest.decision_close)}</dd>
                  </div>
                  <div>
                    <dt>实际消费时间</dt>
                    <dd>{stamp(latest.processed_at)}</dd>
                  </div>
                </dl>
                {latest.kind === 'no_trade' && (
                  <p className="sa-muted">
                    不生成订单或移动资金，不表示零收益，也不会增加财务修订号。
                  </p>
                )}
                <DecisionEvidence item={latest} />
              </>
            ) : (
              <p className="sa-empty-line">尚无已完成的消费结果；无记录不等于策略选择不交易。</p>
            )}
          </article>
          <Schedule schedule={head.current_schedule} account={account} />
          <details className="da-history">
            <summary>展开已完成决策历史 · 已读取 {records.length} 条</summary>
            {newHistory && (
              <p className="sa-warning">
                已核验到较新的状态；历史列表仍保持原固定水位。点击“刷新决策”后更新列表。
              </p>
            )}
            <p className="sa-muted">
              历史读取截至 {stamp(first.checked_at)}
              ；翻页不混入之后的处理结果，以下不包含未消费的阻断或错过窗口。
            </p>
            {records.length ? (
              <ol className="da-records">
                {records.map((item) => (
                  <li key={item.id}>
                    <div className="sa-row">
                      <strong>{item.kind === 'submitted' ? '已提交订单' : '无需下单'}</strong>
                      <span>{stamp(item.decision_close)}</span>
                    </div>
                    <p>{resultReason(item)}</p>
                    <p className="sa-muted">实际消费 {stamp(item.processed_at)}</p>
                    <DecisionEvidence item={item} />
                  </li>
                ))}
              </ol>
            ) : (
              <p className="sa-empty-line">当前固定水位没有已完成决策。</p>
            )}
            {last.next_cursor && (
              <Button
                variant="outline"
                size="small"
                disabled={appending || query.isFetching}
                onClick={() => void append()}
              >
                {appending ? '正在读取…' : '再加载 10 条决策'}
              </Button>
            )}
            <details>
              <summary>查看固定水位与限制</summary>
              <dl className="sa-details">
                <div>
                  <dt>财务事实水位</dt>
                  <dd>
                    {first.watermarks.account_revision} ·{' '}
                    {first.watermarks.last_fact_id ?? '无事实'}
                  </dd>
                </div>
                <div>
                  <dt>无需下单回执水位</dt>
                  <dd>{first.watermarks.receipt_sequence}</dd>
                </div>
                <div>
                  <dt>固定状态指纹</dt>
                  <dd>{first.watermarks.state_hash}</dd>
                </div>
              </dl>
              <ul className="sa-muted">
                {first.limitations.map((limitation) => (
                  <li key={limitation}>{limitation}</li>
                ))}
              </ul>
            </details>
          </details>
        </>
      ) : null}
    </section>
  );
}
export function DecisionActivity(props: { account: AccountDetail; scope: AccountScope }) {
  return (
    <DecisionActivityView
      key={`${props.scope}:${props.account.id}:${props.account.binding_hash}`}
      {...props}
    />
  );
}
