import { Button } from '../components/ui/button';
import { accountError } from './accounts-api';
import type { ResumeOperation } from './use-resume-operation';
import './resume-operation.css';

export function ResumeOperationNotice({ operation }: { operation: ResumeOperation }) {
  const { intent, checking, error } = operation;
  if (!intent) return null;
  const verb = intent.account.desired_state === 'created' ? '启用' : '恢复';
  return (
    <section
      className="panel sa-controls sa-resume-operation"
      role="group"
      aria-label={`${verb}操作核对`}
    >
      <h2>
        {intent.status === 'confirmed'
          ? `本次${verb}登记已确认`
          : intent.status === 'submitting'
            ? `正在提交${verb}登记`
            : `${verb}结果尚未确认`}
      </h2>
      {intent.status !== 'confirmed' && (
        <>
          <p>
            {intent.account.name} · {intent.scope === 'fixture' ? 'TEST 合成数据' : '真实范围'} ·
            原账户修订 {intent.account.revision}
          </p>
          <p className="sa-muted">
            原操作标识 <code>{intent.key}</code>
          </p>
        </>
      )}
      {intent.status === 'submitting' && (
        <p role="status">请求仍在提交，不取消或重复发起；其他账户仍可浏览。</p>
      )}
      {intent.status === 'unknown' && (
        <>
          <p role="status">操作可能已经提交；保留原标识核对，不按当前“期望运行”状态推断结果。</p>
          {error !== null && (
            <p className="sa-warning" role="alert">
              {accountError(error)} 本次结果仍未确认，原操作标识已保留。
            </p>
          )}
          {intent.receipt?.status === 'not_found' && (
            <p className="sa-warning">本次查询未见已提交回执，不代表操作未执行；继续保留原标识。</p>
          )}
          <div className="sa-actions">
            <Button variant="outline" disabled={checking} onClick={() => void operation.check()}>
              {checking ? '正在核对原操作…' : `核对本次${verb}结果`}
            </Button>
            {intent.receipt?.status === 'not_found' && !checking && (
              <Button variant="outline" onClick={() => operation.setRetryConfirmed(true)}>
                使用原操作标识重试
              </Button>
            )}
          </div>
          {operation.retryConfirmed && (
            <div className="sa-confirm" role="group" aria-label="确认原操作重试">
              <p>
                将重发原账户版本、检查和操作标识；如果未登记，服务端仍须重新核验原请求，可能拒绝已过期的检查。
              </p>
              <Button onClick={operation.retry}>按原操作标识确认重试</Button>
              <Button variant="outline" onClick={() => operation.setRetryConfirmed(false)}>
                暂不重试
              </Button>
            </div>
          )}
        </>
      )}
      {intent.status === 'confirmed' && (
        <>
          <p role="status">原操作已确认，已另行请求读取当前账户。</p>
          <details className="sa-resume-receipt">
            <summary>查看本次登记回执</summary>
            <p>
              {intent.account.name} · {intent.scope === 'fixture' ? 'TEST 合成数据' : '真实范围'} ·
              原账户修订 {intent.account.revision}
            </p>
            <p className="sa-muted">
              原操作标识 <code>{intent.key}</code>
            </p>
            {intent.receipt?.result && (
              <p className="sa-muted">
                原登记修订 {intent.receipt.result.revision} · {intent.receipt.result.processed_at}
              </p>
            )}
            <p>回执只确认原登记，不替换当前资金，也不证明后台在线或成交。</p>
          </details>
          <Button variant="outline" size="small" onClick={operation.dismiss}>
            收起本次回执
          </Button>
        </>
      )}
    </section>
  );
}
