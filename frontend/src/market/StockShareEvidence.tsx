import { RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import { StockShareEvidenceApiError, type StockShareReceipt } from './stock-share-evidence-api';
import type { useStockShareEvidence } from './use-stock-share-evidence';
import './stock-share-evidence.css';

type Reading = ReturnType<typeof useStockShareEvidence>;
const quantity = (value: string) => BigInt(value).toLocaleString('zh-CN');
function message(error: unknown) {
  if (error instanceof StockShareEvidenceApiError) {
    if (error.code === 'INVALID_RESPONSE') return '股本依据响应未通过核验，已撤下旧依据。';
    if (error.status === 403) return '股本依据展示权限已撤回，已撤下旧依据。';
    if (error.status === 404) return '当前股本依据入口不可用，已撤下旧依据。';
  }
  return '股本依据读取未完成，不以舍入万股或演示数据补齐。';
}
export function StockShareEvidence({ reading }: { reading: Reading }) {
  const { query, response } = reading;
  const evidence = response?.state === 'stored' ? response.evidence : undefined;
  return (
    <div className="stock-share-value">
      <dt>期末总股本</dt>
      <dd>
        {evidence ? `${quantity(evidence.report.period_end_total_shares)} 股` : '待核验'}
        <small>
          {evidence
            ? `截至 ${evidence.report.report_period_end} · 完整整数股`
            : '独立精确股本尚未就绪，不以来源舍入值代替'}
        </small>
      </dd>
      <Button
        className="stock-share-reread"
        size="small"
        variant="ghost"
        disabled={query.isFetching}
        onClick={() => void query.refetch()}
        aria-label="重新读取股本依据"
      >
        <RefreshCw size={14} className={query.isFetching ? 'spin' : ''} />
        重新读取
      </Button>
      {query.isFetching && (
        <p className="stock-share-message" role="status">
          正在读取已存股本依据，不触发来源采集。{evidence ? '所列旧依据尚未确认更新。' : ''}
        </p>
      )}
      {query.isError && (
        <p className="stock-share-message stock-share-error" role="alert">
          {message(query.error)}
          {evidence ? ' 保留所列日期的原依据，本次更新未确认。' : ''}
        </p>
      )}
      {response?.state === 'not_collected' && (
        <p className="stock-share-message">尚未收取独立股本依据；读取不会启动采集。</p>
      )}
    </div>
  );
}
function Receipt({ label, receipt }: { label: string; receipt: StockShareReceipt }) {
  return (
    <div className="stock-share-receipt">
      <h4>
        {label} · 第 {receipt.ordinal} 份收据
      </h4>
      <dl className="stock-facts">
        <div>
          <dt>来源收取开始 / 完成（UTC原值）</dt>
          <dd>
            {receipt.started_at}
            <br />
            {receipt.completed_at}
          </dd>
        </div>
        <div>
          <dt>董事会 / 半报实际收取（UTC原值）</dt>
          <dd>
            {receipt.document_received_at.board}
            <br />
            {receipt.document_received_at.interim}
          </dd>
        </div>
        <div>
          <dt>数据库登记采样（非提交时刻）</dt>
          <dd>{receipt.recorded_at}</dd>
        </div>
        <div>
          <dt>原收据标识</dt>
          <dd>
            <code>{receipt.id}</code>
          </dd>
        </div>
      </dl>
    </div>
  );
}
export function StockShareEvidenceNotes({ reading }: { reading: Reading }) {
  const stored = reading.response?.state === 'stored' ? reading.response : undefined;
  if (!stored)
    return <p className="stock-section-note">独立股本依据尚未就绪；不推算当前总市值。</p>;
  const { cancellation, report } = stored.evidence;
  return (
    <div className="stock-share-notes">
      <h3>注销确认与两份独立来源</h3>
      <p>
        董事会公告记载于 {cancellation.cancelled_on} 完成回购注销{' '}
        {quantity(cancellation.cancelled_shares)} 股（仅日精度）， 总股本由{' '}
        {quantity(cancellation.prior_total_shares)} 股变为{' '}
        {quantity(cancellation.result_total_shares)} 股。 半报独立记载截至{' '}
        {report.report_period_end} 的期末总股本，两份数量精确相符。
      </p>
      <p>
        仅供展示；登记完成、完整股本变化与持有人单位转换覆盖仍未核验。报告期股数不能拼接另一日期价格推算当前总市值；不授予研究、模拟或交易许可。
      </p>
      <ol className="stock-share-sources">
        {[
          ['董事会决议 · 临2026-025', cancellation],
          ['2026年半年度报告', report],
        ].map(([label, value]) => {
          const item = value as typeof cancellation | typeof report;
          return (
            <li key={String(label)}>
              <h4>{String(label)}</h4>
              <a
                href={item.document_url}
                target="_blank"
                rel="noopener noreferrer"
                referrerPolicy="no-referrer"
              >
                {item.document_url}
              </a>
              <p>
                {'published_on' in item
                  ? `公告发布日 ${item.published_on}`
                  : '半报公开发布日期未知，不从上传路径推断'}{' '}
                · {item.document_size.toLocaleString('zh-CN')} 字节
              </p>
              <p>
                最近实际收取 <time dateTime={item.received_at}>{item.received_at}</time>
              </p>
              <code>SHA-256 {item.document_sha256}</code>
              <code>
                {item.source_id} · {item.parser_version}
              </code>
            </li>
          );
        })}
      </ol>
      <Receipt label="首次保存此事实快照" receipt={stored.first_receipt} />
      <Receipt label="最近来源收取" receipt={stored.latest_receipt} />
      <dl className="stock-facts">
        <div>
          <dt>公开事实快照 SHA-256</dt>
          <dd>
            <code>{stored.snapshot_id}</code>
          </dd>
        </div>
        <div>
          <dt>本次检查（UTC原值）</dt>
          <dd>{stored.checked_at}</dd>
        </div>
      </dl>
      <p>
        客户端仅复算公开语义摘要与股数关系；未重验私有PDF原字节或收据摘要。最近收取不改写首次来源时钟，也不证明自动持续运行。
      </p>
    </div>
  );
}
