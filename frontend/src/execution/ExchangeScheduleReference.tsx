import { useEffect, useState } from 'react';
import { Button } from '../components/ui/button';
import type { Instrument } from '../market/api';
import {
  exchangeSessionReferenceError,
  getExchangeSessionReference,
  supportsExchangeSessionReference,
  type ExchangeSessionReference,
} from './exchange-session-reference-api';
import './exchange-session-reference.css';

const segmentLabels: Record<string, string> = {
  opening_auction: '开盘集合竞价',
  continuous_am: '上午连续竞价',
  continuous_pm: '下午连续竞价',
  closing_auction: '收盘集合竞价',
};
const sourceLabels: Record<string, string> = {
  rule_notice: '2026年交易规则发布通知',
  rules: '2026年交易规则正文',
  deferred: '暂缓实施条款',
  holidays: '2026年全年休市安排',
};
function stamp(value: string): string {
  return `${new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'UTC',
    dateStyle: 'short',
    timeStyle: 'medium',
    hour12: false,
  }).format(new Date(value))} UTC`;
}
type ReadState =
  | { status: 'pending' }
  | { status: 'failed'; error: unknown }
  | { status: 'ready'; value: ExchangeSessionReference };

function ReferenceReader({ instrument }: { instrument: Instrument }) {
  const { id, symbol, venue, currency, timezone, asset_type, verification_status } = instrument;
  const [attempt, setAttempt] = useState(0);
  const [read, setRead] = useState<ReadState>({ status: 'pending' });
  useEffect(() => {
    const controller = new AbortController();
    let live = true;
    void getExchangeSessionReference(
      { id, symbol, venue, currency, timezone, asset_type, verification_status },
      controller.signal,
    ).then(
      (value) => {
        if (live && !controller.signal.aborted) setRead({ status: 'ready', value });
      },
      (error: unknown) => {
        if (live && !controller.signal.aborted) setRead({ status: 'failed', error });
      },
    );
    return () => {
      live = false;
      controller.abort();
    };
  }, [id, symbol, venue, currency, timezone, asset_type, verification_status, attempt]);
  const reference = read.status === 'ready' ? read.value.reference : null;
  return (
    <div className="esr-body">
      <p className="esr-limits">
        常规时段参考，不是实际开盘记录；全年公告未证明全部临时停市，未核完整费用与执行规则。
        不作为开盘成交依据，也不改变模拟许可。
      </p>
      {read.status === 'pending' ? (
        <p className="esr-message" role="status">
          正在读取已存时段参考…
        </p>
      ) : read.status === 'failed' ? (
        <p className="esr-message esr-error" role="alert">
          {exchangeSessionReferenceError(read.error)}
        </p>
      ) : reference === null ? (
        <p className="esr-message">尚未保存已核验的官方时段参考，不用工作日或演示时段补齐。</p>
      ) : (
        <>
          <div className="esr-heading">
            <h5>上交所常规竞价时段</h5>
            <span>北京时间 · {reference.effective_from} 起适用</span>
          </div>
          <dl className="esr-segments">
            {reference.segments.map((segment) => (
              <div key={segment.kind}>
                <dt>{segmentLabels[segment.kind]}</dt>
                <dd>
                  {segment.start}–{segment.end}
                </dd>
              </div>
            ))}
          </dl>
          <p className="esr-calendar">
            {reference.calendar_year}年预定开市 {reference.scheduled_days} 日，
            {reference.first_scheduled_day} 至 {reference.last_scheduled_day}。
            这是全年计划天数，不表示全年均使用7月6日起的规则。 不证明每一日实际开市或排除临时调整。
          </p>
          <details className="esr-evidence">
            <summary>查看4份官方原件与记录</summary>
            <dl className="esr-clocks">
              <div>
                <dt>本次参考登记</dt>
                <dd>{stamp(reference.recorded_at)}</dd>
              </div>
              <div>
                <dt>本次来源最新收取</dt>
                <dd>{stamp(reference.received_at)}</dd>
              </div>
              <div>
                <dt>本次读取检查</dt>
                <dd>{stamp(read.status === 'ready' ? read.value.checked_at : '')}</dd>
              </div>
              <div>
                <dt>参考记录标识</dt>
                <dd className="esr-hash">{reference.evidence_id}</dd>
              </div>
            </dl>
            <ol className="esr-sources">
              {reference.sources.map((source) => (
                <li key={source.kind}>
                  <a href={source.url} target="_blank" rel="noopener noreferrer">
                    {sourceLabels[source.kind]}
                  </a>
                  <p>
                    发布日 {source.published_on} · {source.byte_length.toLocaleString('zh-CN')} 字节
                  </p>
                  <p>实际收取 {stamp(source.received_at)}</p>
                  <p className="esr-hash">SHA-256 {source.sha256}</p>
                </li>
              ))}
            </ol>
          </details>
        </>
      )}
      <Button
        className="esr-reread"
        variant="link"
        size="small"
        disabled={read.status === 'pending'}
        onClick={() => {
          setRead({ status: 'pending' });
          setAttempt((value) => value + 1);
        }}
      >
        重新读取时段参考
      </Button>
      <p className="esr-note">
        此处只读取已存审核版本，不表示已检查后续修订；不连接交易所、不采集数据或启动任务。
      </p>
    </div>
  );
}

function ReferenceDisclosure({ instrument }: { instrument: Instrument }) {
  const [expanded, setExpanded] = useState(false);
  return (
    <details
      className="esr-reference"
      open={expanded}
      onToggle={(event) => setExpanded(event.currentTarget.open)}
    >
      <summary>查看交易所常规时段参考</summary>
      {expanded && <ReferenceReader key={instrument.id} instrument={instrument} />}
    </details>
  );
}

export function ExchangeScheduleReference({ instrument }: { instrument: Instrument }) {
  if (!supportsExchangeSessionReference(instrument)) return null;
  return <ReferenceDisclosure key={instrument.id} instrument={instrument} />;
}
