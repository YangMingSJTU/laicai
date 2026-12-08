import { ChevronDown, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import { monitorError } from './incident-monitor-api';
import { monitorLabels, monitorShortLabels as shortLabels } from './incident-monitor-labels';
import type { useIncidentMonitor } from './use-incident-monitor';
import './incident-monitor.css';

type State = ReturnType<typeof useIncidentMonitor>;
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
export function IncidentMonitorStatus({ status }: { status: State }) {
  const { query, response, pending, expired, attention } = status;
  const attempt = response?.attempt,
    commit = response?.last_commit;
  const currentCommit =
    response &&
    ['recorded', 'delivery_pending', 'source_unavailable'].includes(response.state) &&
    commit?.cycle === attempt?.cycle
      ? commit
      : null;
  return (
    <section
      className="incident-monitor"
      aria-label="本 API 异常监测"
      data-attention={attention}
      data-state={response?.state ?? 'unverified'}
    >
      <div className="incident-monitor-heading">
        <div>
          <h3>本 API 异常监测</h3>
          <p>
            {response
              ? monitorLabels[response.state]
              : pending
                ? '正在读取监测状态'
                : '当前监测状态待核对'}
          </p>
        </div>
        <Button
          size="small"
          variant="ghost"
          disabled={query.isFetching}
          onClick={() => void query.refetch()}
        >
          <RefreshCw size={13} className={query.isFetching ? 'spin' : undefined} />
          {query.isFetching ? '正在读取监测' : '刷新监测状态'}
        </Button>
      </div>
      {attempt && (
        <p aria-label="最近监测调用">
          最近调用 · 第 {attempt.cycle} 次 ·{' '}
          {stamp(attempt.finished_at ?? attempt.started_at ?? attempt.queued_at)} · 北京时间
        </p>
      )}
      {(query.isError || expired || pending) && (
        <p className="incident-monitor-notice" role="status">
          {query.isError
            ? monitorError(query.error)
            : expired
              ? '监测读取已过期，当前状态待核对；旧的启用、执行或提交状态不再作为当前依据。'
              : '尚未核对本 API 监测状态，不能用空历史判断监测已开启。'}
        </p>
      )}
      {response?.state === 'disabled' && (
        <p>仅表示当前提供页面的 API 没有启用异常监测；其他实例未知，已保留历史仍可独立读取。</p>
      )}
      <div className="incident-monitor-axes" aria-label="本轮监测两项结论">
        <p data-attention={currentCommit?.delivery_outcome === 'pending'}>
          <strong>来源事件投递</strong>
          <span>
            {currentCommit
              ? currentCommit.delivery_outcome === 'pending'
                ? '本轮仍有待收取事件'
                : '本轮可见已提交事件无待收取'
              : '本次尚无有效确认依据'}
          </span>
        </p>
        <p data-attention={currentCommit?.source_outcome === 'unavailable'}>
          <strong>其他来源采样</strong>
          <span>
            {currentCommit
              ? currentCommit.source_outcome === 'sampled'
                ? '本轮其他来源读取完成'
                : '本轮其他来源读取失败'
              : '本次尚无有效确认依据'}
          </span>
        </p>
      </div>
      {response?.state === 'busy' && (
        <p>本次没有取得平台监测事务锁，未证明新增投递、采样或提交；不推断其他实例在线。</p>
      )}
      {response?.state === 'failed' && (
        <p>
          本次调用未取得完成确认，不能判断是否已提交；旧提交不作本次成功依据，也不据此宣称事务已回滚。
        </p>
      )}
      {response?.state === 'late' && (
        <p>超过监测状态阈值；保留原调用阶段供核对，不把迟到改成业务任务失败。</p>
      )}
      <p className="incident-monitor-boundary">
        研究、注册策略观察与回测的来源投递，以及其余来源采样独立核对；仅描述当前提供接口的
        API，不是跨实例监控，也不属于 Worker 扫描组件。
        无待收取仅为本轮快照，不涵盖未提交事务、未来提交或完整历史，也不证明业务健康。历史、当前关注与知悉分别读取，互不扣减。
      </p>
      <details>
        <summary>
          查看本 API 监测依据
          <ChevronDown size={14} />
        </summary>
        {response ? (
          <dl>
            <div>
              <dt>查询范围</dt>
              <dd>{response.scope === 'fixture' ? 'TEST 隔离范围' : '真实范围'} · 仅本 API</dd>
            </div>
            <div>
              <dt>状态初始化</dt>
              <dd>{stamp(response.process_started_at)} · 北京时间</dd>
            </div>
            <div>
              <dt>读取 / 有效截止</dt>
              <dd>
                {stamp(response.checked_at)} — {stamp(response.valid_until)} · 北京时间
              </dd>
            </div>
            <div>
              <dt>最近调用</dt>
              <dd>
                {attempt
                  ? `第 ${attempt.cycle} 次 · ${shortLabels[attempt.outcome]}`
                  : '尚无调用依据'}
              </dd>
            </div>
            {attempt && (
              <>
                <div>
                  <dt>实际入队</dt>
                  <dd>{stamp(attempt.queued_at)} · 北京时间</dd>
                </div>
                <div>
                  <dt>实际进入执行</dt>
                  <dd>
                    {attempt.started_at ? (
                      <>{stamp(attempt.started_at)} · 北京时间</>
                    ) : (
                      '尚未进入，不编造开始时点'
                    )}
                  </dd>
                </div>
                <div>
                  <dt>返回确认</dt>
                  <dd>
                    {attempt.finished_at ? (
                      <>{stamp(attempt.finished_at)} · 北京时间</>
                    ) : (
                      '尚未返回，不编造完成时点'
                    )}
                  </dd>
                </div>
              </>
            )}
            <div>
              <dt>上次确认提交</dt>
              <dd>
                {commit ? (
                  <>
                    第 {commit.cycle} 次 · {stamp(commit.confirmed_at)} · 北京时间
                  </>
                ) : (
                  '本 API 尚无确认提交依据'
                )}
              </dd>
            </div>
            {commit && (
              <>
                <div>
                  <dt>提交所据检查</dt>
                  <dd>{stamp(commit.source_checked_at)} · 北京时间</dd>
                </div>
                <div>
                  <dt>该次其他来源采样</dt>
                  <dd>
                    {commit.source_outcome === 'sampled'
                      ? '该次来源读取完成；不是来源全正常'
                      : '该次来源读取失败；不是恢复'}
                  </dd>
                </div>
                <div>
                  <dt>该次来源投递</dt>
                  <dd>
                    {commit.delivery_outcome === 'pending'
                      ? '该次仍有待收取事件；不是读取失败'
                      : '该次可见已提交事件无待收取；不是当前追平保证'}
                  </dd>
                </div>
              </>
            )}
            <div>
              <dt>本 API 不透明标识</dt>
              <dd>
                <code>{response.observer_context}</code>
              </dd>
            </div>
            <div>
              <dt>监测边界</dt>
              <dd>
                每 {response.interval_seconds} 秒尝试，{response.stale_after_seconds}{' '}
                秒状态阈值；计划不是保证。确认时间不是数据库物理提交时点。状态内存不跨 API
                重启，history_complete=false。
              </dd>
            </div>
          </dl>
        ) : (
          <p className="incident-monitor-notice">当前没有经过核验且未过期的监测依据。</p>
        )}
      </details>
    </section>
  );
}
