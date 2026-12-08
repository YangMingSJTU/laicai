import { useId, useRef, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import { useMarketAppendReading, useRemovedMarketFocus } from '../market/market-query-reader';
import type {
  AccessAuditAction,
  AccessAuditRecord,
  AccessAuditEvent,
} from './sensitive-access-api';
import { useSensitiveAccess } from './use-sensitive-access';
import './sensitive-access.css';

const outcomes: Record<AccessAuditEvent['outcome'], string> = {
  session_created: '服务端已建立会话',
  logout_processed: '服务端已处理退出',
  rejected: '访问请求未通过',
  unavailable: '访问处理不可用',
};
const reasons: Record<AccessAuditEvent['reason'], string> = {
  ACCESS_SESSION_CREATED: '会话已建立',
  ACCESS_LOGOUT_PROCESSED: '退出处理已完成',
  ACCESS_LOGIN_UNAVAILABLE: '登录处理不可用',
  ACCESS_RUNTIME_UNAVAILABLE: '访问服务不可用',
  ACCESS_DISABLED: '访问功能未启用',
  ACCESS_REQUEST_REJECTED: '请求未通过核验',
  ACCESS_REQUEST_TIMED_OUT: '请求处理超时',
  ACCESS_ORIGIN_REJECTED: '请求来源未通过核验',
  ACCESS_AUTHENTICATION_REQUIRED: '需要有效访问会话',
  ACCESS_LOGIN_REJECTED: '登录验证未通过',
  ACCESS_LOGIN_THROTTLED: '登录尝试过于频繁',
  ACCESS_CSRF_REJECTED: '请求校验未通过',
};
function RecordItem({ record }: { record: AccessAuditRecord }) {
  const e = record.event,
    action = e.action === 'access.login' ? '登录判断' : '退出处理';
  return (
    <li className="access-audit-record">
      <article aria-label={`${action} · 序号 ${record.ordinal}`}>
        <div className="access-audit-record-heading">
          <strong>{action}</strong>
          <span>#{record.ordinal}</span>
        </div>
        <p className="access-audit-outcome">{outcomes[e.outcome]}</p>
        <p>
          {e.actor.kind === 'authenticated_single_user' ? '已认证单用户' : '未认证请求'} · HTTP 请求
        </p>
        <p>
          访问判断时间 <time dateTime={e.occurred_at}>{e.occurred_at}</time>
        </p>
        <details>
          <summary>查看登记依据</summary>
          <dl>
            <div>
              <dt>原因</dt>
              <dd>
                {reasons[e.reason]}
                <code>{e.reason}</code>
              </dd>
            </div>
            <div>
              <dt>服务实例</dt>
              <dd>
                <code>{e.object.id}</code>
              </dd>
            </div>
            <div>
              <dt>动作</dt>
              <dd>
                <code>{e.action}</code>
              </dd>
            </div>
            <div>
              <dt>判断标识</dt>
              <dd>
                <code>{e.occurrence_id}</code>
              </dd>
            </div>
            <div>
              <dt>数据库记录时间</dt>
              <dd>
                <time dateTime={record.recorded_at}>{record.recorded_at}</time>
              </dd>
            </div>
            <div>
              <dt>记录标识</dt>
              <dd>
                <code>{record.id}</code>
              </dd>
            </div>
            <div>
              <dt>原结构版本</dt>
              <dd>{e.context.schema_revision}</dd>
            </div>
            <div>
              <dt>原服务代码摘要</dt>
              <dd>
                <code>{e.context.source_fingerprint}</code>
              </dd>
            </div>
            <div>
              <dt>原访问策略摘要</dt>
              <dd>
                <code>{e.context.access_policy_fingerprint}</code>
              </dd>
            </div>
          </dl>
          <p className="access-audit-muted">
            来源为服务端访问判断，无业务前后版本引用；这些记录不证明浏览器已收到响应，也不授予当前访问权限。
          </p>
        </details>
      </article>
    </li>
  );
}
function Reader({ action }: { action: AccessAuditAction }) {
  const audit = useSensitiveAccess(action),
    reread = useRef<HTMLButtonElement>(null),
    control = useRef<HTMLButtonElement>(null);
  const removedFocus = useRemovedMarketFocus(reread),
    first = audit.pages[0],
    last = audit.pages.at(-1);
  const items = audit.pages.flatMap((page) => page.items),
    busy = audit.status === 'pending' || audit.rechecking || audit.loadingMore;
  const context = first
    ? JSON.stringify([action, first.snapshot_at, first.watermark, first.member_hash])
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
    <div className="access-audit-body">
      <div className="access-audit-toolbar">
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
          <span>重新读取访问记录</span>
        </Button>
      </div>
      {audit.status === 'pending' && (
        <p role="status" className="access-audit-notice">
          正在核对访问记录…
        </p>
      )}
      {audit.status === 'expired' && (
        <p role="alert" className="access-audit-notice">
          本次读取已过期，旧访问记录已撤下。请重新读取，不会续拼旧水位。
        </p>
      )}
      {audit.status === 'error' && (
        <p role="alert" className="access-audit-notice">
          {audit.error === 'WITHDRAWN'
            ? '当前不允许读取访问记录，旧记录已撤下。'
            : audit.error === 'INVALID_RESPONSE'
              ? '访问记录未通过协议核对，旧记录已撤下。'
              : audit.error === 'CONTEXT_CHANGED'
                ? '本批访问记录依据已改变或无法继续，旧记录已撤下。请重新读取。'
                : '访问记录读取尚未确认，不能据此判断没有访问事件。'}
        </p>
      )}
      {first && (
        <div ref={removedFocus}>
          <p className="access-audit-status" role="status">
            {audit.rechecking
              ? '正在重新核对；下方是此前已读的有日期快照，本次更新尚未确认。'
              : audit.unconfirmed
                ? '本次读取未获确认；下方仅保留此前已读的有日期快照。'
                : `已读取 ${items.length} 条${last?.has_more ? '，尚有更早访问记录' : '，已到本次筛选结果起点'}`}
          </p>
          <p className="access-audit-muted">
            固定读取于 <time dateTime={first.snapshot_at}>{first.snapshot_at}</time> · 最近核对{' '}
            <time dateTime={last!.checked_at}>{last!.checked_at}</time>
          </p>
          {items.length ? (
            <ol className="access-audit-list" aria-label="已读取访问记录">
              {items.map((item) => (
                <RecordItem key={item.id} record={item} />
              ))}
            </ol>
          ) : (
            <p className="access-audit-notice">
              本次快照在所选动作下没有已登记记录；登记失败或结果未知不等于没有事件，也不包含接入前的访问历史。
            </p>
          )}
          {(audit.error || audit.appendError) && (
            <p role="alert" className="access-audit-notice">
              本次读取未完成，未将失败当作空记录。保留的记录属于上方日期，可明确重试或重新读取。
            </p>
          )}
          {append.show && (
            <Button
              ref={control}
              className="access-audit-more"
              data-access-audit-append="history"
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
                  ? '正在读取更早访问…'
                  : append.completed
                    ? '已读完本批访问记录'
                    : audit.appendError
                      ? '重试读取更早访问'
                      : '再读取 20 条访问记录'}
              </span>
            </Button>
          )}
          <details className="access-audit-evidence">
            <summary>本次读取依据</summary>
            <p>
              服务端核对固定水位内完整登记前缀；浏览器核对公开摘要和分页绑定。记录读取不确认当前会话，也不回补缺失登记。
            </p>
            <dl>
              <div>
                <dt>读取有效至</dt>
                <dd>{first.expires_at}</dd>
              </div>
              <div>
                <dt>登记成员数</dt>
                <dd>{first.member_count}（动作筛选前的全部成员，不是序号上界）</dd>
              </div>
              <div>
                <dt>固定序号上界</dt>
                <dd>{first.watermark.ordinal}</dd>
              </div>
              <div>
                <dt>固定头记录</dt>
                <dd>
                  <code>{first.watermark.head_id ?? '无（登记范围为空）'}</code>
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
function OpenHistory() {
  const [action, setAction] = useState<AccessAuditAction>('all'),
    id = useId();
  return (
    <section className="access-audit" aria-label="访问记录">
      <p className="access-audit-coverage">
        仅覆盖服务端登录判断与退出处理；不包含全部用户行为或其他系统操作。访问判断时间与数据库记录时间分别保留，读取不会补写或重试原操作。
      </p>
      <label className="access-audit-filter" htmlFor={id}>
        访问动作
        <select
          id={id}
          value={action}
          onChange={(event) => {
            if (['all', 'login', 'logout'].includes(event.target.value))
              setAction(event.target.value as AccessAuditAction);
          }}
        >
          <option value="all">全部访问动作</option>
          <option value="login">登录判断</option>
          <option value="logout">退出处理</option>
        </select>
      </label>
      <Reader key={action} action={action} />
    </section>
  );
}
export function AccessAuditHistory({ explicitOpen }: { explicitOpen: boolean }) {
  return explicitOpen ? <OpenHistory /> : null;
}
