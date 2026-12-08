import { useQuery } from '@tanstack/react-query';
import { ArrowLeft, LockKeyhole } from 'lucide-react';
import { Button } from '../components/ui/button';
import { ReadonlyFields, WorkspaceNotice, WorkspaceSection } from './WorkspaceParts';
import { getMarketRule, type MarketRuleTarget } from './market-rule-api';
import { strategyWorkspaceUrl } from './strategy-links';
import './workspace.css';
import './market-rule-focus.css';

const stamp = (value: string) =>
  new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    dateStyle: 'medium',
    timeStyle: 'medium',
    hour12: false,
  }).format(new Date(value));
const number = (value: string | null) =>
  value === null
    ? '—'
    : Number(value).toLocaleString('zh-CN', { minimumFractionDigits: 3, maximumFractionDigits: 6 });
export function MarketRuleFocus({ onBack, ...target }: MarketRuleTarget & { onBack?: () => void }) {
  const query = useQuery({
    queryKey: ['market-rule-focus', target.instrumentId, target.scope, target.context ?? null],
    queryFn: ({ signal }) => getMarketRule(target, signal),
    retry: false,
    staleTime: 0,
    refetchOnMount: 'always',
    refetchOnWindowFocus: true,
  });
  // Historical context is fixed, but a fresh access refusal must never reuse it.
  const data = !query.isError && !query.isFetching ? query.data : undefined;
  return (
    <div className="strategy-workspace market-rule-focus">
      <div className="mrf-navigation">
        {onBack && (
          <Button variant="link" size="small" onClick={onBack}>
            <ArrowLeft size={14} />
            返回当前品种
          </Button>
        )}
        <a className="mrf-workspace-link" href={strategyWorkspaceUrl()}>
          打开策略工作区
        </a>
      </div>
      <div className="sw-page-heading">
        <div>
          <span className="eyebrow">MARKET RULE / 固定观察规则</span>
          <h1>双均线趋势观察</h1>
          <p>说明市场页这一次判断，而不是打开另一份策略草稿。</p>
        </div>
        <span className="sw-safety-label">
          <LockKeyhole size={15} />
          只读 · 不自动交易
        </span>
      </div>
      <WorkspaceSection
        title="规则与所选观察"
        description="固定 MA5 / MA20 价格关系；不是注册发布、预测目标或账户收益。"
      >
        <p className="mrf-context-label">
          {target.scope === 'fixture' ? '工程夹具 · 非真实行情' : '真实数据读取范围'} ·{' '}
          {target.instrumentId}
        </p>
        {!data ? (
          <WorkspaceNotice
            title={query.isError ? '指定规则或观察不可读取' : '正在核对所选观察'}
            error={query.isError}
            pending={!query.isError}
            retry={query.isError ? () => void query.refetch() : undefined}
          >
            {query.isError
              ? '服务未允许读取，或响应与链接上下文不一致；未回退到最新观察、其他策略或演示数值。'
              : '只读取链接指定的品种与上下文，不查最新判断兜底。'}
          </WorkspaceNotice>
        ) : (
          <>
            <div className="mrf-summary">
              <div>
                <span>所选判断</span>
                <strong>
                  {data.observation
                    ? data.observation.status === 'bullish'
                      ? '偏多'
                      : '中性'
                    : '尚无有效判断'}
                </strong>
                <small>
                  {data.observation
                    ? `${data.observation.decision_date} · ${data.observation.kind === 'formal' ? '正式观察' : '初始化'}`
                    : '仅查看固定规则，不补造观察'}
                </small>
              </div>
              <dl>
                <div>
                  <dt>MA5</dt>
                  <dd>{number(data.observation?.ma5 ?? null)}</dd>
                </div>
                <div>
                  <dt>MA20</dt>
                  <dd>{number(data.observation?.ma20 ?? null)}</dd>
                </div>
              </dl>
            </div>
            <p className="mrf-rule">{data.rule}</p>
            {data.observation && (
              <p className="sw-note">
                实际生成于{' '}
                <time dateTime={data.observation.observed_at}>
                  {stamp(data.observation.observed_at)}
                </time>{' '}
                · 所选历史依据，不表示当前新鲜度。
              </p>
            )}
            <details className="mrf-details">
              <summary>展开输入口径与完整标识</summary>
              <ReadonlyFields
                fields={[
                  ['策略实现版本', data.strategy_version_id],
                  ['适用品种', data.instrument_id],
                  ['输入要求', '连续、已完成日线；至少 20 条不复权收盘价'],
                  ['观察输出', '仅偏多 / 中性，不预测未来路径或概率'],
                  ['行情上下文', data.view_context?.id ?? '未指定行情上下文'],
                  ['行情快照', data.view_context?.snapshot_id ?? '—'],
                  ['行情截至', data.view_context ? stamp(data.view_context.quote_cutoff) : '—'],
                  ['观察记录', data.observation?.id ?? '—'],
                  ['观察原输入快照', data.observation?.snapshot_id ?? '—'],
                  ['输入指纹', data.observation?.input_hash ?? '—'],
                  ['原任务', data.observation?.run_id ?? '—'],
                ]}
              />
              <ul>
                {data.limitations.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </details>
          </>
        )}
      </WorkspaceSection>
    </div>
  );
}
