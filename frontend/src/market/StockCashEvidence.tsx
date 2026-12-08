import { ChevronDown, FileCheck2, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import { decimalText } from '../execution/account-format';
import { StockCashEvidenceApiError, type StockCashNotice } from './stock-cash-evidence-api';
import { useStockCashEvidence } from './use-stock-cash-evidence';
import './stock-cash-evidence.css';

function message(error: unknown) {
  if (error instanceof StockCashEvidenceApiError) {
    if (error.code === 'INVALID_RESPONSE') return '分红依据响应未通过核验，已撤下旧依据。';
    if (error.status === 403) return '分红依据展示权限已撤回，已撤下旧依据。';
    if (error.status === 404) return '当前分红依据入口不可用，已撤下旧依据。';
  }
  return '分红依据读取未完成，不以资料首页或演示数据补齐。';
}
function Notice({ notice, reported }: { notice: StockCashNotice; reported: boolean }) {
  return (
    <article className="sce-notice">
      <div className="sce-notice-heading">
        <h4>2025年{reported ? '中期' : '年度'}</h4>
        <span className={`sce-state ${reported ? 'sce-reported' : ''}`}>
          {reported ? '报告记载已实施' : '实际实施待核验'}
        </span>
      </div>
      <p className="sce-amount">
        <strong>{decimalText(notice.gross_cash_per_ex_date_share, 8, true)}</strong>
        <span>元 / 股 · 税前</span>
      </p>
      <dl className="sce-dates">
        <div>
          <dt>登记日（公告计划）</dt>
          <dd>{notice.scheduled_record_date}</dd>
        </div>
        <div>
          <dt>除息日（公告计划）</dt>
          <dd>{notice.scheduled_ex_date}</dd>
        </div>
      </dl>
      <p className="sce-notice-note">
        {reported
          ? '2025年报独立记载；非个人到账确认。'
          : '实施公告仅确定条款，不据经过日期推断完成。'}
      </p>
    </article>
  );
}
export function StockCashEvidence({
  instrumentId,
  disabled = false,
}: {
  instrumentId: string;
  disabled?: boolean;
}) {
  const { query, response } = useStockCashEvidence(instrumentId, disabled);
  const stored = response?.state === 'stored' ? response : undefined;
  const evidence = stored?.evidence;
  if (disabled) return null;
  return (
    <div className="stock-cash-evidence" role="region" aria-label="独立分红实施依据">
      <div className="sce-heading">
        <div>
          <span className="eyebrow">CASH EVIDENCE / 独立依据</span>
          <h3>
            <FileCheck2 size={17} />
            分红条款与实施依据
          </h3>
        </div>
        <Button
          className="sce-reread"
          size="small"
          variant="ghost"
          disabled={query.isFetching}
          onClick={() => void query.refetch()}
          aria-label="重新读取分红依据"
        >
          <RefreshCw size={14} className={query.isFetching ? 'spin' : ''} />
          重新读取
        </Button>
      </div>
      {query.isFetching && (
        <p className="sce-message" role="status">
          正在读取已存分红依据，不触发来源采集…{stored ? '所列旧依据尚未确认更新。' : ''}
        </p>
      )}
      {query.isError && (
        <p className="sce-message sce-error" role="alert">
          {message(query.error)}
          {stored ? ' 保留所列日期的原依据，本次更新未确认。' : ''}
        </p>
      )}
      {evidence ? (
        <>
          <div className="sce-notices">
            <Notice notice={evidence.interim_notice} reported />
            <Notice notice={evidence.annual_notice} reported={false} />
          </div>
          <p className="sce-boundary">
            依据只供展示；支付到账、完整分配覆盖与单位转换仍未核验，TTM股息率保持未知，不触发模拟入账。
          </p>
          <details className="sce-details">
            <summary>
              查看修订、实施口径与4份来源
              <ChevronDown size={15} />
            </summary>
            <div className="sce-detail-body">
              <h4>中期：报告确认独立于公告条款</h4>
              <p>
                2025年报记载每10股税前现金{' '}
                {decimalText(evidence.confirmation.reported_cash_per_10_shares, 8, true)} 元，实施日{' '}
                {evidence.confirmation.implemented_on}
                （仅日精度）。与中期公告每股金额及除息日精确相符，不改写公告原“实施未核验”字段。
              </p>
              <p>
                年报公开发布日期未知；不从上传路径推断。登记日、除息日与公告计划派息日均不是个人到账凭据。
              </p>
              <h4>年度：原拟金额与修订金额分开</h4>
              <dl className="sce-revision">
                <div>
                  <dt>原拟每股税前</dt>
                  <dd>{decimalText(evidence.revision.original_cash_per_share, 8, true)} 元</dd>
                </div>
                <div>
                  <dt>修订后每股税前</dt>
                  <dd>{decimalText(evidence.revision.adjusted_cash_per_share, 8, true)} 元</dd>
                </div>
                <div>
                  <dt>原拟现金总额</dt>
                  <dd>{decimalText(evidence.revision.original_intended_total_cash, 8, true)} 元</dd>
                </div>
                <div>
                  <dt>修订后舍入现金总额</dt>
                  <dd>{decimalText(evidence.revision.adjusted_rounded_total_cash, 8, true)} 元</dd>
                </div>
              </dl>
              <p>
                先将原每股×原应派股数舍入到分，再按新应派股数计算每股五位金额，最后重新计算并舍入总额。两笔总额不要求相等；发行人回购注销不代表持有人拆合股。
              </p>
              <ol className="sce-sources">
                {[
                  ['中期实施公告', evidence.interim_notice],
                  ['年度实施公告', evidence.annual_notice],
                  ['年度分配调整公告', evidence.revision],
                  ['2025年报中期实施确认', evidence.confirmation],
                ].map(([label, source]) => {
                  const item = source as
                    | typeof evidence.interim_notice
                    | typeof evidence.revision
                    | typeof evidence.confirmation;
                  return (
                    <li key={String(label)}>
                      <a
                        href={item.document_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        referrerPolicy="no-referrer"
                      >
                        {String(label)}
                      </a>
                      <p>
                        {'published_on' in item
                          ? `公告发布日 ${item.published_on}`
                          : '年报公开发布日期未知'}{' '}
                        · {item.document_size.toLocaleString('zh-CN')} 字节
                      </p>
                      <p>
                        实际收取 <time dateTime={item.received_at}>{item.received_at}</time>
                      </p>
                      <code>SHA-256 {item.document_sha256}</code>
                    </li>
                  );
                })}
              </ol>
              {stored && (
                <dl className="sce-anchors">
                  <div>
                    <dt>本次来源收取开始 / 完成（UTC原值）</dt>
                    <dd>
                      {stored.started_at}
                      <br />
                      {stored.completed_at}
                    </dd>
                  </div>
                  <div>
                    <dt>数据库登记 / 本次检查（UTC原值）</dt>
                    <dd>
                      {stored.recorded_at}
                      <br />
                      {stored.checked_at}
                    </dd>
                  </div>
                  <div>
                    <dt>事实快照（公开语义摘要已复算）</dt>
                    <dd>
                      <code>{stored.snapshot_id}</code>
                    </dd>
                  </div>
                  <div>
                    <dt>原件收据（标识；客户端未复算私有原件）</dt>
                    <dd>
                      第 {stored.receipt_ordinal} 份<code>{stored.receipt_id}</code>
                    </dd>
                  </div>
                </dl>
              )}
            </div>
          </details>
        </>
      ) : !query.isFetching && !query.isError ? (
        <p className="sce-message">尚未收取独立分红实施依据；不能据此认定无分红或已支付。</p>
      ) : null}
    </div>
  );
}
