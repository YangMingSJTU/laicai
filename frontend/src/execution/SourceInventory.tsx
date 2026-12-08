import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Database, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import type { Instrument } from '../market/api';
import { ExchangeScheduleReference } from './ExchangeScheduleReference';
import {
  getSourceInventory,
  SOURCE_CATEGORIES,
  sourceInventoryError,
  type CalendarCollectionReceipt,
  type SourceCategory,
  type SourceInventoryItem,
} from './source-inventory-api';
import './source-inventory.css';

const labels: Record<SourceCategory, { short: string; accessible: string }> = {
  market: { short: '日线行情', accessible: '已存行情记录' },
  calendar: { short: '交易日历', accessible: '已存交易日历' },
  opening: { short: '开盘确认', accessible: '开盘确认依据' },
  actions: { short: '公司行动', accessible: '公司行动覆盖' },
  rules: { short: '交易规则', accessible: '当前交易规则' },
};
const explanations: Record<string, string> = {
  RESEARCH_RECORDS_NOT_SIMULATION_APPROVAL: '研究记录不能提升为模拟授权。',
  REAL_SIMULATION_NOT_APPROVED: '真实模拟用途尚未批准。',
  SOURCE_NOT_APPROVED: '来源尚未取得本项模拟用途批准。',
  LATEST_MARKET_DATA_STALE: '最近完整行情需要更新；已存不代表当前可用。',
  CALENDAR_REFRESH_REQUIRED: '日历需要独立更新与复核。',
  EVIDENCE_MISSING: '尚无本项可信记录。',
  COVERAGE_UNPROVEN: '尚不能证明区间完整覆盖。',
  SIMULATION_USE_NOT_APPROVED: '已有研究数据，但尚未批准用于正式模拟。',
  OPENING_LIQUIDITY_UNPROVEN: '日线成交量不能证明开盘可成交的数量。',
  OPEN_TIMES_NOT_CAPTURED: '尚未保留带实际收取时间的原开盘记录。',
  OPENING_EVIDENCE_MISSING: '缺少开盘执行确认依据，不能推断成交。',
  ACTION_COVERAGE_MISSING: '尚无覆盖所需区间的公司行动依据；缺失不等于没有分红或拆合股。',
  RULE_EVIDENCE_MISSING: '尚无当前有效的费用、交易单位与执行规则依据。',
  MARKET_EVIDENCE_MISSING: '尚无可读取的封存行情记录。',
  CALENDAR_EVIDENCE_MISSING: '尚无可读取的封存交易日历。',
  SEALED_INPUT_INVALID: '封存记录未通过校验，不将异常记录算作可用库存。',
  CALENDAR_COVERAGE_ENDED: '交易日历覆盖已结束，需要更新后重新核验。',
  SOURCE_COVERAGE_ENDED: '来源覆盖已结束，不代表后续区间仍有记录。',
  CALENDAR_COLLECTION_RECEIPT_MISSING: '日历记录已存，但尚无与它配对的独立采集收据。',
  CALENDAR_COLLECTION_RECEIPT_INVALID:
    '配对的最新采集收据未通过核验；日历记录仍保留，不回退旧收据。',
};
function stamp(value: string | null) {
  return value === null
    ? '未知'
    : `${new Intl.DateTimeFormat('zh-CN', {
        timeZone: 'UTC',
        dateStyle: 'short',
        timeStyle: 'medium',
        hour12: false,
      }).format(new Date(value))} UTC`;
}
function CalendarReceiptDetails({ receipt }: { receipt: CalendarCollectionReceipt }) {
  return (
    <details className="si-details">
      <summary>展开日历采集收据</summary>
      <dl>
        <div className="si-full">
          <dt>采集收据标识</dt>
          <dd>{receipt.id}</dd>
        </div>
        <div className="si-full">
          <dt>配对日历标识</dt>
          <dd>{receipt.calendar_snapshot_id}</dd>
        </div>
        <div className="si-full">
          <dt>SDK 查询区间</dt>
          <dd>
            {receipt.request_start} — {receipt.request_end}
          </dd>
        </div>
        <div className="si-full">
          <dt>SDK 请求开始时点</dt>
          <dd>{receipt.request_started_at}</dd>
        </div>
        <div className="si-full">
          <dt>父进程实际收取时点</dt>
          <dd>{receipt.received_at}</dd>
        </div>
        <div className="si-full">
          <dt>数据库登记时点</dt>
          <dd>{receipt.registered_at}</dd>
        </div>
        <div>
          <dt>SDK 解码结果大小</dt>
          <dd>{receipt.stdout_bytes.toLocaleString('zh-CN')} 字节</dd>
        </div>
        <div className="si-full">
          <dt>SDK 解码结果 SHA-256</dt>
          <dd>{receipt.stdout_sha256}</dd>
        </div>
        <div className="si-full">
          <dt>元数据 SHA-256</dt>
          <dd>{receipt.metadata_sha256}</dd>
        </div>
      </dl>
      <p className="si-unknown">
        仅保留 SDK 解码结果的采集依据，不是上游网络原文、行情原始响应或开盘成交证明。
        数据库登记时点不是提交完成时点；该收据不授予模拟用途。
      </p>
    </details>
  );
}
function RecordDetails({ item }: { item: SourceInventoryItem }) {
  const calendarPresent = item.category === 'calendar' && item.record_status === 'present';
  const receiptInvalid = item.blockers.includes('CALENDAR_COLLECTION_RECEIPT_INVALID');
  return (
    <section className="si-record" aria-label={labels[item.category].accessible}>
      <div className="si-record-heading">
        <h4>{labels[item.category].short}</h4>
        <span className={`si-state si-state-${item.record_status}`}>
          {item.record_status === 'present'
            ? '已存研究记录'
            : item.record_status === 'invalid'
              ? '记录校验异常'
              : '尚无可信记录'}
        </span>
      </div>
      {calendarPresent && (
        <p className="si-context">
          <strong>
            {item.collection_receipt
              ? '已配对 SDK 采集收据'
              : receiptInvalid
                ? '采集收据异常，日历记录仍保留'
                : '尚无配对的采集收据'}
          </strong>
        </p>
      )}
      {item.record_status === 'present' ? (
        <dl>
          <div>
            <dt>记录数量</dt>
            <dd>
              {item.record_count === null
                ? '未知'
                : `${item.record_count.toLocaleString('zh-CN')} 条`}
            </dd>
          </div>
          <div>
            <dt>覆盖区间</dt>
            <dd>
              {item.coverage_start === null
                ? '未知'
                : `${item.coverage_start} — ${item.coverage_end}`}
            </dd>
          </div>
          <div>
            <dt>
              {item.category === 'market'
                ? '封存截止'
                : item.category === 'calendar'
                  ? '日历证据时点'
                  : '记录时点'}
            </dt>
            <dd>{stamp(item.as_of)}</dd>
          </div>
          <div>
            <dt>
              {item.category === 'market'
                ? '成员最新实际收取'
                : item.category === 'calendar'
                  ? 'SDK 实际收取时间'
                  : '实际收取时间'}
            </dt>
            <dd>{item.received_at === null ? '无独立收取记录' : stamp(item.received_at)}</dd>
          </div>
          <div>
            <dt>来源发布时间</dt>
            <dd>
              {item.source_published_at === null
                ? '未知或未统一提供'
                : stamp(item.source_published_at)}
            </dd>
          </div>
          <div>
            <dt>来源 / 日历标识</dt>
            <dd>{item.source_ids.length ? item.source_ids.join(' · ') : '未知'}</dd>
          </div>
          <div className="si-full">
            <dt>封存记录标识</dt>
            <dd>{item.evidence_id ?? '未知'}</dd>
          </div>
        </dl>
      ) : (
        <p className="si-unknown">
          记录数量 / 覆盖 / 来源：<span>未知</span>
        </p>
      )}
      {calendarPresent && item.collection_receipt && (
        <CalendarReceiptDetails receipt={item.collection_receipt} />
      )}
      <ul className="si-blockers">
        {item.blockers.map((code) => (
          <li key={code}>
            <span>{explanations[code] ?? '本项仍有未满足条件，不能作为模拟许可。'}</span>
            <code>{code}</code>
          </li>
        ))}
      </ul>
    </section>
  );
}
export function SourceInventory({ instrument }: { instrument: Instrument }) {
  const [expanded, setExpanded] = useState(false);
  const query = useQuery({
    queryKey: ['service', 'v2', 'simulation-source-inventory', instrument.id],
    queryFn: ({ signal }) => getSourceInventory(instrument, signal),
    staleTime: 30_000,
    retry: false,
  });
  const present = query.data?.items.filter((item) => item.record_status === 'present') ?? [];
  return (
    <section className="si-inventory" aria-label="已存来源与模拟缺项">
      <div className="si-heading">
        <div>
          <Database size={15} />
          <h3>来源库存</h3>
        </div>
        <Button
          variant="link"
          size="small"
          disabled={query.isFetching}
          onClick={() => void query.refetch()}
        >
          <RefreshCw size={13} />
          刷新来源库存
        </Button>
      </div>
      <p className="si-intro">已存研究数据，不是模拟许可；不代表实时可用或已获正式审批。</p>
      {query.isPending ? (
        <p className="si-message" role="status">
          正在读取已存来源…
        </p>
      ) : query.isError ? (
        <p className="si-message si-error" role="alert">
          {sourceInventoryError(query.error)}
        </p>
      ) : (
        <>
          <div className="si-summary">
            <span className="si-pill">仅研究库存</span>
            <p>
              {present.length
                ? present
                    .map(
                      (item) =>
                        `${labels[item.category].short} ${item.record_count === null ? '数量未知' : `${item.record_count.toLocaleString('zh-CN')} 条`}`,
                    )
                    .join(' · ')
                : '暂无可读取的已存研究记录，未使用演示数据补齐。'}
            </p>
          </div>
          <p className="si-checked">
            库存检查于 {stamp(query.data.checked_at)}
            {query.isFetching ? ' · 正在刷新，上次库存仅供查看。' : ' · 各项来源时点分别保留。'}
          </p>
          <details
            className="si-details"
            open={expanded}
            onToggle={(event) => setExpanded(event.currentTarget.open)}
          >
            <summary>展开来源库存明细</summary>
            <div className="si-records">
              {SOURCE_CATEGORIES.map((category) => (
                <RecordDetails
                  key={category}
                  item={query.data.items.find((item) => item.category === category)!}
                />
              ))}
            </div>
            <p className="si-context">
              已发布视图：{query.data.view_context ?? '暂无封存视图'}
              。缺少开盘、公司行动或交易规则记录时不会推断可交易。
            </p>
            {expanded && <ExchangeScheduleReference key={instrument.id} instrument={instrument} />}
          </details>
        </>
      )}
    </section>
  );
}
