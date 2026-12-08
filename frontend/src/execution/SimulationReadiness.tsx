import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ArrowRight, Check, LockKeyhole, RefreshCw, ShieldCheck } from 'lucide-react';
import { Button } from '../components/ui/button';
import { apiErrorMessage, getInstruments, type Instrument } from '../market/api';
import { readSession } from '../market/fixtures';
import { CATEGORIES, getReadiness, type Category, type Readiness } from './readiness-api';
import { SourceInventory } from './SourceInventory';
import './readiness.css';

const labels: Record<Category, [string, string]> = {
  market: ['行情覆盖', '已完成的原始日线、成交量单位与输入时点。'],
  calendar: ['交易日历', '明确开闭市时点，覆盖历史与下一执行窗口。'],
  actions: ['公司行动', '分红与拆合股覆盖、已知事件适配；空列表不等于无事件。'],
  rules: ['交易规则', '费用、手数、价格刻度及执行核心实际支持的规则。'],
};
const reasons: Record<string, string> = {
  EVIDENCE_MISSING: '尚无获准的自动数据证据',
  IDENTITY_NOT_VERIFIED: '品种身份尚未核验',
  SOURCE_NOT_APPROVED: '来源使用条件尚未批准',
  EVIDENCE_STALE: '证据已超过新鲜度要求',
  LATEST_MARKET_DATA_STALE: '最近完整行情已过期',
  COVERAGE_INCOMPLETE: '证据未覆盖所需区间',
  COVERAGE_UNPROVEN: '尚无完整覆盖证明',
  KNOWN_EVENT_ADAPTATION_UNPROVEN: '已知公司行动尚未通过适配验收',
  EXECUTION_FEATURE_UNSUPPORTED: '执行核心尚不支持所需规则',
  FREE_AUTOMATIC_SOURCE_REQUIRED: '来源不满足免费自动获取要求',
};
function stamp(value: string | null) {
  return value
    ? `${new Intl.DateTimeFormat('zh-CN', {
        timeZone: 'UTC',
        dateStyle: 'short',
        timeStyle: 'medium',
        hour12: false,
      }).format(new Date(value))} UTC`
    : '尚未确定';
}

function ReadinessResult({ instrument }: { instrument: Instrument }) {
  const query = useQuery({
    queryKey: ['service', 'v1', 'simulation-readiness', instrument.id],
    queryFn: async ({ signal }) => {
      // Start before the HTTP request: network time must not extend source approval.
      const startedAt = performance.now();
      return { report: await getReadiness(instrument, signal), startedAt };
    },
    staleTime: 0,
    retry: false,
  });
  // A failed refresh never leaves a previous green status presented as current approval.
  if (query.isError || query.isPending)
    return (
      <div className="sr-notice" role={query.isError ? 'alert' : 'status'}>
        <strong>{query.isError ? '数据门槛读取失败' : '正在读取服务端核验结果…'}</strong>
        <p>
          {query.isError
            ? apiErrorMessage(query.error)
            : '核对四类证据，不创建账户，也不会触发行情采集。'}
        </p>
        {query.isError && (
          <Button
            variant="outline"
            size="small"
            onClick={() => void query.refetch()}
            disabled={query.isFetching}
          >
            <RefreshCw size={14} />
            重试数据核验
          </Button>
        )}
      </div>
    );
  return (
    <ReadinessSummary
      key={query.dataUpdatedAt}
      data={query.data.report}
      startedAt={query.data.startedAt}
      instrument={instrument}
      refreshing={query.isFetching}
      refresh={() => void query.refetch()}
    />
  );
}

function ReadinessSummary({
  data,
  startedAt,
  instrument,
  refreshing,
  refresh,
}: {
  data: Readiness;
  startedAt: number;
  instrument: Instrument;
  refreshing: boolean;
  refresh: () => void;
}) {
  const expiries = data.capabilities.flatMap((item) =>
    item.status === 'ready' && item.valid_until ? [Date.parse(item.valid_until)] : [],
  );
  if (data.valid_until) expiries.push(Date.parse(data.valid_until));
  const lifetime = expiries.length ? Math.min(...expiries) - Date.parse(data.checked_at) : Infinity;
  const [expired, setExpired] = useState(() => performance.now() - startedAt >= lifetime);
  useEffect(() => {
    if (!Number.isFinite(lifetime)) return;
    const expire = window.setTimeout(
      () => setExpired(true),
      Math.max(0, Math.min(2_147_483_647, lifetime - (performance.now() - startedAt))),
    );
    return () => window.clearTimeout(expire);
  }, [lifetime, startedAt]);
  const historical = refreshing || expired;
  const count = data.capabilities.filter((item) => item.status === 'ready').length;
  return (
    <>
      <div className="sr-result-heading">
        <div>
          <strong>{historical ? '—' : count} / 4 项数据前置通过</strong>
          <p>
            {refreshing
              ? '重新核验中，上次结果不代表当前状态。'
              : expired
                ? '证据有效期已过，请重新核验。'
                : data.formal_data_ready
                  ? '本次数据核验通过；账户、账本和恢复仍需独立验收。'
                  : '条件未齐，不会从缺失证据推断可交易。'}
          </p>
        </div>
        <Button variant="link" size="small" disabled={refreshing} onClick={refresh}>
          <RefreshCw size={14} />
          {refreshing ? '核验中…' : '重新核验'}
        </Button>
      </div>
      <div className="sr-capabilities">
        {CATEGORIES.map((category, index) => {
          const item = data.capabilities.find((entry) => entry.category === category)!;
          const first = data.reasons.find((reason) => reason.category === category);
          return (
            <article className="sr-capability" key={category} aria-label={labels[category][0]}>
              <div className="sr-capability-top">
                <span className="sr-number">0{index + 1}</span>
                <span
                  className={`badge ${!historical && item.status === 'ready' ? 'badge-blue' : 'badge-neutral'}`}
                >
                  {!historical && item.status === 'ready' ? (
                    <Check size={12} />
                  ) : (
                    <LockKeyhole size={12} />
                  )}
                  {refreshing
                    ? '正在核验'
                    : expired
                      ? '待重新核验'
                      : item.status === 'ready'
                        ? '本次通过'
                        : '尚未通过'}
                </span>
              </div>
              <h3>{labels[category][0]}</h3>
              <p>{labels[category][1]}</p>
              <strong className="sr-reason">
                {historical
                  ? '上次记录仅供查看，请以重新核验结果为准。'
                  : first
                    ? (reasons[first.code] ?? '证据尚未通过完整校验')
                    : '证据满足本次检查要求'}
              </strong>
            </article>
          );
        })}
      </div>
      <p className="sr-checked">
        服务核验于 {stamp(data.checked_at)} · 只表示这个时点的结果，不是开户许可。
      </p>
      <details className="sr-details">
        <summary>展开证据与阻断原因</summary>
        <dl>
          <div>
            <dt>数据范围</dt>
            <dd>
              {data.data_mode === 'unavailable' ? '未接入 · 不使用演示数据兜底' : '真实证据检查'}
            </dd>
          </div>
          <div>
            <dt>身份 / 币种 / 时区</dt>
            <dd>
              {instrument.id} · {data.currency} · {data.timezone}
            </dd>
          </div>
          <div>
            <dt>可用至</dt>
            <dd>{stamp(data.valid_until)}</dd>
          </div>
          <div>
            <dt>下一执行窗口</dt>
            <dd>
              {data.next_session
                ? `${stamp(data.next_session.opens_at)} → ${stamp(data.next_session.closes_at)}`
                : '无可用窗口，不按工作日猜测'}
            </dd>
          </div>
          <div>
            <dt>执行实现指纹</dt>
            <dd>
              <code>{data.execution_code_hash}</code>
            </dd>
          </div>
        </dl>
        {data.reasons.length > 0 && (
          <ul>
            {data.reasons.map((reason, index) => (
              <li key={`${reason.category}-${reason.code}-${index}`}>
                <strong>{labels[reason.category as Category]?.[0] ?? '整体检查'}</strong> ·{' '}
                {reasons[reason.code] ?? '证据尚未通过完整校验'}
                <br />
                <code>{reason.code}</code>
                {reason.evidence_id && (
                  <>
                    {' '}
                    · 证据 <code>{reason.evidence_id}</code>
                  </>
                )}
              </li>
            ))}
          </ul>
        )}
        <p>
          仅接受免费、自动、已核验的数据来源。来源失败不切换收费源，也不以人工补录替代；每次订单提交前仍须重新检查。
        </p>
      </details>
    </>
  );
}

export function SimulationReadiness({ onBack }: { onBack: () => void }) {
  const [selected, setSelected] = useState(() => {
    const saved = readSession<unknown>('laicai.real-instrument', null);
    return typeof saved === 'string' ? saved : '';
  });
  const catalog = useQuery({
    queryKey: ['service', 'v1', 'catalog', ''],
    queryFn: ({ signal }) => getInstruments('', signal),
    staleTime: 30_000,
    retry: false,
  });
  const instrument =
    catalog.data?.items.find((item) => item.id === selected) ?? catalog.data?.items[0];
  return (
    <section className="panel sr-panel" aria-label="模拟数据就绪检查">
      <div className="sr-heading">
        <div className="sr-heading-icon">
          <ShieldCheck size={23} />
        </div>
        <div>
          <span className="eyebrow">DATA READINESS / 数据前置核验</span>
          <h2>模拟盘正在等待前置能力</h2>
        </div>
        <span className="badge badge-neutral">尚未开放</span>
      </div>
      <p className="sr-intro">
        先核验数据，再建立账户。四类证据全部通过也不等于已启用模拟，执行与持久化账本须单独验收。
      </p>
      {catalog.isError ? (
        <div className="sr-notice" role="alert">
          <strong>品种目录读取失败</strong>
          <p>{apiErrorMessage(catalog.error)}</p>
          <Button variant="outline" onClick={() => void catalog.refetch()}>
            重试品种目录
          </Button>
        </div>
      ) : catalog.isPending ? (
        <p className="sr-notice" role="status">
          正在读取可核验的品种…
        </p>
      ) : !instrument ? (
        <p className="sr-notice">当前目录没有可核验品种。</p>
      ) : (
        <>
          <label className="sr-selector">
            核验品种
            <select
              aria-label="核验品种"
              value={instrument.id}
              onChange={(event) => setSelected(event.target.value)}
            >
              {catalog.data.items.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name} · {item.id}
                </option>
              ))}
            </select>
          </label>
          <SourceInventory key={`inventory:${instrument.id}`} instrument={instrument} />
          <ReadinessResult key={instrument.id} instrument={instrument} />
        </>
      )}
      <div className="sr-bottom">
        <p>没有虚构账户、初始收益或补造的历史订单。</p>
        <Button variant="outline" onClick={onBack}>
          返回市场观察
          <ArrowRight size={15} />
        </Button>
      </div>
    </section>
  );
}
