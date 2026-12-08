import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import {
  SESSION_KEY,
  ConnectorError,
  cancelTest,
  connectorMessage,
  inspectConnector,
  disconnect,
  pairConnector,
  readStatus,
  readTest,
  testConnection,
  validSession,
  validTicket,
  ticketRuntime,
  ticketKind,
  type ConnectorProtocol,
  type RuntimeStatus,
  type Session,
  type TestResult,
  type TestTicket,
} from './client';
import {
  RUNTIMES,
  runtimeNames,
  runtimeSnapshot,
  setRuntimePreference,
  subscribeRuntimePreference,
  type RuntimeId,
} from './provider-preference';
import './ai-connection.css';

type Saved = { session: Session; ticket: TestTicket | null };
function restore(): Saved | null {
  try {
    const value = JSON.parse(localStorage.getItem(SESSION_KEY) ?? 'null');
    return value &&
      Object.keys(value).length === 2 &&
      validSession(value.session) &&
      (value.ticket === null || validTicket(value.ticket))
      ? (value as Saved)
      : null;
  } catch {
    return null;
  }
}
const stateLabel: Record<TestResult['state'], string> = {
  running: '正在测试连接…',
  completed: '测试成功：连接成功',
  failed: '测试未通过',
  cancel_requested: '已请求停止，正在核对…',
  cancelled: '本机测试任务已停止',
  unknown: '测试结果未确认',
};
const active = (result: TestResult) => ['running', 'cancel_requested'].includes(result.state);

/** Connection management only: never builds stock prompts or automatically invokes a model. */
export function AiConnectionPanel() {
  const [saved, setSaved] = useState<Saved | null>(restore);
  const preferredRuntime = useSyncExternalStore(subscribeRuntimePreference, runtimeSnapshot);
  const runtime = saved?.ticket ? ticketRuntime(saved.ticket) : preferredRuntime;
  const name = runtimeNames[runtime];
  const [protocol, setProtocol] = useState<ConnectorProtocol | null>(null);
  const [pairCode, setPairCode] = useState('');
  const [ready, setReady] = useState(false);
  const [restarted, setRestarted] = useState(false);
  const [authorizationLost, setAuthorizationLost] = useState(false);
  const [status, setStatus] = useState<RuntimeStatus | null>(null);
  const [result, setResult] = useState<TestResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const generation = useRef(0);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => {
    generation.current++;
    controller.current?.abort();
    setBusy(false);
    setStatus(null);
    setResult(null);
    setError('');
  }, [runtime]);
  useEffect(
    () => () => {
      generation.current++;
      controller.current?.abort();
    },
    [],
  );
  function remember(next: Saved | null) {
    setSaved(next);
    try {
      if (next) localStorage.setItem(SESSION_KEY, JSON.stringify(next));
      else localStorage.removeItem(SESSION_KEY);
    } catch {
      setNote('浏览器未能保存连接设置；本次仍可使用，刷新后可能需要重新配对。');
    }
  }
  async function operation(work: (signal: AbortSignal, current: () => boolean) => Promise<void>) {
    const id = ++generation.current;
    controller.current?.abort();
    const next = new AbortController();
    controller.current = next;
    const current = () => generation.current === id && !next.signal.aborted;
    setBusy(true);
    setError('');
    setNote('');
    try {
      await work(next.signal, current);
    } catch (reason) {
      if (current()) {
        setError(connectorMessage(reason));
        if (reason instanceof ConnectorError && reason.code === 'SESSION_EXPIRED') {
          setAuthorizationLost(true);
          setStatus(null);
        }
      }
    } finally {
      if (current()) setBusy(false);
    }
  }
  async function observe(
    session: Session,
    ticket: TestTicket,
    initial: TestResult,
    signal: AbortSignal,
    current: () => boolean,
  ) {
    let value = initial;
    const deadline = Date.now() + 90_000;
    while (current()) {
      setResult(value);
      if (!active(value)) {
        if (value.state !== 'unknown') remember({ session, ticket: null });
        return;
      }
      if (Date.now() >= deadline) {
        setNote('已停止等待。原测试任务仍可核对；不会自动再次调用模型。');
        return;
      }
      await new Promise<void>((resolve) => {
        const finish = () => {
          clearTimeout(timer);
          signal.removeEventListener('abort', finish);
          resolve();
        };
        const timer = setTimeout(finish, 1000);
        signal.addEventListener('abort', finish, { once: true });
      });
      if (!current()) return;
      value = await readTest(session, ticket, signal);
    }
  }
  function inspect() {
    setStatus(null);
    void operation(async (signal, current) => {
      const connector = await inspectConnector(signal);
      if (!current()) return;
      const instance = connector.instance_id;
      setProtocol(connector.protocol);
      setReady(true);
      setRestarted(!!saved && saved.session.instance_id !== instance);
      if (saved && saved.session.instance_id === instance) {
        const value = await readStatus(saved.session, signal, runtime, connector.protocol);
        if (current()) setStatus(value);
      } else {
        if (saved?.ticket) {
          setNote(
            '连接器已重启，上次测试结果仍未确认。旧任务不能在新实例中核对；不会自动重试或认定已停止。',
          );
          return;
        }
        if (saved) remember(null);
        setStatus(null);
        setResult(null);
        setNote('连接器已启动。请使用本机窗口中的配对码授权当前浏览器。');
      }
    });
  }
  function pair() {
    void operation(async (signal, current) => {
      const connector = protocol ? null : await inspectConnector(signal);
      if (!current()) return;
      const api = connector?.protocol ?? protocol!;
      if (api === 'v1' && runtime !== 'codex')
        throw new ConnectorError('CONNECTOR_UPGRADE_REQUIRED');
      const session = await pairConnector(pairCode, signal);
      if (!current()) return;
      if (connector && connector.instance_id !== session.instance_id)
        throw new ConnectorError('SESSION_EXPIRED');
      setProtocol(api);
      remember({ session, ticket: null });
      setRestarted(false);
      setAuthorizationLost(false);
      setPairCode('');
      setReady(true);
      const value = await readStatus(session, signal, runtime, api);
      if (current()) {
        setStatus(value);
        setResult(null);
      }
    });
  }
  function startTest() {
    if (
      !saved ||
      !status?.test_allowed ||
      !status.config_revision ||
      saved.ticket ||
      status.runtime !== runtime ||
      !protocol
    )
      return;
    const session = saved.session;
    const ticket: TestTicket = {
      request_id: crypto.randomUUID(),
      config_revision: status.config_revision,
      runtime,
      protocol,
      test_kind: status.test_kind ?? 'model',
    };
    remember({ session, ticket });
    setResult(null);
    void operation(async (signal, current) => {
      let value: TestResult;
      try {
        value = await testConnection(session, ticket, signal);
      } catch (reason) {
        if (
          current() &&
          reason instanceof ConnectorError &&
          ['TEST_BUSY', 'TASK_LIMIT', 'PAIRING_REQUIRED', 'RATE_LIMITED'].includes(reason.code)
        ) {
          remember({ session, ticket: null });
          setStatus(null);
          setNote('本次请求在启动测试前被拒绝，没有自动重试。请重新检测连接后再操作。');
        }
        throw reason;
      }
      await observe(session, ticket, value, signal, current);
    });
  }
  function checkTest(cancel = false) {
    if (!saved?.ticket) return;
    const { session, ticket } = saved;
    void operation(async (signal, current) => {
      const value = await (cancel ? cancelTest : readTest)(session, ticket, signal);
      await observe(session, ticket, value, signal, current);
    });
  }
  function stopWaiting() {
    generation.current++;
    controller.current?.abort();
    setBusy(false);
    setNote('已停止本页等待。原任务可能仍在运行，可核对结果或请求停止。');
  }
  function revoke() {
    if (!saved) return;
    const hadTicket = !!saved.ticket;
    void operation(async (signal, current) => {
      await disconnect(saved.session, signal);
      if (current()) {
        remember(null);
        setStatus(null);
        setResult(null);
        setReady(false);
        setNote(
          hadTicket
            ? '已撤销本机授权并请求停止原任务。远端处理结果仍可能未知，此操作不代表未计费或本机进程已经退出。'
            : '已撤销当前浏览器的本机授权。',
        );
      }
    });
  }
  function chooseRuntime(value: RuntimeId) {
    if (saved?.ticket || value === runtime) return;
    try {
      setRuntimePreference(value);
      setNote('');
    } catch {
      setError('运行时选择未能保存，当前选择保持不变。请检查浏览器存储权限。');
    }
  }
  const currentStatus = status?.runtime === runtime ? status : null;
  const currentResult = result && ticketRuntime(result) === runtime ? result : null;
  const testKind = currentStatus?.test_kind ?? (runtime === 'codex' ? 'model' : 'connection');
  return (
    <section className="ai-connection" aria-labelledby="ai-connection-title">
      <header>
        <span className="ai-connection-kicker">本机连接 · 可选</span>
        <h2 id="ai-connection-title">连接自己的 AI 工具</h2>
        <p>
          选择当前电脑上的 Codex、Antigravity 或 Qoder，复用原工具的登录与配置。这里先完成接入，具体
          AI 分析功能后续提供。
        </p>
      </header>
      <label className="ai-runtime-choice">
        本机 AI 工具
        <select
          value={runtime}
          disabled={!!saved?.ticket}
          onChange={(event) => chooseRuntime(event.target.value as RuntimeId)}
        >
          {RUNTIMES.map((id) => (
            <option key={id} value={id}>
              {runtimeNames[id]}
            </option>
          ))}
        </select>
      </label>
      {saved?.ticket && (
        <p className="ai-runtime-locked">
          上次 {name} 测试尚待核对，暂不切换工具。
          {preferredRuntime !== runtime &&
            `已保存的 ${runtimeNames[preferredRuntime]} 偏好将在本次任务处理完毕后应用。`}
        </p>
      )}
      <ol className="ai-connection-steps">
        <li>在当前电脑运行来财连接器，保留其窗口。</li>
        <li>点击检测，按浏览器提示允许本地网络访问。</li>
        <li>输入连接器显示的配对码，授权当前浏览器。</li>
      </ol>
      <p className="ai-connection-command">
        源码目录启动：<code>powershell -File scripts/start-ai-connector.ps1</code>
      </p>
      <div className="ai-connection-actions">
        <button type="button" onClick={inspect} disabled={busy}>
          {currentStatus ? '重新检测配置' : '检测本机连接器'}
        </button>
        {busy && (
          <button type="button" onClick={stopWaiting}>
            停止本页等待
          </button>
        )}
      </div>
      {!currentStatus && !saved?.ticket && (
        <form
          className="ai-connection-pair"
          onSubmit={(event) => {
            event.preventDefault();
            pair();
          }}
        >
          <label htmlFor="ai-pair-code">本机配对码</label>
          <div>
            <input
              id="ai-pair-code"
              type="password"
              autoComplete="off"
              spellCheck={false}
              maxLength={128}
              value={pairCode}
              onChange={(event) => setPairCode(event.target.value)}
              placeholder="仅填写连接器窗口中的配对码"
              disabled={busy}
            />
            <button type="submit" disabled={busy || !pairCode.trim()}>
              连接 {name}
            </button>
          </div>
          <small>这是本机授权，不是产品账号登录。配对码与模型密钥不同。</small>
        </form>
      )}
      <div className="ai-connection-state" role="status">
        {currentStatus ? (
          <>
            <strong>
              {currentStatus.detected
                ? `已连接本机 · 检测到 ${name}`
                : `已连接本机 · 未检测到 ${name}`}
            </strong>
            <dl>
              <div>
                <dt>工具版本</dt>
                <dd>{currentStatus.version ?? '未确认'}</dd>
              </div>
              <div>
                <dt>配置供应商</dt>
                <dd>{currentStatus.provider ?? `由 ${name} 当前配置决定`}</dd>
              </div>
              <div>
                <dt>配置模型</dt>
                <dd>{currentStatus.model ?? `由 ${name} 当前配置决定`}</dd>
              </div>
            </dl>
            {!currentStatus.test_allowed && (
              <p>
                {connectorMessage(
                  new ConnectorError(currentStatus.reason_code ?? 'TEST_UNAVAILABLE'),
                )}
              </p>
            )}
            <p>
              {runtime === 'codex'
                ? '可沿用 cc-switch 已为 Codex 生效的配置。'
                : '先在原工具完成安装与登录。'}
              配置变化后请重新检测，配置名称不代表已确认上游实际处理请求的模型。
            </p>
          </>
        ) : (
          <strong>
            {ready && saved
              ? '已保存本机授权 · 请检测所选工具'
              : ready
                ? '已找到连接器 · 等待本机配对'
                : saved
                  ? '已保存本机授权 · 点击检测后恢复连接'
                  : '尚未连接本机'}
          </strong>
        )}
      </div>
      {saved && (
        <div className="ai-connection-test">
          <h3>测试调用</h3>
          <p>
            {testKind === 'connection'
              ? `${name} 验证原生运行时握手与已登录会话，不发送模型提示。通过后仍不代表模型响应已验证。`
              : '仅发送“只回复连接成功”的测试消息，不发送股票、收藏或个人文件。主动测试可能消耗当前模型账户额度。'}
          </p>
          <div className="ai-connection-actions">
            <button
              className="ai-connection-primary"
              type="button"
              onClick={startTest}
              disabled={busy || !currentStatus?.test_allowed || !!saved.ticket}
            >
              {testKind === 'connection' ? '验证连接' : '发送测试消息'}
            </button>
            {saved.ticket && (
              <>
                <button
                  type="button"
                  disabled={busy || restarted || authorizationLost}
                  onClick={() => checkTest()}
                >
                  核对上次测试
                </button>
                <button
                  type="button"
                  disabled={busy || restarted || authorizationLost}
                  onClick={() => checkTest(true)}
                >
                  请求停止测试
                </button>
              </>
            )}
            <button type="button" disabled={busy} onClick={revoke}>
              {saved.ticket ? '撤销授权并请求停止' : '断开并撤销授权'}
            </button>
          </div>
          {currentResult && (
            <p role="status" className="ai-test-result">
              {currentResult.state === 'completed' && ticketKind(currentResult) === 'connection'
                ? '本机运行时连接已验证，尚未验证模型响应'
                : stateLabel[currentResult.state]}
            </p>
          )}
          {saved.ticket && (
            <p>
              保留原测试任务用于核对，刷新页面不会自动重新调用。停止本页等待不等于远端停止计费。
              撤销授权会请求停止原任务，远端处理结果仍可能未知。
            </p>
          )}
          {(restarted || authorizationLost || currentResult?.state === 'unknown') &&
            saved.ticket && (
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  remember(null);
                  setResult(null);
                  setStatus(null);
                  setError('');
                  setRestarted(false);
                  setAuthorizationLost(false);
                  setNote(
                    '已清除本页旧授权，可以重新配对。上次测试结果仍未确认，此操作不会取消远端调用。',
                  );
                }}
              >
                清除旧授权并重新配对
              </button>
            )}
        </div>
      )}
      {error && (
        <p role="alert" className="ai-connection-error">
          {error}
        </p>
      )}
      {note && <p role="status">{note}</p>}
      <footer>
        连接器运行在打开网页的这台电脑上。手机的“本机”指手机自身；连接设置只保存在当前浏览器，模型密钥不会保存到网页。
      </footer>
    </section>
  );
}
