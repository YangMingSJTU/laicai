import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, ChevronDown, LockKeyhole, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import { PredictionTargetSummary } from './PredictionTargetFields';
import { ReadonlyFields, WorkspaceNotice } from './WorkspaceParts';
import {
  getFocusedRelease,
  validReleaseFocusTarget,
  type ReleaseFocusTarget,
} from './release-focus-api';
import './workspace.css';
import './release-focus.css';
import { ReleaseResults } from './ReleaseResults';
import type { ReleaseReportTarget } from './strategy-links';

type Props = ReleaseFocusTarget & {
  onBack?: () => void;
  report?: ReleaseReportTarget;
  onReportChange?: (report: ReleaseReportTarget | null) => void;
};
const algorithm = { 'dual-ma': '双均线趋势', 'price-momentum': '价格动量' };
function stamp(value: string) {
  return (
    <time dateTime={value} title={value}>
      {new Intl.DateTimeFormat('zh-CN', {
        timeZone: 'Asia/Shanghai',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false,
      }).format(new Date(value))}{' '}
      · 北京时间
    </time>
  );
}
export function ReleaseFocus(props: Props) {
  return (
    <ExactRelease key={`${props.releaseId}:${props.scope}:${props.instrumentId}`} {...props} />
  );
}
function ExactRelease({ releaseId, scope, instrumentId, onBack, report, onReportChange }: Props) {
  const client = useQueryClient();
  const target = { releaseId, scope, instrumentId };
  const valid = validReleaseFocusTarget(target);
  const query = useQuery({
    queryKey: ['release-focus', releaseId, scope, instrumentId],
    queryFn: async ({ signal, queryKey }) => {
      try {
        return await getFocusedRelease(target, signal);
      } catch (error) {
        if (!signal.aborted) {
          // This read-only namespace contains neither drafts nor write commands.
          for (const cached of client.getQueryCache().findAll({ queryKey })) {
            if (
              cached.queryKey.length !== queryKey.length ||
              cached.queryKey.some((key, index) => key !== queryKey[index])
            )
              void cached.cancel({ silent: true, revert: false });
            cached.setState({
              data: undefined,
              dataUpdatedAt: 0,
              status: 'error',
              error: error as Error,
              fetchStatus: 'idle',
            });
          }
        }
        throw error;
      }
    },
    enabled: valid,
    retry: false,
    staleTime: 0,
    refetchOnMount: 'always',
    refetchOnWindowFocus: 'always',
  });
  const release = valid && !query.isError ? query.data : undefined;
  return (
    <div
      className="release-focus"
      data-release-focus-release={releaseId}
      data-release-focus-instrument={instrumentId}
      data-release-focus-scope={scope}
      data-release-focus-state={
        !valid || query.isError ? 'unavailable' : query.isFetching || !release ? 'pending' : 'ready'
      }
    >
      <div className="rf-toolbar">
        {onBack && (
          <Button variant="link" size="small" onClick={onBack}>
            <ArrowLeft size={14} />
            返回上一页
          </Button>
        )}
        {valid && (
          <Button
            variant="ghost"
            size="small"
            disabled={query.isFetching}
            onClick={() => void query.refetch()}
          >
            <RefreshCw size={14} className={query.isFetching ? 'spin' : undefined} />
            {query.isFetching ? '正在读取版本' : '刷新发布版本'}
          </Button>
        )}
      </div>
      {!valid ? (
        <WorkspaceNotice title="发布版本链接无效" error>
          发布版本、品种与数据范围必须明确匹配；未读取其他版本或草稿。
        </WorkspaceNotice>
      ) : query.isError ? (
        <WorkspaceNotice title="指定发布版本不可读取" error>
          读取未通过核验或服务暂不可用，已撤下旧版本内容；不会回退到最新草稿、其他发布或演示配置。
        </WorkspaceNotice>
      ) : !release ? (
        <WorkspaceNotice title="正在读取指定发布版本" pending>
          仅核对链接对应的不可变发布，不查找最新草稿或替代版本。
        </WorkspaceNotice>
      ) : (
        <>
          <section className="panel rf-overview" aria-label="精确发布概览">
            <div className="rf-title-row">
              <div>
                <span className="eyebrow">STRATEGY RELEASE / 固定发布</span>
                <h1>{release.config.name}</h1>
                <p className="rf-hypothesis">{release.config.hypothesis}</p>
              </div>
              <span className="rf-readonly">
                <LockKeyhole size={15} />
                只读发布
              </span>
            </div>
            <div className="rf-badges">
              <span className="badge badge-blue">发布版本 v{release.version}</span>
              <span className="badge badge-neutral">{algorithm[release.config.algorithm_id]}</span>
              {release.archived && <span className="badge badge-neutral">已归档 · 只读</span>}
            </div>
            <dl className="rf-core">
              <div>
                <dt>适用品种</dt>
                <dd>{instrumentId}</dd>
              </div>
              <div>
                <dt>原发布时间</dt>
                <dd>{stamp(release.published_at)}</dd>
              </div>
              <div>
                <dt>输出</dt>
                <dd>方向与目标权重</dd>
              </div>
            </dl>
            <p className="rf-scope">
              {scope === 'fixture' ? 'TEST 合成范围 · 非真实市场结果' : '真实范围 · 精确发布只读'}
            </p>
            <p className="rf-boundary">
              显示本发布冻结的研究配置，不代表账户在线、已成交或取得收益；不授予预测发行或模拟交易权限。
            </p>
          </section>
          <ReleaseResults
            key={`${release.id}:${release.config_hash}:${release.code_hash}`}
            release={release}
            report={report}
            onReportChange={onReportChange}
          />
          <section
            id="release-configuration"
            className="panel rf-configuration"
            aria-label="发布配置与依据"
          >
            <h2>冻结配置与发布依据</h2>
            <p className="rf-caption">参数与口径属于这个固定发布；后来的草稿修改不会改变它。</p>
            <details>
              <summary>
                展开冻结配置与发布依据
                <ChevronDown size={15} />
              </summary>
              <div className="rf-detail-body">
                <section>
                  <h3>算法参数</h3>
                  <ReadonlyFields
                    fields={
                      release.config.algorithm_id === 'dual-ma'
                        ? [
                            ['短均线周期', `${release.config.parameters.fast_period} 个交易日`],
                            ['长均线周期', `${release.config.parameters.slow_period} 个交易日`],
                          ]
                        : [
                            ['观察间隔', `${release.config.parameters.lookback} 个交易间隔`],
                            ['动量阈值（比例）', String(release.config.parameters.threshold_ratio)],
                          ]
                    }
                  />
                </section>
                <section>
                  <h3>输入与调度</h3>
                  <ReadonlyFields
                    fields={[
                      ['输入频率', '日频 · 已完成收盘价'],
                      ['最少历史样本', `${release.config.minimum_history} 个交易日`],
                      ['交易日历', '品种已核验日历'],
                      ['触发等待', `收盘后 ${release.config.timing.delay_minutes} 分钟`],
                      ['运行截止', `收盘后 ${release.config.timing.deadline_minutes} 分钟`],
                      ['最大数据延迟', `${release.config.timing.max_data_delay_sessions} 个交易日`],
                    ]}
                  />
                  <p className="rf-caption">以上是发布计划，不是本次已运行或后台在线的证明。</p>
                </section>
                <section>
                  <h3>风险与交易映射</h3>
                  <ReadonlyFields
                    fields={[
                      ['最大持仓权重', release.config.risk.max_position_weight],
                      ['最低现金比例', release.config.risk.min_cash_weight],
                      ['比例单位', '1 = 100%'],
                      ['交易映射', '偏多时受限做多，其余持有现金；下一合法开盘执行'],
                    ]}
                  />
                  <p className="rf-caption">
                    仅为冻结映射，不表示已允许开户、已提交订单或一定成交。
                  </p>
                </section>
                <section>
                  <h3>预测目标</h3>
                  <PredictionTargetSummary target={release.config.prediction_target} />
                </section>
                {release.config.note && (
                  <section>
                    <h3>研究说明</h3>
                    <p className="rf-note">{release.config.note}</p>
                  </section>
                )}
                <section>
                  <h3>发布追溯</h3>
                  <ReadonlyFields
                    fields={[
                      ['发布 ID', <code>{release.id}</code>],
                      ['策略版本标识', <code>{release.strategy_version_id}</code>],
                      ['原草稿 ID', <code>{release.draft_id}</code>],
                      ['发布时草稿修订', String(release.draft_revision)],
                      ['配置指纹', <code>{release.config_hash}</code>],
                      ['代码指纹', <code>{release.code_hash}</code>],
                    ]}
                  />
                  <p className="rf-caption">
                    这里只核验引用与配置关系，不重算策略输出或账户业绩。归档标记是当前可见性，不改写原发布内容。
                  </p>
                </section>
              </div>
            </details>
          </section>
        </>
      )}
    </div>
  );
}
