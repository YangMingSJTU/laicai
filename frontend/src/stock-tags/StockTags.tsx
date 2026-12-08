import { getStockClassification } from './catalog';
import './stock-tags.css';

function Source({ label, url }: { label: string; url: string }) {
  let href: string | null = null;
  try {
    const parsed = new URL(url);
    if (['https:', 'http:'].includes(parsed.protocol) && !parsed.username && !parsed.password)
      href = parsed.href;
  } catch {
    // Missing provenance must not turn into a guessed link.
  }
  return (
    <p className="stock-tags-source">
      <span>来源：{label || '未提供'}</span>
      {href ? (
        <a href={href} target="_blank" rel="noopener noreferrer">
          查看来源
        </a>
      ) : (
        <span>来源链接未提供</span>
      )}
    </p>
  );
}

function SourceDate({ value }: { value: string | null }) {
  return value ? <time dateTime={value}>{value}</time> : <>来源未提供</>;
}

function ReceivedAt({ value }: { value: string | null }) {
  if (!value) return <>来源未提供</>;
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat('zh-CN', {
      timeZone: 'Asia/Shanghai',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hourCycle: 'h23',
    })
      .formatToParts(new Date(value))
      .map((part) => [part.type, part.value]),
  );
  return (
    <time dateTime={value}>
      {`${parts.year}-${parts.month}-${parts.day} ${parts.hour}:${parts.minute}:${parts.second}（上海时间）`}
    </time>
  );
}

/** Static classification provenance only. It never reads or derives quotes or signals. */
export function StockTags({ instrumentId, name }: { instrumentId: string; name: string }) {
  if (!instrumentId.startsWith('STOCK:')) return null;
  const record = getStockClassification(instrumentId, name);
  if (!record || record.instrumentId !== instrumentId || record.name !== name)
    return (
      <div className="stock-tags stock-tags-missing" data-stock-tags-instrument={instrumentId}>
        分类待补充
      </div>
    );

  const { industry, concepts } = record;
  const conceptItems = concepts.status === 'available' ? concepts.items : [];
  const conceptNote =
    concepts.status === 'unavailable'
      ? '概念待核实'
      : concepts.status === 'not_reported'
        ? '概念未报告'
        : conceptItems.length === 0
          ? '概念暂未列出'
          : null;

  return (
    <div className="stock-tags" data-stock-tags-instrument={instrumentId}>
      <div className="stock-tags-preview" aria-label="行业与概念摘要">
        {industry ? (
          <span className="stock-tags-badge stock-tags-industry" data-tag-kind="industry">
            {industry.name}
          </span>
        ) : (
          <span className="stock-tags-note">行业待补充</span>
        )}
        {conceptItems.slice(0, 2).map((item) => (
          <span className="stock-tags-badge" key={item.id} data-tag-kind="concept">
            {item.name}
          </span>
        ))}
        {conceptNote && <span className="stock-tags-note">{conceptNote}</span>}
      </div>
      <details className="stock-tags-details">
        <summary>
          <span className="stock-tags-chevron" aria-hidden="true">
            ›
          </span>
          分类详情
          {conceptItems.length > 2 && <span> · 另 {conceptItems.length - 2} 项概念</span>}
        </summary>
        <div className="stock-tags-provenance">
          <section aria-label="行业分类依据">
            <h4>行业分类</h4>
            {industry ? (
              <>
                <dl>
                  <div>
                    <dt>行业</dt>
                    <dd>{industry.name}</dd>
                  </div>
                  <div>
                    <dt>分类标准</dt>
                    <dd>{industry.standard || '来源未提供'}</dd>
                  </div>
                  <div>
                    <dt>来源日期</dt>
                    <dd>
                      <SourceDate value={industry.updatedOn} />
                    </dd>
                  </div>
                  <div>
                    <dt>抓取时间</dt>
                    <dd>
                      <ReceivedAt value={industry.receivedAt} />
                    </dd>
                  </div>
                </dl>
                <Source label={industry.sourceLabel} url={industry.sourceUrl} />
              </>
            ) : (
              <p className="stock-tags-note">行业分类待补充。</p>
            )}
          </section>
          <section aria-label="概念分类依据">
            <h4>已收录主题概念</h4>
            <p className="stock-tags-note">
              概念按东方财富板块口径收录，不含指数、交易资格及估值等分类；不代表主营业务认定或完整概念清单。
            </p>
            {conceptNote && (
              <p className="stock-tags-note">{conceptNote}；所属情况仍需按来源核对。</p>
            )}
            {conceptItems.length > 0 && (
              <ul className="stock-tags-all-concepts">
                {conceptItems.map((item) => (
                  <li key={item.id}>{item.name}</li>
                ))}
              </ul>
            )}
            <dl>
              <div>
                <dt>来源日期</dt>
                <dd>
                  <SourceDate value={concepts.updatedOn} />
                </dd>
              </div>
              <div>
                <dt>抓取时间</dt>
                <dd>
                  <ReceivedAt value={concepts.receivedAt} />
                </dd>
              </div>
            </dl>
            <Source label={concepts.sourceLabel} url={concepts.sourceUrl} />
          </section>
          <p className="stock-tags-note">分类为资料快照，未随五分钟行情刷新。</p>
        </div>
      </details>
    </div>
  );
}
