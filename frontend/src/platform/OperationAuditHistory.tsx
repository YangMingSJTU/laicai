import { useId, useRef, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import { useMarketAppendReading, useRemovedMarketFocus } from '../market/market-query-reader';
import type {
  OperationAuditAction,
  OperationAuditKind,
  OperationAuditObjectKind,
  OperationAuditRecord,
  OperationAuditScope,
  OperationAuditVersion,
} from './operation-audit-api';
import { useOperationAudit } from './use-operation-audit';
import './operation-audit.css';

const actions: Record<OperationAuditAction, string> = {
  'strategy.create': '新建策略草稿',
  'strategy.update': '保存策略草稿',
  'strategy.validate': '保存策略校验结果',
  'strategy.publish': '发布策略版本',
  'strategy.copy': '复制发布为新草稿',
  'strategy.instance': '登记策略实例设置',
  'strategy.visibility': '登记策略归档设置',
  'account.open': '创建模拟账户',
  'account.submit': '提交模拟订单命令',
  'account.cancel': '登记撤单命令',
  'account.state': '登记账户运行状态',
  'account.archive': '登记账户归档设置',
  'account.confirm': '登记订单确认命令',
  'account.resume': '登记账户启用或恢复',
  'account.action': '登记账户公司行动命令',
};
const objects: Record<OperationAuditObjectKind, string> = {
  draft: '策略草稿',
  release: '策略发布',
  instance: '策略实例',
  release_visibility: '发布可见性',
  account: '模拟账户',
  benchmark: '独立基准',
};
const versions = {
  draft_revision: '草稿修订',
  release_version: '发布版本',
  instance_revision: '实例修订',
  visibility_revision: '可见性修订',
  account_revision: '账户修订',
  benchmark_revision: '基准修订',
};
const actors = {
  authenticated_single_user: '已认证单用户',
  unauthenticated_request: '未认证请求',
  local_program: '本机程序',
};
function Version({ value }: { value: OperationAuditVersion | null }) {
  return value ? (
    <>
      <span>
        {versions[value.kind]} {value.value}
      </span>
      <code>{value.object_id}</code>
    </>
  ) : (
    <>未记录可核对的前版本；不推断为零</>
  );
}
function AuditRecord({ record }: { record: OperationAuditRecord }) {
  return (
    <li className="operation-audit-record">
      <article aria-label={`${actions[record.action]} · 序号 ${record.ordinal}`}>
        <div className="operation-audit-record-heading">
          <strong>{actions[record.action]}</strong>
          <span>#{record.ordinal}</span>
        </div>
        <p className="operation-audit-object">
          {objects[record.object.kind]} <code>{record.object.id}</code>
        </p>
        {record.object.kind === 'benchmark' && (
          <p className="operation-audit-muted">此处使用配对策略账户标识；基准修订独立计数。</p>
        )}
        <p>
          {actors[record.actor.kind]} · {record.actor.channel === 'http' ? 'HTTP 请求' : '程序调用'}
        </p>
        <p>
          业务时间 <time dateTime={record.occurred_at}>{record.occurred_at}</time>
        </p>
        <p className="operation-audit-muted">
          命令记录已保存{record.action === 'strategy.validate' ? '，不表示校验通过' : ''}
        </p>
        <details>
          <summary>查看前后版本与来源</summary>
          <dl>
            <div>
              <dt>前版本引用</dt>
              <dd>
                <Version value={record.before_version} />
              </dd>
            </div>
            <div>
              <dt>后版本引用</dt>
              <dd>
                <Version value={record.after_version} />
              </dd>
            </div>
            <div>
              <dt>登记原因</dt>
              <dd>
                {record.reason === 'validation_result_saved'
                  ? '原校验结果已保存；通过与否需另读原结果'
                  : '原业务命令已登记'}
              </dd>
            </div>
            <div>
              <dt>数据库记录时间</dt>
              <dd>
                <time dateTime={record.recorded_at}>{record.recorded_at}</time>
              </dd>
            </div>
            <div>
              <dt>动作标识</dt>
              <dd>
                <code>{record.action}</code>
              </dd>
            </div>
            <div>
              <dt>记录标识</dt>
              <dd>
                <code>{record.id}</code>
              </dd>
            </div>
            <div>
              <dt>不透明来源引用</dt>
              <dd>
                <code>{record.source_ref}</code>
              </dd>
            </div>
          </dl>
          <p className="operation-audit-muted">
            业务时间与数据库记录时间分别保留；来源引用不提供原操作键，也不授予操作权限。
          </p>
        </details>
      </article>
    </li>
  );
}
function HistoryReader({ scope, kind }: { scope: OperationAuditScope; kind: OperationAuditKind }) {
  const audit = useOperationAudit(scope, kind);
  const reread = useRef<HTMLButtonElement>(null);
  const control = useRef<HTMLButtonElement>(null);
  const removedFocus = useRemovedMarketFocus(reread);
  const first = audit.pages[0],
    last = audit.pages.at(-1);
  const items = audit.pages.flatMap((page) => page.items);
  const busy = audit.status === 'pending' || audit.rechecking || audit.loadingMore;
  const context = first
    ? JSON.stringify([scope, kind, first.snapshot_at, first.watermark, first.member_hash])
    : '';
  const append = useMarketAppendReading({
    control,
    context,
    enabled: audit.status === 'ready' && !audit.rechecking,
    pageCount: audit.pages.length,
    fetching: audit.loadingMore,
    nextError: audit.appendError !== null,
    next: last?.has_more ?? false,
    error: audit.appendError !== null || audit.status !== 'ready',
    fetchingNow: audit.isReading,
  });
  return (
    <div className="operation-audit-body">
      <div className="operation-audit-toolbar">
        <p>按登记序号由新到旧；序号空隙不代表缺失记录。</p>
        <Button
          ref={reread}
          size="small"
          variant="outline"
          aria-disabled={busy || undefined}
          onClick={() => {
            if (busy) return;
            append.cancel();
            void audit.refresh();
          }}
        >
          <RefreshCw size={14} aria-hidden="true" />
          <span>重新读取操作记录</span>
        </Button>
      </div>
      {audit.status === 'pending' && (
        <p className="operation-audit-notice" role="status">
          正在核对当前范围的操作记录…
        </p>
      )}
      {audit.status === 'expired' && (
        <p className="operation-audit-notice" role="alert">
          本次读取已过期，旧记录已撤下。请重新读取，不会续拼旧水位。
        </p>
      )}
      {audit.status === 'error' && (
        <p className="operation-audit-notice" role="alert">
          {audit.error === 'FORBIDDEN' || audit.error === 'WITHDRAWN'
            ? '当前不允许读取此范围，旧记录已撤下。'
            : audit.error === 'INVALID_RESPONSE'
              ? '操作记录未通过协议核对，旧记录已撤下。'
              : audit.error === 'CONTEXT_CHANGED'
                ? '本批记录依据已改变或无法继续，旧记录已撤下。请重新读取。'
                : '操作记录读取尚未确认，不能据此判断没有操作。'}
        </p>
      )}
      {first && (
        <div ref={removedFocus}>
          <p className="operation-audit-status" role="status">
            {audit.rechecking
              ? '正在重新核对；下方是此前已读的有日期快照，本次更新尚未确认。'
              : audit.unconfirmed
                ? '本次读取未获确认；下方仅保留此前已读的有日期快照。'
                : `已读取 ${items.length} 条${last?.has_more ? '，尚有更早记录' : '，已到本次筛选结果起点'}`}
          </p>
          <p className="operation-audit-muted">
            固定读取于 <time dateTime={first.snapshot_at}>{first.snapshot_at}</time> · 最近核对{' '}
            <time dateTime={last!.checked_at}>{last!.checked_at}</time>
          </p>
          {items.length ? (
            <ol className="operation-audit-list" aria-label="已读取操作记录">
              {items.map((item) => (
                <AuditRecord key={item.id} record={item} />
              ))}
            </ol>
          ) : (
            <p className="operation-audit-notice">
              本次快照在所选范围与对象筛选下没有记录；不代表没有其他用户活动，也不包含接入前的历史。
            </p>
          )}
          {(audit.appendError || audit.error) && (
            <p className="operation-audit-notice" role="alert">
              本次读取未完成，未将失败当作空记录。保留的记录仍属于上方日期，可明确重试或重新读取。
            </p>
          )}
          {append.show && (
            <Button
              ref={control}
              className="operation-audit-more"
              data-operation-audit-append="history"
              size="small"
              variant="outline"
              aria-disabled={busy || append.completed ? true : undefined}
              tabIndex={append.completed ? -1 : undefined}
              onClick={() => {
                if (!busy) append.append(audit.loadMore);
              }}
            >
              <span>
                {audit.loadingMore
                  ? '正在读取更早操作…'
                  : append.completed
                    ? '已读完本批操作记录'
                    : audit.appendError
                      ? '重试读取更早操作'
                      : '再读取 20 条操作'}
              </span>
            </Button>
          )}
          <details className="operation-audit-evidence">
            <summary>本次读取依据</summary>
            <p>
              服务端核对固定水位内完整成员与原命令；浏览器核对公开记录摘要及分页绑定，不代表独立认证全部业务历史。
            </p>
            <dl>
              <div>
                <dt>读取有效至</dt>
                <dd>{first.expires_at}</dd>
              </div>
              <div>
                <dt>范围内成员数</dt>
                <dd>{first.member_count}（对象筛选前的已登记成员，不是序号上界）</dd>
              </div>
              <div>
                <dt>固定序号上界</dt>
                <dd>{first.watermark.ordinal}</dd>
              </div>
              <div>
                <dt>固定头记录</dt>
                <dd>
                  <code>{first.watermark.head_id ?? '无（该范围为空）'}</code>
                </dd>
              </div>
              <div>
                <dt>固定成员摘要</dt>
                <dd>
                  <code>{first.member_hash}</code>
                </dd>
              </div>
            </dl>
          </details>
        </div>
      )}
    </div>
  );
}
function OpenHistory({ initialScope }: { initialScope: OperationAuditScope }) {
  const [scope, setScope] = useState(initialScope);
  const [kind, setKind] = useState<OperationAuditKind>('all');
  const scopeId = useId(),
    kindId = useId();
  return (
    <section className="operation-audit" aria-label="操作记录" data-operation-audit-scope={scope}>
      <p className="operation-audit-coverage">
        首阶段仅覆盖策略和模拟账户命令；不包含全部用户活动、登录访问或基础运行事件。读取不会执行、重试或修复原操作。
      </p>
      <div className="operation-audit-filters">
        <label htmlFor={scopeId}>
          记录范围
          <select
            id={scopeId}
            value={scope}
            onChange={(event) => {
              if (event.target.value === 'real' || event.target.value === 'fixture')
                setScope(event.target.value);
            }}
          >
            <option value="real">真实范围</option>
            <option value="fixture">TEST 隔离范围</option>
          </select>
        </label>
        <label htmlFor={kindId}>
          操作对象
          <select
            id={kindId}
            value={kind}
            onChange={(event) => {
              if (['all', 'strategy', 'account'].includes(event.target.value))
                setKind(event.target.value as OperationAuditKind);
            }}
          >
            <option value="all">全部对象</option>
            <option value="strategy">策略</option>
            <option value="account">模拟账户</option>
          </select>
        </label>
      </div>
      <HistoryReader key={`${scope}:${kind}`} scope={scope} kind={kind} />
    </section>
  );
}

/** Root mounts this lazy content only after the settings expansion is explicitly opened. */
export function OperationAuditHistory({
  explicitOpen,
  initialScope = 'real',
}: {
  explicitOpen: boolean;
  initialScope?: OperationAuditScope;
}) {
  return explicitOpen ? <OpenHistory initialScope={initialScope} /> : null;
}
