import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import {
  Activity,
  ArrowDownRight,
  ArrowUpRight,
  Bell,
  BellRing,
  CircleHelp,
  Crosshair,
  Eye,
  ListFilter,
  Plus,
  Radio,
  RefreshCw,
  ShieldAlert,
} from 'lucide-react';
import { Button } from '../components/ui/button';
import {
  validMonitorPrice,
  type MonitorDirection,
  type MonitorMode,
  type MonitorRule,
  type MonitorSide,
  type NewMonitorRule,
} from './monitor-api';
import { monitorCommands } from './monitor-command';
import { MonitorNotificationCursor } from './monitor-notifications';
import { monitorPriceChange } from './monitor-format';
import type { MonitorDraftOwner, MonitorDrafts } from './monitor-drafts';
import {
  sampledMonitor,
  sampledAlert,
  monitorSampleState,
  monitorSourceDelay,
  monitorLastKnown,
  monitorHistoryReason,
  monitorSourceFailureMessage,
} from './monitor-reading';
import { useMonitor } from './use-monitor';
import './monitor.css';

function time(value: string | null | undefined, date = true) {
  if (!value) return '尚无数据';
  return new Date(value).toLocaleString('zh-CN', {
    timeZone: 'Asia/Shanghai',
    ...(date ? { month: '2-digit', day: '2-digit' } : {}),
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  });
}
const candidate = (side: MonitorSide) => (side === 'buy' ? '买入候选' : '卖出候选');
const crossing = (direction: MonitorDirection) => (direction === 'cross_above' ? '上穿' : '下穿');
const availability = {
  ready: '数据新鲜',
  snapshot: '截至上次采集',
  stale: '报价过期',
  closed: '非交易时段',
  unavailable: '报价不可用',
};
function Empty({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="monitor-empty">
      <Eye size={25} strokeWidth={1.4} />
      <strong>{title}</strong>
      <p>{children}</p>
    </div>
  );
}

export function MonitorWorkspace({
  mode,
  onBrowseMarket,
  draftOwner,
}: {
  mode: MonitorMode;
  onBrowseMarket: () => void;
  draftOwner?: MonitorDraftOwner;
}) {
  const monitor = useMonitor(mode);
  const snapshot = monitor.response;
  const sample = sampledMonitor(snapshot) ? snapshot : undefined;
  const command = useSyncExternalStore(monitorCommands.subscribe, monitorCommands.getSnapshot);
  const [instrumentId, setInstrumentId] = useState('');
  const [localDrafts, setLocalDrafts] = useState<MonitorDrafts>({});
  const drafts = draftOwner?.drafts ?? localDrafts;
  const setDrafts = draftOwner?.setDrafts ?? setLocalDrafts;
  const [editorOpen, setEditorOpen] = useState(false);
  const [recordsExpanded, setRecordsExpanded] = useState(false);
  const [readingIds, setReadingIds] = useState<string[] | null>(null);
  const [openEvidence, setOpenEvidence] = useState<string[]>([]);
  const [formError, setFormError] = useState('');
  const [demoRules, setDemoRules] = useState<MonitorRule[]>([]);
  const [demoDisabled, setDemoDisabled] = useState<Set<string>>(() => new Set());
  const [notificationStatus, setNotificationStatus] = useState('浏览器提醒未开启');
  const [armedAt, setArmedAt] = useState<number | null>(null);
  const [permissionPending, setPermissionPending] = useState(false);
  const permissionAttempt = useRef(0);
  const permissionInFlight = useRef(false);
  const mounted = useRef(true);
  const cursor = useRef(new MonitorNotificationCursor());
  const demo = mode === 'demo';
  const current =
    snapshot?.quote_status === 'ready' &&
    !monitor.expired &&
    (!sample || sample.availability === 'scheduled');
  const closed =
    current &&
    !!snapshot?.instruments.length &&
    snapshot.instruments.every((row) => row.availability === 'closed');
  const instruments = snapshot?.instruments ?? [];
  const effectiveId = instrumentId || instruments[0]?.instrument_id || '';
  const selected = instruments.find((row) => row.instrument_id === effectiveId);
  const draftKey = `${mode}:${effectiveId}`;
  const { side, direction, threshold } = drafts[draftKey] ?? {
    side: 'buy',
    direction: 'cross_above',
    threshold: '',
  };
  function updateDraft(update: Partial<Omit<NewMonitorRule, 'instrument_id'>>) {
    setDrafts((previous) => ({
      ...previous,
      [draftKey]: {
        side,
        direction,
        threshold,
        ...update,
      },
    }));
  }
  const rules = demo
    ? [...(snapshot?.rules ?? []), ...demoRules].map((rule) => ({
        ...rule,
        enabled: demoDisabled.has(rule.id) ? false : rule.enabled,
      }))
    : (snapshot?.rules ?? []);
  const alerts = snapshot?.alerts ?? [];
  const displayedAlerts =
    readingIds === null
      ? alerts
      : readingIds.flatMap((id) => {
          const alert = alerts.find((row) => row.id === id);
          return alert ? [alert] : [];
        });
  const visibleAlerts = recordsExpanded ? displayedAlerts : displayedAlerts.slice(0, 3);
  const otherRules = rules.filter(
    (rule) => !instruments.some((row) => row.instrument_id === rule.instrument_id),
  );
  const activeCount = current && !monitor.pending ? monitor.activeAlertIds.size : undefined;
  const newRecords = readingIds !== null && alerts.some((alert) => !readingIds.includes(alert.id));
  const readingWithdrawn =
    readingIds !== null && readingIds.some((id) => !alerts.some((alert) => alert.id === id));
  const sourceFailureMessage = monitorSourceFailureMessage(snapshot?.last_error_code);
  const busy = !demo && (command.busy || command.command !== null);
  const latestQuote = instruments
    .map((row) => row.quote_at)
    .sort()
    .at(-1);
  const status = !monitor.visible
    ? '页面已暂停读取'
    : monitor.error
      ? '监控读取未完成'
      : !snapshot
        ? '正在连接监控'
        : sample
          ? monitorSampleState(sample, monitor.expired)
          : snapshot.quote_status === 'unconfigured'
            ? '分钟行情尚未配置'
            : current
              ? demo
                ? '演示监控'
                : closed
                  ? '当前为非交易时段'
                  : '分钟行情已核对'
              : snapshot.quote_status === 'unavailable'
                ? '分钟行情暂不可用'
                : '行情需要更新';

  useEffect(() => {
    mounted.current = true;
    const attemptOwner = permissionAttempt;
    const cancelHiddenPermission = () => {
      if (document.visibilityState === 'hidden') permissionAttempt.current++;
    };
    document.addEventListener('visibilitychange', cancelHiddenPermission);
    return () => {
      mounted.current = false;
      attemptOwner.current++;
      document.removeEventListener('visibilitychange', cancelHiddenPermission);
    };
  }, [mode]);

  useEffect(() => {
    if (!snapshot) return;
    const fresh = cursor.current.consume(snapshot.alerts, Date.now(), armedAt);
    if (demo || !current || !monitor.visible || armedAt === null || !('Notification' in window))
      return;
    for (const alert of fresh) {
      if (Notification.permission !== 'granted') continue;
      try {
        new Notification(`${candidate(alert.side)} · ${alert.name}`, {
          body: sampledAlert(alert)
            ? `本次检查发现越过 ${alert.threshold}（${crossing(alert.direction)}），采样价 ${alert.price}。采样间的实际突破时间未知。`
            : `${crossing(alert.direction)} ${alert.threshold}，触发价 ${alert.price}。请结合当前行情判断。`,
          tag: `laicai-monitor-${alert.id}`,
        });
      } catch {
        // The in-page event remains readable if this browser cannot display notifications.
      }
    }
  }, [snapshot, armedAt, demo, current, monitor.visible]);

  async function enableNotifications() {
    if (demo || permissionInFlight.current) return;
    if (!('Notification' in window)) {
      setNotificationStatus('当前浏览器不支持通知，请查看站内提醒');
      return;
    }
    const attempt = ++permissionAttempt.current;
    permissionInFlight.current = true;
    setPermissionPending(true);
    const stillOwned = () =>
      mounted.current &&
      attempt === permissionAttempt.current &&
      document.visibilityState !== 'hidden';
    try {
      const permission = await Notification.requestPermission();
      if (!stillOwned()) return;
      if (permission === 'granted') {
        setArmedAt(Date.now());
        setNotificationStatus('浏览器提醒已开启，仅提示此后新鲜事件');
      } else setNotificationStatus('浏览器通知未获允许，站内提醒仍可查看');
    } catch {
      if (stillOwned()) setNotificationStatus('浏览器提醒开启失败，站内提醒仍可查看');
    } finally {
      permissionInFlight.current = false;
      if (mounted.current) setPermissionPending(false);
    }
  }
  async function createRule(event: React.SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !snapshot || !selected) return;
    if (!validMonitorPrice(threshold)) {
      setFormError('请输入大于 0 的价格，最多 8 位小数；不使用指数或千分位。');
      return;
    }
    setFormError('');
    const body: NewMonitorRule = {
      instrument_id: selected.instrument_id,
      side,
      direction,
      threshold,
    };
    if (demo) {
      const now = new Date().toISOString();
      setDemoRules((previous) => [
        ...previous,
        {
          ...body,
          id: crypto.randomUUID(),
          version: 1,
          enabled: true,
          created_at: now,
          updated_at: now,
        },
      ]);
      updateDraft({ threshold: '' });
    } else if (
      await monitorCommands.submit({ kind: 'create', request_id: crypto.randomUUID(), body })
    ) {
      setDrafts((previous) =>
        previous[draftKey]?.threshold === body.threshold
          ? { ...previous, [draftKey]: { ...previous[draftKey], threshold: '' } }
          : previous,
      );
    }
  }
  async function toggleRule(rule: MonitorRule) {
    if (busy) return;
    if (demo) {
      setDemoDisabled((previous) => {
        const next = new Set(previous);
        if (next.has(rule.id)) next.delete(rule.id);
        else next.add(rule.id);
        return next;
      });
      return;
    }
    await monitorCommands.submit({
      kind: 'enabled',
      request_id: crypto.randomUUID(),
      rule_id: rule.id,
      expected_version: rule.version,
      enabled: !rule.enabled,
    });
  }
  async function resolveCommand(retry = false) {
    const original = command.command;
    const confirmed = retry ? await monitorCommands.retryOriginal() : await monitorCommands.check();
    if (confirmed && original?.kind === 'create') {
      const key = `real:${original.body.instrument_id}`;
      setDrafts((previous) => {
        const draft = previous[key];
        return draft &&
          draft.threshold === original.body.threshold &&
          draft.side === original.body.side &&
          draft.direction === original.body.direction
          ? { ...previous, [key]: { ...draft, threshold: '' } }
          : previous;
      });
    }
  }

  function savedRule(rule: MonitorRule) {
    return (
      <li className="monitor-rule" key={rule.id} data-rule-id={rule.id}>
        <div>
          <strong>
            {candidate(rule.side)} · {crossing(rule.direction)} {rule.threshold}
          </strong>
          <p>
            {rule.instrument_id} · {rule.enabled ? '已启用，按后续样本核对' : '已停用'} · 版本{' '}
            {rule.version}
          </p>
        </div>
        <Button
          variant="ghost"
          disabled={busy || monitor.pending}
          onClick={() => void toggleRule(rule)}
          aria-label={`${rule.enabled ? '停用' : '启用'}${rule.instrument_id}${crossing(rule.direction)}${rule.threshold}`}
        >
          {rule.enabled ? '停用' : '启用'}
        </Button>
      </li>
    );
  }
  function showEditor(id?: string) {
    if (busy) return;
    const target = id ?? effectiveId;
    if (target) setInstrumentId(target);
    setFormError('');
    setEditorOpen(true);
  }
  const distance =
    selected?.last_price && current && validMonitorPrice(threshold)
      ? monitorPriceChange(threshold, selected.last_price)
      : null;
  const editor = (
    <section className="monitor-editor" aria-label="价格条件设置">
      <div className="monitor-panel-heading">
        <h3>
          <Crosshair size={16} /> 设置价格条件
        </h3>
        <Button variant="ghost" onClick={() => setEditorOpen(false)} disabled={!instruments.length}>
          收起设置
        </Button>
      </div>
      <p className="monitor-form-note">
        条件由你设置；关注方向与上穿／下穿独立。更换阈值请新建条件，原记录保持。
      </p>
      <form className="monitor-form" onSubmit={(event) => void createRule(event)}>
        <label>
          监控标的
          <select
            aria-label="监控标的"
            value={effectiveId}
            disabled={busy || !instruments.length}
            onChange={(event) => setInstrumentId(event.target.value)}
          >
            {!instruments.length && <option value="">等待来源返回标的</option>}
            {instrumentId && !selected && (
              <option value={instrumentId}>原标的已不在当前来源中</option>
            )}
            {instruments.map((instrument) => (
              <option key={instrument.instrument_id} value={instrument.instrument_id}>
                {instrument.name} · {instrument.instrument_id}
              </option>
            ))}
          </select>
        </label>
        <div className="monitor-form-row">
          <label>
            候选类型
            <select
              aria-label="候选类型"
              value={side}
              disabled={busy}
              onChange={(event) => updateDraft({ side: event.target.value as MonitorSide })}
            >
              <option value="buy">买入候选</option>
              <option value="sell">卖出候选</option>
            </select>
          </label>
          <label>
            触发方式
            <select
              aria-label="触发方式"
              value={direction}
              disabled={busy}
              onChange={(event) =>
                updateDraft({ direction: event.target.value as MonitorDirection })
              }
            >
              <option value="cross_above">价格上穿</option>
              <option value="cross_below">价格下穿</option>
            </select>
          </label>
        </div>
        <label>
          目标价格
          <input
            aria-label="目标价格"
            inputMode="decimal"
            autoComplete="off"
            maxLength={30}
            placeholder="输入你关注的价格"
            value={threshold}
            disabled={busy}
            onChange={(event) => {
              updateDraft({ threshold: event.target.value });
              setFormError('');
            }}
          />
        </label>
        <p className="monitor-form-note">
          {sample
            ? '按约5分钟采样检查价格是否越过目标；首次接入、恢复或启用只建立基线。采样间的实际突破时间未知，提示不自动下单。'
            : '需连续新鲜样本发生穿越才触发；首次接入、恢复或启用只建立基线。提示不自动下单。'}
        </p>
        {formError && (
          <p className="monitor-form-error" role="alert">
            {formError}
          </p>
        )}
        <div className="monitor-preview" aria-label="条件预览">
          <strong>条件预览</strong>
          <p>
            {selected && validMonitorPrice(threshold)
              ? `当${selected.name}的后续连续有效样本出现价格${crossing(direction)} ${threshold} 时，记录${candidate(side)}。`
              : '选择标的、关注方向和穿越方式，填写价格后预览。'}
          </p>
          {distance && (
            <p>
              目标价相对上次采样价：{distance.delta}（{distance.percent}），仅说明距离。
            </p>
          )}
          <p>首次接入、恢复或启用只建立基线；价格已在阈值一侧也不补发提示。</p>
        </div>
        <Button
          type="submit"
          disabled={busy || !selected || !threshold || !current || monitor.pending}
        >
          <Plus size={15} />
          {demo ? '添加演示条件' : command.busy ? '等待确认' : '添加价格条件'}
        </Button>
      </form>
    </section>
  );

  return (
    <div className="monitor-workspace" data-monitor-mode={mode}>
      <div className="monitor-heading">
        <div>
          <div className="monitor-kicker">
            <Radio size={15} /> LAICAI / 本机
          </div>
          <h1>盯盘</h1>
          <p>关注价格变化，按自己的条件核对。</p>
        </div>
        <div className="monitor-actions">
          <Button variant="outline" onClick={onBrowseMarket}>
            <ListFilter size={15} />
            查看行情资料
          </Button>
          <Button
            variant="outline"
            onClick={monitor.refresh}
            aria-label="刷新监控"
            disabled={monitor.pending || !monitor.visible}
            title={demo ? undefined : '仅重新读取已保存状态，不触发价格采集'}
            aria-describedby={sample ? 'monitor-refresh-hint' : undefined}
          >
            <RefreshCw size={15} className={monitor.pending ? 'spin' : undefined} />
            更新页面
          </Button>
        </div>
      </div>
      {demo && (
        <div className="monitor-notice" role="note">
          <CircleHelp size={17} />
          <p>
            当前为演示：报价、标的与提醒均为合成数据。规则只在本次页面中演示，不写入真实服务，也不发送浏览器通知。
          </p>
        </div>
      )}
      <section
        className="monitor-status"
        data-state={current ? 'ready' : 'warning'}
        aria-label="监控状态"
      >
        <div className="monitor-status-main">
          {current ? <Activity size={19} /> : <ShieldAlert size={19} />}
          <strong role="status">{status}</strong>
          <span>
            {sample ? '每5分钟检查最新价格' : demo ? '合成数据预览' : '每60秒读取已存状态'}
          </span>
        </div>
        <span className="monitor-coverage">
          {snapshot
            ? `${instruments.filter((row) => current && (row.availability === 'ready' || row.availability === 'snapshot')).length}/${instruments.length} 项快照可读`
            : '标的与条件待核对'}
        </span>
        <details className="monitor-data-details">
          <summary>数据详情</summary>
          <div className="monitor-data-grid">
            {sample && (
              <dl>
                <dt>上次采集 · 上海</dt>
                <dd>{time(sample.last_success_at)}</dd>
              </dl>
            )}
            <dl>
              <dt>行情时间 · 上海</dt>
              <dd>
                {time(latestQuote)} <small>最近一项，不代表全部标的</small>
              </dd>
            </dl>
            {sample && (
              <dl>
                <dt>预计下轮 · 上海</dt>
                <dd>{time(sample.next_expected_check_at)}</dd>
              </dl>
            )}
            <dl>
              <dt>本次核对 · 上海</dt>
              <dd>{time(snapshot?.checked_at)}</dd>
            </dl>
            <dl>
              <dt>来源</dt>
              <dd>{snapshot?.source_id ?? '尚未确认'}</dd>
            </dl>
            <dl>
              <dt>已保存条件</dt>
              <dd>
                {snapshot
                  ? `${rules.length} 条 · ${rules.filter((rule) => rule.enabled).length} 条已启用`
                  : '等待服务确认，不作为零条'}
              </dd>
            </dl>
          </div>
          <p id="monitor-refresh-hint" className="monitor-footnote">
            页面每60秒读取已存状态，刷新监控不会触发价格采集。状态读取 {time(snapshot?.checked_at)}
            ；预计下轮不代表采集已成功。
          </p>
        </details>
      </section>
      {!demo &&
        (monitor.error ||
          snapshot?.quote_status === 'unconfigured' ||
          (!current && !!snapshot)) && (
          <div className="monitor-notice" role="alert">
            <ShieldAlert size={17} />
            <div>
              <p>
                {monitor.error
                  ? '本次监控读取失败，当前报价已撤下。请刷新核对；不会以演示行情代替。'
                  : (sourceFailureMessage ??
                    (sample
                      ? '当前价格采集未就绪或已超过快照保留期限。旧提醒仅供复查，不代表当前机会。'
                      : snapshot?.quote_status === 'unconfigured'
                        ? '请先在本机配置分钟行情来源。当前没有可核对的盘中价格，已有盘后行情仍可在行情资料中查看。'
                        : '当前没有通过新鲜度核对的分钟行情。报价已撤下，历史提醒仅供复查。'))}
              </p>
              <p>分钟监控独立于已有盘后研究数据；来源未就绪时，不产生新的有效买卖候选。</p>
            </div>
          </div>
        )}

      {!demo && command.command && (
        <div className="monitor-command" role="status">
          <p>{command.message}</p>
          <code>原请求：{command.command.request_id}</code>
          <p>
            {command.command.kind === 'create'
              ? `${command.command.body.instrument_id} · ${candidate(command.command.body.side)} · ${crossing(command.command.body.direction)} ${command.command.body.threshold}`
              : `规则${command.command.enabled ? '启用' : '停用'} · 原版本 ${command.command.expected_version}`}
          </p>
          <Button variant="outline" disabled={command.busy} onClick={() => void resolveCommand()}>
            核对原请求
          </Button>
          {command.notFound && (
            <Button
              variant="outline"
              disabled={command.busy}
              onClick={() => void resolveCommand(true)}
            >
              用原请求重试
            </Button>
          )}
        </div>
      )}
      {!demo && !command.command && command.message && (
        <p className="monitor-form-note" role="status">
          {command.message}
        </p>
      )}

      <div className="monitor-grid">
        <section
          className="monitor-panel monitor-quotes-panel"
          aria-labelledby="monitor-quotes-heading"
        >
          <div className="monitor-panel-heading">
            <div>
              <h2 id="monitor-quotes-heading">
                <Eye size={18} />
                关注行情
                {snapshot && <span className="monitor-count">{instruments.length}</span>}
              </h2>
            </div>
            <Button variant="outline" disabled={busy} onClick={() => showEditor()}>
              设置价格条件
            </Button>
          </div>
          {!instruments.length ? (
            <Empty
              title={
                monitor.pending
                  ? '正在核对监控标的'
                  : monitor.error
                    ? '监控标的待核对'
                    : '等待分钟行情来源'
              }
            >
              {snapshot
                ? '当前尚无可读取的来源标的；已有保存条件在下方保留。'
                : '本次未确认标的和条件数量，不作为零条记录。'}
            </Empty>
          ) : (
            <ul className="monitor-instruments">
              {instruments.map((instrument) => {
                const ready =
                  current &&
                  (instrument.availability === 'ready' || instrument.availability === 'snapshot');
                const change =
                  ready && instrument.last_price && instrument.previous_close
                    ? monitorPriceChange(instrument.last_price, instrument.previous_close)
                    : null;
                const trend = change?.direction ?? 'flat';
                const history = !ready ? monitorLastKnown(snapshot, instrument) : null;
                const ownRules = rules.filter(
                  (rule) => rule.instrument_id === instrument.instrument_id,
                );
                const enabled = ownRules.filter((rule) => rule.enabled).length;
                return (
                  <li
                    className="monitor-instrument"
                    key={instrument.instrument_id}
                    data-instrument-id={instrument.instrument_id}
                  >
                    <div className="monitor-instrument-top">
                      <div className="monitor-instrument-name">
                        <strong>{instrument.name}</strong>
                        <span>{instrument.instrument_id}</span>
                      </div>
                      <div
                        className="monitor-price"
                        data-direction={trend}
                        aria-label={`${instrument.name}价格`}
                      >
                        {ready ? instrument.last_price : (history?.price ?? '—')}
                        <small>
                          {demo
                            ? '合成价格'
                            : ready
                              ? sample
                                ? '截至上次采集'
                                : '分钟行情'
                              : availability[
                                  instrument.availability === 'ready'
                                    ? 'stale'
                                    : instrument.availability
                                ]}
                        </small>
                      </div>
                    </div>
                    <div className="monitor-instrument-time">
                      <span
                        className="monitor-change"
                        data-direction={trend}
                        title={change ? `较来源昨收变化 ${change.delta}` : undefined}
                      >
                        {change !== null &&
                          (trend === 'up' ? (
                            <ArrowUpRight size={14} />
                          ) : trend === 'down' ? (
                            <ArrowDownRight size={14} />
                          ) : null)}
                        {history
                          ? '历史报价 · 当前未更新'
                          : change === null
                            ? '涨跌幅待核对'
                            : change.percent}
                      </span>
                      <small>行情时间 · 上海 {time(instrument.quote_at)}</small>
                      {history && (
                        <small data-history-quote="true">
                          {monitorHistoryReason(snapshot, instrument)} · 历史行情{' '}
                          {time(history.quote_at)} · 原采集 {time(history.received_at)}
                          。不作为当前涨跌或候选依据。
                        </small>
                      )}
                    </div>
                    <div className="monitor-condition-summary">
                      <p>
                        {!ownRules.length
                          ? '尚未设置关注条件'
                          : !enabled
                            ? '已保存条件均已停用'
                            : `${enabled} 条条件已启用${closed ? ' · 非交易时段' : !current ? ' · 行情待核对' : ' · 等待后续样本核对'}`}
                      </p>
                      <Button
                        variant="ghost"
                        disabled={busy}
                        aria-label={`设置${instrument.name}条件`}
                        onClick={() => showEditor(instrument.instrument_id)}
                      >
                        设置条件
                      </Button>
                    </div>
                    {ownRules.length > 0 && (
                      <details className="monitor-own-rules">
                        <summary>已保存条件 · {ownRules.length} 条</summary>
                        <ul className="monitor-rules">{ownRules.map(savedRule)}</ul>
                      </details>
                    )}
                    <details className="monitor-quote-details">
                      <summary>报价时间与说明</summary>
                      <p>采集时间 · 上海 {time(instrument.received_at)}</p>
                      {sample && <p>{monitorSourceDelay(sample, instrument)}</p>}
                      <p>行情时间与页面读取时间独立；报价为采样结果，候选按原行情时间另行过期。</p>
                    </details>
                    {editorOpen && effectiveId === instrument.instrument_id && editor}
                  </li>
                );
              })}
            </ul>
          )}
          {((editorOpen && !selected) || !instruments.length) && editor}
          {otherRules.length > 0 && (
            <section className="monitor-other-rules" aria-label="其他已保存条件">
              <h3>其他已保存条件 · {otherRules.length} 条</h3>
              <p className="monitor-form-note">
                这些条件的标的未列在当前行情中；保存记录仍保留，不代表行情就绪。
              </p>
              <ul className="monitor-rules">{otherRules.map(savedRule)}</ul>
            </section>
          )}
          {!snapshot && (
            <p className="monitor-form-note">已保存条件读取待核对；当前无法确认数量。</p>
          )}
        </section>

        <section
          className="monitor-panel monitor-events-panel"
          aria-labelledby="monitor-events-heading"
        >
          <div className="monitor-panel-heading">
            <div>
              <h2 id="monitor-events-heading">
                <BellRing size={18} />
                近期记录
                {snapshot && <span className="monitor-count">{alerts.length}</span>}
              </h2>
              <p>
                {activeCount === undefined ? '当前候选待核对' : `当前有效 ${activeCount} 条`} ·
                历史触发不会因过期消失。
              </p>
            </div>
            <Button
              variant="outline"
              onClick={() => void enableNotifications()}
              disabled={demo || armedAt !== null || permissionPending}
            >
              <Bell size={15} />
              {armedAt !== null ? '浏览器提醒已开启' : '开启浏览器提醒'}
            </Button>
          </div>
          {(newRecords || readingWithdrawn) && (
            <div className="monitor-new-records" role="status">
              <p>
                {newRecords
                  ? '已有新记录，关闭已展开的依据后更新列表。'
                  : '所读记录未在本次结果中确认，原正文已撤下。'}
              </p>
              <Button
                variant="ghost"
                onClick={() => {
                  setReadingIds(null);
                  setOpenEvidence([]);
                }}
              >
                更新记录列表
              </Button>
            </div>
          )}
          {!displayedAlerts.length ? (
            <Empty title={!snapshot || readingWithdrawn ? '记录读取待核对' : '暂未读取到触发记录'}>
              {!snapshot
                ? '读取尚未确认，不把未知结果显示成零条。'
                : readingWithdrawn
                  ? '请更新记录列表，查看本次已核对的结果。'
                  : !rules.length
                    ? '尚未设置关注条件。行情与规则分别核对；请在本机设置自己的价格条件。'
                    : !rules.some((rule) => rule.enabled)
                      ? '当前保存条件均已停用。历史记录仍可回看。'
                      : '条件已保存，等待后续合格样本核对；未触发不代表采集一直正常。'}
            </Empty>
          ) : (
            <>
              <ul className="monitor-events">
                {visibleAlerts.map((alert) => {
                  const expired = monitor.expiredAlertIds.has(alert.id);
                  const active =
                    current && !monitor.pending && monitor.activeAlertIds.has(alert.id);
                  const state = expired
                    ? '已过期'
                    : active
                      ? '当前有效'
                      : !current || monitor.pending
                        ? '待核对'
                        : '历史记录';
                  return (
                    <li
                      className="monitor-event"
                      key={alert.id}
                      data-alert-id={alert.id}
                      data-active={active}
                    >
                      <span className="monitor-event-icon">
                        {alert.side === 'buy' ? (
                          <ArrowUpRight size={17} />
                        ) : (
                          <ArrowDownRight size={17} />
                        )}
                      </span>
                      <div className="monitor-event-body">
                        <strong>
                          {alert.name} · {candidate(alert.side)}
                        </strong>
                        <span className="monitor-event-state" data-active={active}>
                          {state}
                        </span>
                        <p>
                          {sampledAlert(alert)
                            ? `本次检查发现越过 ${alert.threshold}（${crossing(alert.direction)}）· 采样价 ${alert.price}`
                            : `${crossing(alert.direction)} ${alert.threshold} · 触发价 ${alert.price}`}
                        </p>
                        <p>
                          发现于{' '}
                          <time dateTime={alert.triggered_at}>{time(alert.triggered_at)}</time> ·
                          原有效期至 {time(alert.valid_until)}
                        </p>
                        <div className="monitor-evidence">
                          <Button
                            variant="ghost"
                            aria-expanded={openEvidence.includes(alert.id)}
                            aria-controls={`monitor-evidence-${alert.id}`}
                            onClick={() => {
                              const opened = !openEvidence.includes(alert.id);
                              setOpenEvidence((previous) =>
                                opened
                                  ? [...previous, alert.id]
                                  : previous.filter((id) => id !== alert.id),
                              );
                              if (opened && readingIds === null)
                                setReadingIds(alerts.map((row) => row.id));
                              if (!opened && openEvidence.length === 1) setReadingIds(null);
                            }}
                          >
                            查看依据
                          </Button>
                          {openEvidence.includes(alert.id) && (
                            <div id={`monitor-evidence-${alert.id}`}>
                              <dl>
                                <dt>原条件</dt>
                                <dd>
                                  {candidate(alert.side)} · 价格{crossing(alert.direction)}{' '}
                                  {alert.threshold} · 版本 {alert.rule_version}
                                </dd>
                                <dt>当次采样价</dt>
                                <dd>{alert.price}</dd>
                                <dt>样本时间 · 上海</dt>
                                <dd>{time(alert.quote_at)}</dd>
                                <dt>来源</dt>
                                <dd>{alert.source_id}</dd>
                                <dt>原有效期 · 上海</dt>
                                <dd>{time(alert.valid_until)}</dd>
                              </dl>
                              <p>
                                {sampledAlert(alert)
                                  ? '采样间实际突破时间未知，请核对当前行情。'
                                  : '历史触发记录，请核对当前行情。'}
                                当前状态为{state}
                                ；历史不等于当前机会。上一样本价格尚未提供，不使用昨收代替。
                              </p>
                            </div>
                          )}
                        </div>
                      </div>
                    </li>
                  );
                })}
              </ul>
              {displayedAlerts.length > 3 && (
                <Button variant="outline" onClick={() => setRecordsExpanded((value) => !value)}>
                  {recordsExpanded
                    ? '收起较早记录'
                    : `显示更多记录（${displayedAlerts.length - 3}）`}
                </Button>
              )}
            </>
          )}
          <p className="monitor-table-caption">
            最多读取最近50条，不代表全日完整记录。
            {snapshot?.has_more_alerts && ' 更早的提示未在本页展示。'}{' '}
            {demo ? '演示不发送系统通知。' : notificationStatus}{' '}
            浏览器关闭后无法靠本页面通知；后台条件检查与通知显示分别核对。
          </p>
        </section>
      </div>
      <p className="monitor-footnote">
        价格条件由你设置，候选是已发生条件的记录，不包含收益承诺。研究、回测与模拟保留在高级入口。
      </p>
    </div>
  );
}
