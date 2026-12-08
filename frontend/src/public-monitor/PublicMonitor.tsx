import { useEffect, useRef, useState } from 'react';
import {
  Activity,
  ArrowDownRight,
  ArrowUpRight,
  Bell,
  Check,
  Crosshair,
  Eye,
  LockKeyhole,
  ChevronDown,
  RefreshCw,
  ShieldAlert,
  TrendingUp,
} from 'lucide-react';
import { Button } from '../components/ui/button';
import { WholePageUpdate } from '../components/WholePageUpdate';
import type { MonitorAlert, MonitorRule } from '../monitor/monitor-contract';
import { monitorPriceChange } from '../monitor/monitor-format';
import { MonitorNotificationCursor } from '../monitor/monitor-notifications';
import {
  sampledMonitor,
  sampledAlert,
  monitorSampleState,
  monitorSourceDelay,
  monitorLastKnown,
  monitorHistoryReason,
} from '../monitor/monitor-reading';
import type { PublicMonitorConfig } from './config';
import { usePublicMonitor } from './use-public-monitor';
import { PublicThemeToggle } from './PublicThemeToggle';
import { StockTags } from '../stock-tags/StockTags';

const stamp = (value: string | null | undefined) =>
  value
    ? new Date(value).toLocaleString('zh-CN', {
        timeZone: 'Asia/Shanghai',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false,
      })
    : '尚无数据';
const label = (side: 'buy' | 'sell') => (side === 'buy' ? '买入候选' : '卖出候选');
const direction = (value: 'cross_above' | 'cross_below') =>
  value === 'cross_above' ? '价格上穿' : '价格下穿';

const eventState = (alert: MonitorAlert, active: boolean) =>
  active
    ? '原有效期内'
    : Date.parse(alert.valid_until) <= Date.now()
      ? '历史 · 已过原有效期'
      : '历史 · 当前未确认为有效';

function Evidence({ alert, active }: { alert: MonitorAlert; active: boolean }) {
  return (
    <div className="public-evidence">
      <dl>
        <div>
          <dt>原条件</dt>
          <dd>
            {label(alert.side)} · {direction(alert.direction)} {alert.threshold}
          </dd>
        </div>
        <div>
          <dt>{sampledAlert(alert) ? '当次采样价' : '原触发价'}</dt>
          <dd>{alert.price}</dd>
        </div>
        <div>
          <dt>源行情时间 · 上海</dt>
          <dd>{stamp(alert.quote_at)}</dd>
        </div>
        <div>
          <dt>发现时间 · 上海</dt>
          <dd>{stamp(alert.triggered_at)}</dd>
        </div>
        <div>
          <dt>原有效期至 · 上海</dt>
          <dd>{stamp(alert.valid_until)}</dd>
        </div>
        <div>
          <dt>原规则版本</dt>
          <dd>v{alert.rule_version}</dd>
        </div>
        <div>
          <dt>来源</dt>
          <dd>{alert.source_id}</dd>
        </div>
        <div>
          <dt>当前状态</dt>
          <dd>{eventState(alert, active)}</dd>
        </div>
      </dl>
      <p>
        {sampledAlert(alert)
          ? '本次检查发现越过原阈值，采样间实际突破时间未知。'
          : '这是原价格条件的触发记录，请结合当前行情判断。'}
        历史记录保留，不代表此刻价格或交易建议。
      </p>
    </div>
  );
}

function Rules({ rules }: { rules: MonitorRule[] }) {
  return (
    <ul className="public-rules-list">
      {rules.map((rule) => (
        <li key={rule.id} data-rule-id={rule.id}>
          <div>
            <strong>{label(rule.side)}</strong>
            <span className={rule.enabled ? 'public-rule-enabled' : 'public-rule-disabled'}>
              {rule.enabled ? '已启用' : '已停用'}
            </span>
          </div>
          <p>
            {direction(rule.direction)} <b>{rule.threshold}</b>
          </p>
          <small>
            {rule.instrument_id} · 版本 {rule.version}
          </small>
        </li>
      ))}
    </ul>
  );
}

export function PublicMonitor({
  config,
  embedded = false,
}: {
  config: PublicMonitorConfig;
  embedded?: boolean;
}) {
  const Content = embedded ? 'section' : 'main';
  const read = usePublicMonitor(config);
  const snapshot = read.response;
  const sample = sampledMonitor(snapshot) ? snapshot : undefined;
  const quotesCurrent = read.current;
  const documentVisible = read.visible;
  const activeAlertIds = read.activeAlertIds;
  const instruments = snapshot?.instruments ?? [];
  const rules = snapshot?.rules ?? [];
  const alerts = snapshot?.alerts ?? [];
  const activeAlerts = alerts.filter((alert) => activeAlertIds.has(alert.id));
  const enabledRules = rules.filter((rule) => rule.enabled);
  const instrumentIds = new Set(instruments.map((item) => item.instrument_id));
  const otherRules = rules.filter((rule) => !instrumentIds.has(rule.instrument_id));
  const [dataDetailsOpen, setDataDetailsOpen] = useState(false);
  const [allRecordsOpen, setAllRecordsOpen] = useState(false);
  const [openEvidence, setOpenEvidence] = useState<Record<string, boolean>>({});
  const [cardEvidence, setCardEvidence] = useState<Record<string, string>>({});
  // Only reading identities are retained; facts still come from the admitted response.
  const [readingIds, setReadingIds] = useState<string[] | null>(null);
  const alertById = new Map(alerts.map((alert) => [alert.id, alert]));
  const orderedAlerts = readingIds
    ? readingIds.map((id) => alertById.get(id)).filter((alert) => alert !== undefined)
    : alerts;
  const newRecordCount = readingIds
    ? alerts.filter((alert) => !readingIds.includes(alert.id)).length
    : 0;
  const visibleAlerts = allRecordsOpen ? orderedAlerts : orderedAlerts.slice(0, 3);
  const [armedAt, setArmedAt] = useState<number | null>(null);
  const [permissionPending, setPermissionPending] = useState(false);
  const [notificationStatus, setNotificationStatus] =
    useState('仅在明确开启后发送新的浏览器提醒。');
  const notificationCursor = useRef(new MonitorNotificationCursor());
  const permissionOwner = useRef({ mounted: true, attempt: 0, busy: false });
  const closed =
    read.current &&
    instruments.length > 0 &&
    instruments.every((item) => item.availability === 'closed');
  const status = !read.visible
    ? '页面已暂停读取'
    : read.error
      ? '公开行情暂不可用'
      : !snapshot
        ? '正在核对行情'
        : sample
          ? monitorSampleState(sample, !read.current && snapshot.quote_status === 'ready')
          : snapshot.quote_status === 'unconfigured'
            ? '分钟行情尚未配置'
            : closed
              ? '当前为非交易时段'
              : read.current
                ? '分钟行情已核对'
                : '行情需要更新';
  const unread = read.error
    ? '本次读取未完成，数量与条件待确认。'
    : !read.visible
      ? '页面隐藏期间暂停读取，返回后重新核对。'
      : '正在读取已保存状态，数量与条件待确认。';
  const ruleNote = !snapshot
    ? unread
    : !rules.length
      ? '尚未配置提醒条件，由页面维护者在本机配置后同步，访客无需配置。'
      : !enabledRules.length
        ? '已保存条件全部停用，当前不会产生新的条件提醒。'
        : !read.current
          ? '当前行情未就绪，条件与历史记录仍可查看；当前候选待核对。'
          : closed
            ? '当前为非交易时段，条件保留，历史记录可回看。'
            : '已启用条件等待后续有效样本穿越；空列表不代表行情持续在线。';
  useEffect(() => {
    const owner = permissionOwner.current;
    owner.mounted = true;
    const hide = () => {
      if (document.visibilityState === 'hidden') owner.attempt++;
    };
    document.addEventListener('visibilitychange', hide);
    return () => {
      owner.mounted = false;
      owner.attempt++;
      document.removeEventListener('visibilitychange', hide);
    };
  }, [config.public_api_origin]);
  useEffect(() => {
    if (!snapshot) return;
    const fresh = notificationCursor.current.consume(snapshot.alerts, Date.now(), armedAt);
    if (!quotesCurrent || !documentVisible || armedAt === null || !('Notification' in window))
      return;
    for (const alert of fresh) {
      if (!activeAlertIds.has(alert.id) || Notification.permission !== 'granted') continue;
      try {
        new Notification(`${label(alert.side)} · ${alert.name}`, {
          body: sampledAlert(alert)
            ? `本次检查发现越过 ${alert.threshold}（${direction(alert.direction)}），采样价 ${alert.price}。采样间的实际突破时间未知。`
            : `${direction(alert.direction)} ${alert.threshold}，触发价 ${alert.price}。请核对当前行情。`,
          tag: `laicai-public-monitor-${alert.id}`,
        });
      } catch {
        /* The in-page event remains available if system notifications are unavailable. */
      }
    }
  }, [snapshot, quotesCurrent, documentVisible, activeAlertIds, armedAt]);

  async function enableNotifications() {
    const owner = permissionOwner.current;
    if (owner.busy || armedAt !== null) return;
    if (!('Notification' in window)) {
      setNotificationStatus('当前浏览器不支持通知，请查看站内提示。');
      return;
    }
    const attempt = ++owner.attempt;
    owner.busy = true;
    setPermissionPending(true);
    const current = () =>
      owner.mounted && owner.attempt === attempt && document.visibilityState !== 'hidden';
    try {
      const result = await Notification.requestPermission();
      if (!current()) return;
      if (result === 'granted') {
        setArmedAt(Date.now());
        setNotificationStatus('浏览器提醒已开启，只提示开启后新鲜、有效的新事件。');
      } else setNotificationStatus('通知未获允许，站内提示仍可查看。');
    } catch {
      if (current()) setNotificationStatus('通知开启未完成，站内提示仍可查看。');
    } finally {
      owner.busy = false;
      if (owner.mounted) setPermissionPending(false);
    }
  }

  function toggleEvidence(id: string) {
    const next = { ...openEvidence, [id]: !openEvidence[id] };
    setOpenEvidence(next);
    if (!openEvidence[id] && !readingIds) setReadingIds(alerts.map((alert) => alert.id));
    else if (!Object.values(next).some(Boolean) && !allRecordsOpen) setReadingIds(null);
  }

  function toggleRecords() {
    setAllRecordsOpen(!allRecordsOpen);
    if (!allRecordsOpen && !readingIds) setReadingIds(alerts.map((alert) => alert.id));
    else if (allRecordsOpen && !Object.values(openEvidence).some(Boolean)) setReadingIds(null);
  }

  return (
    <>
      <a className="public-skip" href="#public-content">
        跳转到主要内容
      </a>
      <header className="public-header">
        <div className="public-header-inner">
          <div className="public-brand">
            <TrendingUp size={26} />
            <span>
              来财<small>LAICAI MONITOR</small>
            </span>
          </div>
          <div className="opp-header-actions">
            <span className="public-readonly">
              <LockKeyhole size={13} />
              共享行情 · 公开只读
            </span>
            {!embedded && <PublicThemeToggle />}
          </div>
        </div>
      </header>
      <Content id="public-content" className="public-main">
        <div className="public-intro">
          <div>
            <h1>行情与提示，一眼看清。</h1>
            <p>
              {sample
                ? '每5分钟检查最新价格，网页只读取已保存结果。'
                : '关注行情与已配置的价格条件。'}
            </p>
          </div>
          <Button variant="outline" disabled={read.pending || !read.visible} onClick={read.refresh}>
            <RefreshCw size={15} className={read.pending ? 'public-spin' : undefined} />
            更新页面
          </Button>
        </div>
        <section className="public-status" aria-label="行情状态" data-ready={read.current}>
          <div className="public-status-summary">
            <div className="public-status-main">
              {read.current ? <Activity size={18} /> : <ShieldAlert size={18} />}
              <strong role="status">{status}</strong>
            </div>
            <span className="public-status-clock">
              {sample ? '上次采集' : '本次核对'}{' '}
              {snapshot ? stamp(sample ? sample.last_success_at : snapshot.checked_at) : '待确认'}
            </span>
            <Button
              variant="ghost"
              aria-expanded={dataDetailsOpen}
              aria-controls="public-data-details"
              onClick={() => setDataDetailsOpen(!dataDetailsOpen)}
            >
              数据详情 <ChevronDown size={15} />
            </Button>
          </div>
          {dataDetailsOpen && (
            <div id="public-data-details" className="public-data-details">
              <dl>
                <div>
                  <dt>来源</dt>
                  <dd>{snapshot ? (snapshot.source_id ?? '尚未配置') : '待确认'}</dd>
                </div>
                <div>
                  <dt>状态读取 · 上海</dt>
                  <dd data-monitor-field="checked-at">
                    {snapshot ? stamp(snapshot.checked_at) : '待确认'}
                  </dd>
                </div>
                {sample && (
                  <div>
                    <dt>上次成功采集 · 上海</dt>
                    <dd data-monitor-field="last-success">{stamp(sample.last_success_at)}</dd>
                  </div>
                )}
                {sample && (
                  <div>
                    <dt>预计下轮 · 上海</dt>
                    <dd data-monitor-field="next-check">{stamp(sample.next_expected_check_at)}</dd>
                  </div>
                )}
                <div>
                  <dt>关注标的</dt>
                  <dd>{snapshot ? instruments.length + ' 个' : '待确认'}</dd>
                </div>
                <div>
                  <dt>条件</dt>
                  <dd>
                    {snapshot
                      ? enabledRules.length + ' 条启用 / ' + rules.length + ' 条已保存'
                      : '待确认'}
                  </dd>
                </div>
              </dl>
              <p>页面每60秒读取已存状态，更新页面只重读状态，不触发采集。隐藏页面暂停读取。</p>
              <p>行情时间、采集时间与状态读取时间独立。预计下轮是计划时间，不代表采集已成功。</p>
            </div>
          )}
        </section>
        {(read.error || (snapshot && !read.current)) && (
          <p className="public-warning" role="alert">
            <ShieldAlert size={16} />
            {read.error
              ? '本次读取未完成，当前报价已撤下，条件与记录数量待确认。请稍后更新页面。'
              : '当前价格采集未就绪或已超过快照保留期限；当前候选已撤下，历史记录不代表当前机会。'}
          </p>
        )}
        {read.error && <WholePageUpdate />}
        <section className="public-quotes" aria-labelledby="public-quotes-title">
          <div className="public-section-heading">
            <h2 id="public-quotes-title">
              <Eye size={18} />
              关注行情 <span>{snapshot ? instruments.length : '待确认'}</span>
            </h2>
            <span className="public-current-summary">
              {!snapshot
                ? '当前候选待确认'
                : !read.current
                  ? '当前候选待核对'
                  : closed
                    ? '非交易时段'
                    : '当前有效 ' + activeAlerts.length + ' 条'}
            </span>
          </div>
          {!instruments.length ? (
            <div className="public-panel public-empty">
              <strong>
                {!snapshot ? (read.error ? '行情读取未完成' : '正在读取行情') : '等待分钟行情'}
              </strong>
              <p>{!snapshot ? unread : '来源未就绪时不展示示例价格。'}</p>
            </div>
          ) : (
            <ul className="public-quotes-list">
              {instruments.map((item) => {
                const ready =
                  read.current &&
                  (item.availability === 'ready' || item.availability === 'snapshot');
                const change =
                  ready && item.last_price && item.previous_close
                    ? monitorPriceChange(item.last_price, item.previous_close)
                    : null;
                const history = !ready ? monitorLastKnown(snapshot, item) : null;
                const ownRules = rules.filter((rule) => rule.instrument_id === item.instrument_id);
                const ownActive = activeAlerts.filter(
                  (alert) => alert.instrument_id === item.instrument_id,
                );
                const selectedEvidence = alertById.get(cardEvidence[item.instrument_id]);
                const cardEvidenceId = 'public-card-evidence-' + item.instrument_id;
                return (
                  <li
                    className="public-instrument-card"
                    key={item.instrument_id}
                    data-instrument-id={item.instrument_id}
                  >
                    <div className="public-card-heading">
                      <div>
                        <h3>{item.name}</h3>
                        <span className="public-instrument-id">{item.instrument_id}</span>
                      </div>
                      <span className="public-quote-label">
                        {ready
                          ? sample
                            ? '截至上次采集'
                            : '分钟行情'
                          : item.availability === 'closed'
                            ? '非交易时段'
                            : '报价未确认'}
                      </span>
                    </div>
                    <StockTags instrumentId={item.instrument_id} name={item.name} />
                    <div className="public-card-price-row">
                      <strong
                        className="public-quote-price"
                        data-price-kind={history ? 'historical' : ready ? 'current' : 'unavailable'}
                      >
                        {ready ? item.last_price : (history?.price ?? '—')}
                      </strong>
                      <span className="public-quote-change" data-direction={change?.direction}>
                        {change?.direction === 'up' ? (
                          <ArrowUpRight size={15} />
                        ) : change?.direction === 'down' ? (
                          <ArrowDownRight size={15} />
                        ) : null}
                        {history
                          ? '历史报价 · 当前未更新'
                          : (change?.percent ??
                            (item.availability === 'closed' ? '非交易时段' : '涨跌待核对'))}
                      </span>
                    </div>
                    {history && (
                      <p className="public-source-time" data-history-quote="true">
                        {monitorHistoryReason(snapshot, item)} · 历史行情 {stamp(history.quote_at)}{' '}
                        · 原采集 {stamp(history.received_at)}。不作为当前涨跌或候选依据。
                      </p>
                    )}
                    <p className="public-source-time">
                      原行情时间 · 上海 <time dateTime={item.quote_at}>{stamp(item.quote_at)}</time>
                    </p>
                    <div className="public-card-signal" data-active={ownActive.length > 0}>
                      <strong>
                        {ownActive.length
                          ? label(ownActive[0].side) +
                            ' · ' +
                            direction(ownActive[0].direction) +
                            ' ' +
                            ownActive[0].threshold
                          : !read.current
                            ? '当前候选待核对'
                            : closed
                              ? '非交易时段，历史记录可回看'
                              : !ownRules.length
                                ? '尚未设置关注条件'
                                : ownRules.every((rule) => !rule.enabled)
                                  ? '该标的条件已全部停用'
                                  : '暂无当前有效候选'}
                      </strong>
                      <p>
                        {ownActive.length
                          ? '当前有效 ' +
                            ownActive.length +
                            ' 条 · 原有效期至 ' +
                            stamp(ownActive[0].valid_until)
                          : !ownRules.length
                            ? '条件由页面维护者在本机配置后同步。'
                            : '已保存条件不等于已发生穿越，历史记录仍保留。'}
                      </p>
                    </div>
                    <div className="public-card-actions">
                      {(ownActive.length > 0 || selectedEvidence) && (
                        <Button
                          variant="outline"
                          aria-expanded={!!selectedEvidence}
                          aria-controls={cardEvidenceId}
                          onClick={() =>
                            setCardEvidence((previous) => ({
                              ...previous,
                              [item.instrument_id]: selectedEvidence ? '' : ownActive[0].id,
                            }))
                          }
                        >
                          {selectedEvidence ? '收起依据' : '查看依据'}
                        </Button>
                      )}
                      <details className="public-conditions">
                        <summary>
                          <Crosshair size={15} />
                          条件 {ownRules.length}
                          <ChevronDown size={15} />
                        </summary>
                        <div className="public-conditions-body">
                          {ownRules.length ? (
                            <Rules rules={ownRules} />
                          ) : (
                            <p>尚未配置提醒条件，由页面维护者在本机配置后同步，访客无需配置。</p>
                          )}
                          <p className="public-caption">
                            {sample
                              ? '约每5分钟检查一次价格是否越过条件；'
                              : '连续新鲜样本发生穿越才触发；'}
                            首次接入、恢复和启用只建立基线。规则仅由本机维护。
                          </p>
                        </div>
                      </details>
                    </div>
                    {selectedEvidence && (
                      <div id={cardEvidenceId}>
                        <Evidence
                          alert={selectedEvidence}
                          active={activeAlertIds.has(selectedEvidence.id)}
                        />
                      </div>
                    )}
                    {sample && (
                      <p className="public-card-footnote">{monitorSourceDelay(sample, item)}</p>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
          {otherRules.length > 0 && (
            <details className="public-other-rules public-conditions">
              <summary>
                <Crosshair size={16} />
                其他已保存条件 · {otherRules.length} 条<ChevronDown size={15} />
              </summary>
              <div className="public-conditions-body">
                <p>这些条件的标的不在当前行情列表中，保存状态不代表当前可监控。</p>
                <Rules rules={otherRules} />
              </div>
            </details>
          )}
        </section>
        <section className="public-panel public-events" aria-labelledby="public-events-title">
          <div className="public-section-heading public-event-heading">
            <div>
              <h2 id="public-events-title">
                <Bell size={18} />
                近期记录 <span>{snapshot ? alerts.length : '待确认'}</span>
              </h2>
              <p>保留原触发记录，当前有效性另行核对。最多最近50条。</p>
            </div>
            <Button
              variant="outline"
              disabled={permissionPending || armedAt !== null || !read.visible}
              onClick={() => void enableNotifications()}
            >
              {armedAt !== null ? <Check size={14} /> : <Bell size={14} />}
              {armedAt !== null ? '提醒已开启' : '开启浏览器提醒'}
            </Button>
          </div>
          {!snapshot ? (
            <p className="public-record-empty">{unread}</p>
          ) : !alerts.length ? (
            <div className="public-record-empty">
              <strong>暂未产生候选提示</strong>
              <p>{ruleNote}</p>
            </div>
          ) : (
            <>
              {newRecordCount > 0 && (
                <Button
                  variant="outline"
                  className="public-new-records"
                  onClick={() => {
                    setOpenEvidence({});
                    setReadingIds(null);
                    setAllRecordsOpen(false);
                  }}
                >
                  有 {newRecordCount} 条新记录，更新列表
                </Button>
              )}
              <ul className="public-events-list">
                {visibleAlerts.map((alert) => (
                  <li
                    key={alert.id}
                    data-side={alert.side}
                    data-alert-id={alert.id}
                    data-active={activeAlertIds.has(alert.id)}
                  >
                    <span className="public-event-icon">
                      <Bell size={17} />
                    </span>
                    <div className="public-event-content">
                      <div className="public-event-title">
                        <strong>
                          {alert.name} · {label(alert.side)}
                        </strong>
                        <span
                          className="public-event-state"
                          data-active={activeAlertIds.has(alert.id)}
                        >
                          {eventState(alert, activeAlertIds.has(alert.id))}
                        </span>
                      </div>
                      <p>
                        {sampledAlert(alert)
                          ? '本次检查发现越过 ' +
                            alert.threshold +
                            '（' +
                            direction(alert.direction) +
                            '）· 采样价 ' +
                            alert.price
                          : direction(alert.direction) +
                            ' ' +
                            alert.threshold +
                            ' · 触发价 ' +
                            alert.price}
                      </p>
                      <small>
                        发现于{' '}
                        <time dateTime={alert.triggered_at}>{stamp(alert.triggered_at)}</time> ·
                        原有效期至 {stamp(alert.valid_until)}
                      </small>
                      <Button
                        variant="ghost"
                        aria-expanded={!!openEvidence[alert.id]}
                        aria-controls={'public-event-evidence-' + alert.id}
                        onClick={() => toggleEvidence(alert.id)}
                      >
                        {openEvidence[alert.id] ? '收起依据' : '查看依据'}
                      </Button>
                      {openEvidence[alert.id] && (
                        <div id={'public-event-evidence-' + alert.id}>
                          <Evidence alert={alert} active={activeAlertIds.has(alert.id)} />
                        </div>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
              {orderedAlerts.length > 3 && (
                <Button
                  variant="outline"
                  className="public-more-records"
                  aria-expanded={allRecordsOpen}
                  onClick={toggleRecords}
                >
                  {allRecordsOpen
                    ? '收起记录'
                    : '展开其余 ' + (orderedAlerts.length - 3) + ' 条记录'}
                </Button>
              )}
            </>
          )}
          <p className="public-caption">
            {notificationStatus} 浏览器关闭或页面隐藏后无法靠本页可靠通知。
            {snapshot?.has_more_alerts ? ' 更早提示未在本页展示，本页不代表完整当日。' : ''}
          </p>
        </section>
        <footer className="public-footer">
          <LockKeyhole size={13} />
          公开页面只提供行情与候选提示，不提供账户或交易操作。更新页面不会触发采集。
        </footer>
      </Content>
    </>
  );
}
