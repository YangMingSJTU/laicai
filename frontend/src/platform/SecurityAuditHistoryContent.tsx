import { Button } from '../components/ui/button';
import type { SecurityAuditReason, SecurityAuditRecord } from './security-audit-api';
import { useSecurityAudit } from './use-security-audit';

const reasons: Record<SecurityAuditReason, string> = {
  WRITE_HOST_REJECTED: '请求主机未获允许',
  CROSS_SITE_WRITE_REJECTED: '跨站写入被拒绝',
  WRITE_ORIGIN_REJECTED: '请求来源未获允许',
};

function AuditRecord({ record }: { record: SecurityAuditRecord }) {
  return (
    <li className="security-audit-record">
      <div className="security-audit-record-heading">
        <strong>写入已拒绝</strong>
        <span>#{record.ordinal}</span>
      </div>
      <p>{reasons[record.event.reason]}</p>
      <p className="security-audit-clock">
        发生于 <time dateTime={record.event.occurred_at}>{record.event.occurred_at}</time>
      </p>
      <details>
        <summary>查看记录依据</summary>
        <dl>
          <div>
            <dt>操作者</dt>
            <dd>未识别的请求（未认证身份）</dd>
          </div>
          <div>
            <dt>操作 / 对象</dt>
            <dd>拒绝写入 / 本机写入边界</dd>
          </div>
          <div>
            <dt>对象与前后版本</dt>
            <dd>未读取业务对象，版本不适用</dd>
          </div>
          <div>
            <dt>拒绝原因</dt>
            <dd>
              <code>{record.event.reason}</code>
            </dd>
          </div>
          <div>
            <dt>记录时间</dt>
            <dd>
              <time dateTime={record.recorded_at}>{record.recorded_at}</time>
            </dd>
          </div>
          <div>
            <dt>事件标识</dt>
            <dd>
              <code>{record.event.occurrence_id}</code>
            </dd>
          </div>
          <div>
            <dt>记录标识</dt>
            <dd>
              <code>{record.id}</code>
            </dd>
          </div>
          <div>
            <dt>前序记录</dt>
            <dd>
              <code>{record.previous_id ?? '无（首条记录）'}</code>
            </dd>
          </div>
        </dl>
      </details>
    </li>
  );
}

export function SecurityAuditHistoryContent() {
  const audit = useSecurityAudit();
  const first = audit.pages[0];
  const last = audit.pages.at(-1);
  const items = audit.pages.flatMap((page) => page.items);
  return (
    <div className="security-audit-body">
      <div className="security-audit-toolbar">
        <p>仅本机边界记录 · 按新到旧</p>
        <Button
          size="small"
          variant="outline"
          onClick={audit.refresh}
          disabled={audit.status === 'pending' || audit.loadingMore}
        >
          重新读取
        </Button>
      </div>
      <p className="security-audit-explanation">
        记录写入边界拒绝，不等同于判定攻击；未识别的请求不代表已认证用户。这里不是交易、恢复或异常知悉记录。
      </p>
      {audit.status === 'pending' && (
        <p className="security-audit-notice" role="status">
          正在核对本机安全记录，旧结果已撤下。
        </p>
      )}
      {audit.status === 'expired' && (
        <p className="security-audit-notice" role="alert">
          本次读取已过期，记录已撤下。请重新读取，不会拼接旧快照。
        </p>
      )}
      {audit.status === 'error' && (
        <p className="security-audit-notice" role="alert">
          {audit.error === 'FORBIDDEN'
            ? '当前不允许读取本机安全记录，旧记录已撤下。'
            : audit.error === 'INVALID_RESPONSE'
              ? '安全记录未通过协议核对，旧记录已撤下。'
              : '本机安全记录尚未确认，不能据此判断没有记录。'}
        </p>
      )}
      {audit.status === 'ready' && first && (
        <>
          <p className="security-audit-status" role="status">
            {audit.appendError
              ? '后续记录尚未确认；下方仅保留此前已读快照。'
              : `已读取 ${items.length} 条${last?.has_more ? '，尚有更早记录' : '，已到本次快照起点'}`}
          </p>
          {items.length === 0 ? (
            <p className="security-audit-notice">
              本次快照内没有安全记录；不代表没有风险或所有请求都已纳入审计。
            </p>
          ) : (
            <ol className="security-audit-list">
              {items.map((item) => (
                <AuditRecord key={item.id} record={item} />
              ))}
            </ol>
          )}
          {audit.appendError && (
            <p className="security-audit-notice" role="alert">
              加载更早记录未获确认，未新增记录，也未把错误当作空记录。可明确重试或重新读取。
            </p>
          )}
          {last?.has_more && (
            <Button
              className="security-audit-more"
              size="small"
              variant="outline"
              onClick={audit.loadMore}
              disabled={audit.loadingMore}
            >
              {audit.loadingMore
                ? '正在读取更早记录…'
                : audit.appendError
                  ? '重试加载更早记录'
                  : '加载更早记录'}
            </Button>
          )}
          <details className="security-audit-evidence">
            <summary>本次读取依据</summary>
            <p>
              服务端已核对本页及锚点；浏览器核对页面形状、时间与相邻记录绑定，不代表全历史独立认证。
            </p>
            <dl>
              <div>
                <dt>固定快照</dt>
                <dd>{first.snapshot_at}</dd>
              </div>
              <div>
                <dt>最近核对</dt>
                <dd>{last!.checked_at}</dd>
              </div>
              <div>
                <dt>读取有效至</dt>
                <dd>{first.expires_at}</dd>
              </div>
              <div>
                <dt>快照序号</dt>
                <dd>{first.watermark.ordinal}</dd>
              </div>
              <div>
                <dt>快照锚点</dt>
                <dd>
                  <code>{first.watermark.head_id ?? '无（空快照）'}</code>
                </dd>
              </div>
            </dl>
          </details>
        </>
      )}
    </div>
  );
}
