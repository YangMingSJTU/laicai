import { useEffect, useId, useMemo, useState } from 'react';
import { useInfiniteQuery, useQueryClient, type InfiniteData } from '@tanstack/react-query';
import { ChevronDown, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import { accountTargetUrl } from '../execution/account-links';
import type { Release } from './api';
import {
  admitReleaseDirectoryPage,
  getReleaseAccounts,
  releaseDirectoryKey,
  ReleaseDirectoryApiError,
  type ReleaseAccountsPage,
  type ReleaseDirectoryRequest,
} from './release-directory-api';
import { WorkspaceNotice, WorkspaceSection } from './WorkspaceParts';
import './release-results.css';

const withdrawn = (error: unknown): error is ReleaseDirectoryApiError =>
  error instanceof ReleaseDirectoryApiError &&
  ([403, 404, 409, 422].includes(error.status) || error.code === 'INVALID_RESPONSE');
function errorText(error: unknown) {
  if (error instanceof ReleaseDirectoryApiError) {
    if ([409, 422].includes(error.status))
      return '原目录上下文已不能继续。请重新读取目录，不会沿旧分页位置拼接新成员。';
    if (error.code === 'INVALID_RESPONSE')
      return '目录响应未通过核验，已撤下本批记录；不会替换成其他发布或最新账户。';
    if ([403, 404].includes(error.status))
      return '此发布的目录当前不可读取，已撤下本批记录；不会扩大数据范围或自动创建账户。';
  }
  return '目录本次读取未确认。已有记录仅为上次核对结果，不代表账户当前在线或金融状态。';
}
function stamp(value: string) {
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    dateStyle: 'short',
    timeStyle: 'medium',
    hour12: false,
  }).format(new Date(value));
}
export function ReleaseAccounts({ release }: { release: Release }) {
  return (
    <AccountsReader
      key={`${release.id}:${release.config.instrument_ids[0]}:${release.config_hash}:${release.code_hash}`}
      release={release}
    />
  );
}
function AccountsReader({ release }: { release: Release }) {
  const client = useQueryClient();
  const reader = useId();
  const [generation, setGeneration] = useState(0);
  // Identity changes remount this reader; mutable visibility does not choose
  // another release, or revive an old directory.
  const [family] = useState(() => releaseDirectoryKey(release, 'accounts'));
  const queryKey = useMemo(() => [...family, reader, generation], [family, reader, generation]);
  const query = useInfiniteQuery({
    queryKey,
    initialPageParam: undefined as ReleaseDirectoryRequest | undefined,
    queryFn: async ({ signal, pageParam }) => {
      try {
        const page = await getReleaseAccounts(release, pageParam, signal);
        const previous = pageParam?.cursor
          ? (client.getQueryData<InfiniteData<ReleaseAccountsPage>>(queryKey)?.pages ?? [])
          : [];
        return admitReleaseDirectoryPage(previous, page, pageParam);
      } catch (error) {
        if (!signal.aborted && withdrawn(error)) {
          for (const cached of client.getQueryCache().findAll({ queryKey: family })) {
            void cached.cancel({ silent: true, revert: false });
            cached.setState({
              data: undefined,
              dataUpdatedAt: 0,
              status: 'error',
              error,
              fetchStatus: 'idle',
            });
          }
        }
        throw error;
      }
    },
    getNextPageParam: (last) =>
      last.next_cursor ? { context: last.context, cursor: last.next_cursor } : undefined,
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });
  useEffect(
    () => () => {
      void client.cancelQueries({ queryKey, exact: true }, { revert: true });
    },
    [client, queryKey],
  );
  const pages = withdrawn(query.error) ? undefined : query.data?.pages;
  const first = pages?.[0];
  const items = pages?.flatMap((page) => page.items) ?? [];
  const refresh = () => {
    void client.cancelQueries({ queryKey, exact: true }, { revert: true });
    setGeneration((value) => value + 1);
  };
  return (
    <WorkspaceSection
      title="关联前瞻账户"
      description="仅列本发布登记的策略侧账户，包含已归档项；不读取余额、收益或金融账本，也不自动选择账户。"
      actions={
        <Button variant="ghost" size="small" disabled={query.isFetching} onClick={refresh}>
          <RefreshCw size={14} className={query.isFetching ? 'spin' : undefined} />
          重新读取目录
        </Button>
      }
    >
      <div className="rr-accounts">
        {first && (
          <div className="rr-account-summary">
            <strong>本发布登记账户 {first.total_count} 个</strong>
            <p>
              {query.isError ? '上次核对（本次未确认）' : '本批目录核对'}：
              <time dateTime={first.checked_at} title={first.checked_at}>
                {stamp(first.checked_at)}
              </time>{' '}
              · 北京时间；已读取 {items.length} / {first.total_count}
              。包含归档，不等于当前活跃账户数。
            </p>
          </div>
        )}
        {query.isPending && (
          <WorkspaceNotice title="正在读取本发布的账户目录" pending>
            等待精确发布、品种与范围核验；未知数量不会显示为零。
          </WorkspaceNotice>
        )}
        {query.isError && (
          <WorkspaceNotice title="账户目录读取未完成" error>
            {errorText(query.error)}
          </WorkspaceNotice>
        )}
        {first && !items.length && (
          <p className="rr-account-empty">
            本次已核对目录为空；没有登记的关联账户，不代表已启用模拟。
          </p>
        )}
        {items.length > 0 && (
          <ul className="rr-account-list">
            {items.map((item) => (
              <li key={item.account_id}>
                <article aria-label={`关联账户 ${item.account_id}`} className="rr-account-row">
                  <div className="rr-account-heading">
                    <div>
                      <h3>{item.name}</h3>
                      <p>
                        {item.archived ? '账户已归档' : '账户未归档'}
                        {item.release_archived ? ' · 发布当前已归档' : ''} · {item.currency} ·{' '}
                        {item.scope === 'fixture' ? 'TEST 合成范围' : '真实范围'}
                      </p>
                    </div>
                    <Button asChild variant="outline" size="small">
                      <a
                        href={accountTargetUrl({
                          accountId: item.account_id,
                          releaseId: release.id,
                          instrumentId: item.instrument_id,
                          scope: item.scope,
                          includeArchived: true,
                        })}
                      >
                        查看账户
                      </a>
                    </Button>
                  </div>
                  <p className="rr-account-created">
                    登记创建{' '}
                    <time dateTime={item.created_at} title={item.created_at}>
                      {stamp(item.created_at)}
                    </time>{' '}
                    · 北京时间
                  </p>
                  <details className="rr-account-identifiers">
                    <summary>查看账户与发布标识</summary>
                    <dl>
                      <div>
                        <dt>完整账户 ID</dt>
                        <dd>
                          <code>{item.account_id}</code>
                        </dd>
                      </div>
                      <div>
                        <dt>固定发布</dt>
                        <dd>
                          <code>{item.release.id}</code> · v{item.release.version}
                        </dd>
                      </div>
                      <div>
                        <dt>品种</dt>
                        <dd>
                          <code>{item.instrument_id}</code>
                        </dd>
                      </div>
                      <div>
                        <dt>登记性质</dt>
                        <dd>只读关联元数据，不证明完整账本或当前运行状态。</dd>
                      </div>
                    </dl>
                  </details>
                </article>
              </li>
            ))}
          </ul>
        )}
        {first && (
          <Button
            variant="link"
            className="rr-account-append"
            aria-disabled={!query.hasNextPage || query.isFetching}
            onClick={() => {
              if (query.hasNextPage && !query.isFetching) void query.fetchNextPage();
            }}
          >
            <ChevronDown size={14} />
            {query.hasNextPage
              ? query.isFetchNextPageError
                ? '重试读取后续账户'
                : '再读取 20 个账户'
              : `已读取全部 ${first.total_count} 个账户`}
          </Button>
        )}
      </div>
    </WorkspaceSection>
  );
}
