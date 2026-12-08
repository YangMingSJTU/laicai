import { restorePreviewMode } from '../platform/restore-preview-mode';
import { useQuery } from '@tanstack/react-query';
import { Button } from '../components/ui/button';
import { getRelease, StrategyApiError } from './api';
import { ReleasePredictions } from './PredictionPanel';
import type { PredictionScope } from './prediction-api';
import { WorkspaceNotice, WorkspaceSection } from './WorkspaceParts';
import './workspace.css';

export function PredictionFocus({
  releaseId,
  scope,
  mode,
}: {
  releaseId: string;
  scope: PredictionScope;
  mode: 'real' | 'fixture';
}) {
  const query = useQuery({
    enabled: !restorePreviewMode,
    queryKey: ['prediction-focus', releaseId, scope, mode],
    queryFn: ({ signal }) => getRelease(releaseId, signal),
    retry: false,
    staleTime: 0,
    refetchOnMount: 'always',
    refetchOnWindowFocus: true,
  });
  const url = new URL(window.location.href);
  for (const key of ['prediction_release', 'prediction_scope', 'prediction_mode'])
    url.searchParams.delete(key);
  url.searchParams.set('page', 'strategies');
  url.hash = '';
  const back = `${url.pathname}${url.search}`;
  const release = query.isError ? undefined : query.data;
  const identity = release?.config.instrument_ids[0];
  const matching =
    typeof identity === 'string' &&
    /^[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}$/.test(identity) &&
    identity.length <= 64 &&
    (mode === 'fixture' ? identity.startsWith('TEST:') : !identity.startsWith('TEST:'));
  if (restorePreviewMode)
    return (
      <WorkspaceSection title="策略预测记录" description="恢复副本中的功能范围">
        <WorkspaceNotice title="本次预览暂不读取预测记录">
          已有预测及评价保留，未读取不表示没有记录。可返回行情阅读固定发布与历史报告。
        </WorkspaceNotice>
      </WorkspaceSection>
    );
  return (
    <WorkspaceSection
      title="策略预测记录"
      description="查看本版本的预测判断、目标期限与评价。"
      actions={
        <Button asChild variant="outline" size="small">
          <a href={back}>返回策略工作区</a>
        </Button>
      }
    >
      {(!release || !matching) && (
        <details className="pr-details pr-context-details">
          <summary>版本、范围与发行门禁</summary>
          <p className="sw-note">
            {mode === 'fixture'
              ? 'TEST 合成记录 · 不代表真实市场运行'
              : '真实记录范围 · 不代表已获新预测发行许可'}{' '}
            · {scope === 'formal' ? '正式预测' : '历史回填'}
          </p>
          <p className="sw-note">
            指定发布版本 <code>{releaseId}</code>
            ；提醒所列预测不一定在首屏，可在同页继续读取。
          </p>
        </details>
      )}
      {query.isPending ? (
        <WorkspaceNotice title="正在读取指定策略版本" pending>
          不会回退到其他策略或首个发布版本。
        </WorkspaceNotice>
      ) : query.isError ? (
        <WorkspaceNotice title="指定策略版本不可读取" error retry={() => void query.refetch()}>
          {query.error instanceof StrategyApiError &&
          (query.error.status === 403 || query.error.status === 404)
            ? '当前服务未允许读取此版本，或该版本不存在；已停止显示旧记录。'
            : '版本响应未通过核验或服务暂不可用；未显示替代版本或旧记录。'}
        </WorkspaceNotice>
      ) : !matching ? (
        <WorkspaceNotice title="策略版本范围不匹配" error>
          指定版本的品种身份与链接范围不一致，未读取预测记录，也不会自动切换真实或 TEST 范围。
        </WorkspaceNotice>
      ) : (
        release && (
          <ReleasePredictions
            key={`${release.id}:${scope}:${mode}`}
            release={release}
            fixedScope={scope}
            focused
          />
        )
      )}
    </WorkspaceSection>
  );
}
