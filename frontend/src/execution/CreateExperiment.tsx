import { useEffect, useRef, useState } from 'react';
import { Plus, RefreshCw, ShieldCheck } from 'lucide-react';
import { Button } from '../components/ui/button';
import { getDrafts, getReleases, strategyError, type Draft, type Release } from '../strategies/api';
import type { RegisterDraftLeaveGuard } from '../strategies/draft-leave-guard';
import { accountTargetUrl } from './account-links';
import { money, stamp } from './account-format';
import type { AccountScope } from './accounts-api';
import {
  EXECUTION_PROFILE,
  checkCreation,
  createExperiment,
  getCreationCommand,
  creationError,
  creationMicros,
  validCreationRequest,
  CreationApiError,
  type CreationRequest,
  type CreationCheck,
  type CreationCommand,
  type CreatedExperiment,
} from './creation-api';
import './creation.css';

const ruleLabels: Record<string, string> = {
  currency: '币种',
  lot_size: '最小交易单位',
  tick_size: '价格刻度',
  max_order_quantity: '单笔申报上限',
  buy_fee_rate: '买入费率',
  sell_fee_rate: '卖出费率',
  minimum_fee: '最低手续费',
  buy_tax_rate: '买入税率',
  sell_tax_rate: '卖出税率',
  slippage_bps: '滑点（基点）',
  money_quantum: '金额精度',
  participation: '历史量参与上限',
  cash_buffer: '最低现金缓冲',
  cutoff_minutes: '开盘前截止（分钟）',
};
const reasonLabels: Record<string, string> = {
  REAL_SIMULATION_DISABLED: '真实前瞻模拟来源用途尚未获准；展示或历史回测许可不能替代。',
  CREATION_READINESS_BLOCKED: '当前创建所需的数据、规则或执行窗口未通过核验。',
  CREATION_CAPITAL_BELOW_LOT:
    '按已核历史参考价格、费用和现金缓冲，初始资金不足最小交易单位；请调整资金后重新检查。',
  CREATION_HISTORICAL_VOLUME_BELOW_LOT:
    '已知历史成交量的保守数量上限不足最小交易单位，暂不能建立可启用实验。',
  REAL_SIMULATION_NOT_APPROVED: '真实前瞻模拟来源用途尚未获准。',
  SOURCE_NOT_APPROVED: '来源使用条件尚未批准。',
  REAL_SIMULATION_SOURCE_UNAVAILABLE: '真实模拟的完整来源依据尚未提供。',
  EVIDENCE_MISSING: '缺少当前所需的自动数据依据。',
  EXECUTION_DATA_NOT_APPROVED: '执行数据尚未获准用于前瞻模拟。',
  IDENTITY_NOT_VERIFIED: '品种身份尚未核验。',
  FROZEN_STRATEGY_UNAVAILABLE: '此发布的冻结算法暂不可用。',
  RELEASE_ARCHIVED: '此发布已归档，不能创建新的实验。',
  TRADE_MAPPING_REQUIRED: '此发布缺少可执行的交易映射。',
};
type Intent = { command: CreationCommand; check: CreationCheck; state: 'submitting' | 'unknown' };

/** This owner remains mounted while collapsed. Submitted writes are never aborted. */
export function CreateExperiment({
  scope,
  onCreated,
  onLeaveGuard,
}: {
  scope: AccountScope;
  onCreated?: (created: CreatedExperiment) => void;
  onLeaveGuard?: RegisterDraftLeaveGuard;
}) {
  const [owner] = useState(() => crypto.randomUUID());
  const [open, setOpen] = useState(false);
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [draftId, setDraftId] = useState('');
  const [releases, setReleases] = useState<Release[]>([]);
  const [releaseId, setReleaseId] = useState('');
  const [name, setName] = useState('');
  const [capital, setCapital] = useState('100000');
  const [loading, setLoading] = useState(false);
  const [checking, setChecking] = useState(false);
  const [preview, setPreview] = useState<{ value: CreationCheck; expires: number } | null>(null);
  const [expired, setExpired] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [intent, setIntent] = useState<Intent | null>(null);
  const [querying, setQuerying] = useState(false);
  const [created, setCreated] = useState<CreatedExperiment | null>(null);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState<unknown>(null);
  const mounted = useRef(true),
    currentIntent = useRef<Intent | null>(null);
  const read = useRef<AbortController | null>(null);
  const commandRead = useRef<AbortController | null>(null);
  const previousScope = useRef(scope);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      read.current?.abort();
      commandRead.current?.abort();
    };
  }, []);
  useEffect(() => {
    if (previousScope.current === scope) return;
    previousScope.current = scope;
    // Viewer navigation must not replace a submitted command's original scope.
    if (currentIntent.current || created) return;
    read.current?.abort();
    setDrafts([]);
    setDraftId('');
    setReleases([]);
    setReleaseId('');
    setPreview(null);
    setConfirmed(false);
    setChecking(false);
    setLoading(false);
    setError(null);
    setNotice('');
  }, [scope, created]);
  useEffect(
    () =>
      onLeaveGuard?.({
        owner,
        name: name || '新建模拟实验',
        dirty: false,
        busy: intent !== null,
        canSave: false,
        save: async () => false,
      }),
    [onLeaveGuard, owner, name, intent],
  );
  useEffect(() => {
    if (!intent) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [intent]);
  useEffect(() => {
    if (!preview || preview.value.status !== 'ready') return;
    const timer = window.setTimeout(
      () => {
        setExpired(true);
        setConfirmed(false);
      },
      Math.max(0, Math.min(2147483647, preview.expires - performance.now())),
    );
    return () => window.clearTimeout(timer);
  }, [preview]);
  const formScope = intent?.command.scope ?? created?.data_mode ?? scope;
  const release = releases.find((r) => r.id === releaseId);
  const request: CreationRequest = {
    scope: formScope,
    release_id: releaseId,
    name,
    initial_cash: capital,
    execution_profile_id: EXECUTION_PROFILE,
  };
  const resetCheck = () => {
    read.current?.abort();
    setChecking(false);
    setPreview(null);
    setExpired(false);
    setConfirmed(false);
    setError(null);
    setNotice('');
  };
  async function loadDrafts() {
    resetCheck();
    const controller = new AbortController();
    read.current = controller;
    setLoading(true);
    try {
      const value = await getDrafts(controller.signal);
      if (!controller.signal.aborted) setDrafts(value.items);
    } catch (e) {
      if (!controller.signal.aborted) setError(e);
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }
  async function selectDraft(id: string) {
    resetCheck();
    setDraftId(id);
    setReleaseId('');
    setReleases([]);
    if (!id) return;
    const controller = new AbortController();
    read.current = controller;
    setLoading(true);
    try {
      const value = await getReleases(id, controller.signal, false);
      if (!controller.signal.aborted)
        setReleases(
          value.items.filter(
            (r) =>
              !r.archived &&
              r.config.instrument_ids.length === 1 &&
              r.config.instrument_ids[0].startsWith('TEST:') === (scope === 'fixture'),
          ),
        );
    } catch (e) {
      if (!controller.signal.aborted) setError(e);
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }
  async function inspect() {
    if (!release || intent || !validCreationRequest(request)) return;
    resetCheck();
    const controller = new AbortController();
    read.current = controller;
    setChecking(true);
    const started = performance.now();
    try {
      const value = await checkCreation(request, release, controller.signal);
      if (controller.signal.aborted) return;
      const expires =
        value.valid_until === null
          ? 0
          : started +
            Number(creationMicros(value.valid_until) - creationMicros(value.checked_at)) / 1000;
      setExpired(value.status === 'ready' && performance.now() >= expires);
      setPreview({ value, expires });
    } catch (e) {
      if (!controller.signal.aborted) setError(e);
    } finally {
      if (!controller.signal.aborted) setChecking(false);
    }
  }
  function accept(value: CreatedExperiment, lease: Intent) {
    if (!mounted.current || currentIntent.current !== lease) return;
    currentIntent.current = null;
    setIntent(null);
    setCreated(value);
    setError(null);
    setNotice('实验已创建，尚未启用；两个账户未生成订单或执行窗口。');
    onCreated?.(value);
  }
  async function submit(existing?: Intent) {
    if (created || checking || querying) return;
    const check = existing?.check ?? preview?.value;
    if (!check) return;
    if (
      !existing &&
      (!confirmed || expired || performance.now() >= preview!.expires || check.status !== 'ready')
    ) {
      setExpired(true);
      setConfirmed(false);
      return;
    }
    if (currentIntent.current && !existing) return;
    const lease: Intent = existing ?? {
      command: {
        ...check.request,
        check_id: check.check_id!,
        idempotency_key: crypto.randomUUID(),
        confirmed: true,
      },
      check: structuredClone(check),
      state: 'submitting',
    };
    currentIntent.current = lease;
    setIntent({ ...lease, state: 'submitting' });
    setError(null);
    setNotice('');
    try {
      accept(await createExperiment(lease.command, lease.check), lease);
    } catch (e) {
      if (!mounted.current || currentIntent.current !== lease) return;
      if (!existing && e instanceof CreationApiError && e.outcome === 'rejected') {
        currentIntent.current = null;
        setIntent(null);
        setPreview(null);
        setConfirmed(false);
      } else {
        lease.state = 'unknown';
        setIntent({ ...lease });
      }
      setError(e);
    }
  }
  async function verify() {
    const lease = currentIntent.current;
    if (!lease || lease.state !== 'unknown' || querying) return;
    const controller = new AbortController();
    commandRead.current?.abort();
    commandRead.current = controller;
    setQuerying(true);
    setError(null);
    try {
      const value = await getCreationCommand(lease.command, lease.check, controller.signal);
      if (controller.signal.aborted || currentIntent.current !== lease) return;
      if (value.status === 'created') accept(value.result, lease);
      else setNotice('尚未查到已确认结果；原请求仍可能在处理中。操作标识已保留，不会自动新建。');
    } catch (e) {
      if (!controller.signal.aborted) setError(e);
    } finally {
      if (!controller.signal.aborted) setQuerying(false);
    }
  }
  const held = intent !== null;
  const check = preview?.value;
  return (
    <section className="panel ce-panel" aria-label="新建模拟实验">
      <div className="ce-heading">
        <div>
          <span className="sa-eyebrow">NEW EXPERIMENT / 独立实验</span>
          <h2>新建模拟实验</h2>
          <p>选择冻结发布，核对条件，再建立尚未启用的双账户实验。</p>
        </div>
        <Button
          variant="outline"
          disabled={held}
          onClick={() => {
            if (open) {
              read.current?.abort();
              setLoading(false);
              setChecking(false);
              setOpen(false);
            } else {
              setOpen(true);
              if (!drafts.length) void loadDrafts();
            }
          }}
        >
          <Plus size={16} />
          {open ? '收起创建表单' : '配置新实验'}
        </Button>
      </div>
      {open && (
        <div className="ce-body">
          {formScope === 'fixture' && (
            <p className="ce-scope">TEST 隔离实验 · 合成来源，不是真实行情或收益。</p>
          )}
          {!created && (
            <>
              <div className="ce-fields">
                <label>
                  选择策略
                  <select
                    disabled={held || loading}
                    value={draftId}
                    onChange={(e) => void selectDraft(e.target.value)}
                  >
                    <option value="">请选择已登记策略</option>
                    {drafts.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.config.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  冻结发布版本
                  <select
                    disabled={held || loading || !draftId}
                    value={releaseId}
                    onChange={(e) => {
                      resetCheck();
                      setReleaseId(e.target.value);
                    }}
                  >
                    <option value="">请选择具体发布版本</option>
                    {releases.map((r) => (
                      <option key={r.id} value={r.id}>
                        v{r.version} · {r.config.name} · {r.config.instrument_ids[0]}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  实验名称
                  <input
                    disabled={held}
                    value={name}
                    onChange={(e) => {
                      resetCheck();
                      setName(e.target.value);
                    }}
                    maxLength={80}
                  />
                </label>
                <label>
                  初始资金
                  <input
                    disabled={held}
                    value={capital}
                    aria-label="初始资金"
                    inputMode="decimal"
                    onChange={(e) => {
                      resetCheck();
                      setCapital(e.target.value);
                    }}
                    aria-describedby="ce-capital-note"
                  />
                  <small id="ce-capital-note">
                    精确十进制金额；币种由所选品种与服务端规则确定。
                  </small>
                </label>
              </div>
              <p className="sa-muted">
                执行配置：下一合法时段开盘假设，日终确认。费用、滑点和交易约束由服务端提供，不能上传价格、数量或批准标志。
              </p>
              {loading && <p role="status">正在读取登记策略或发布版本…</p>}
              {!loading && draftId && !releases.length && (
                <p className="sa-muted">此策略暂无同范围的可选非归档发布，请先正常发布策略。</p>
              )}
              <div className="ce-actions">
                <Button
                  variant="outline"
                  disabled={
                    held || loading || checking || !release || !validCreationRequest(request)
                  }
                  onClick={() => void inspect()}
                >
                  <RefreshCw size={15} />
                  {checking ? '正在检查创建条件…' : check ? '重新检查创建条件' : '检查创建条件'}
                </Button>
                <Button variant="link" disabled={held || loading} onClick={() => void loadDrafts()}>
                  重新读取策略
                </Button>
              </div>
            </>
          )}
          {check && !created && (
            <div className="ce-check" role="status">
              <h3>
                {check.status === 'blocked'
                  ? '暂不能创建实验'
                  : expired
                    ? '创建检查已过期'
                    : '本次条件通过，尚未创建'}
              </h3>
              {check.status === 'blocked' ? (
                <ul>
                  {check.reasons.map((r, i) => (
                    <li key={`${r.category}:${r.code}:${i}`}>
                      {reasonLabels[r.code] ??
                        '所选发布的创建条件尚未满足，请核对数据来源、交易规则与用途许可。'}
                      <small>{r.code}</small>
                    </li>
                  ))}
                </ul>
              ) : (
                check.execution && (
                  <>
                    <div className="ce-check-summary">
                      <span>
                        {check.instrument.id} · {check.instrument.currency}
                      </span>
                      <strong>
                        {money(check.request.initial_cash)} {check.instrument.currency}
                      </strong>
                      <span>有效至 {stamp(check.valid_until!)}</span>
                    </div>
                    <details>
                      <summary>完整费用、执行机会与独立基准</summary>
                      <dl className="sa-details">
                        {Object.entries(check.execution.rules).map(([key, value]) => (
                          <div key={key}>
                            <dt>{ruleLabels[key]}</dt>
                            <dd>
                              {key === 'max_order_quantity' && value === null
                                ? '未设置单笔数量上限'
                                : String(value)}
                            </dd>
                          </div>
                        ))}
                        <div>
                          <dt>首次决策收盘</dt>
                          <dd>{stamp(check.execution.first_decision.closes_at)}</dd>
                        </div>
                        <div>
                          <dt>决策窗口</dt>
                          <dd>
                            {stamp(check.execution.first_decision.window_start)} —{' '}
                            {stamp(check.execution.first_decision.window_end)}
                          </dd>
                        </div>
                        <div>
                          <dt>对应执行开盘</dt>
                          <dd>{stamp(check.execution.first_decision.opens_at)}</dd>
                        </div>
                        <div>
                          <dt>独立基准</dt>
                          <dd>
                            单独的买入持有账户；同币种、同初始资金。保留残余现金，不再投资分红。账户之间不汇总总资产或总收益。
                          </dd>
                        </div>
                      </dl>
                    </details>
                    {!held && (
                      <label className="ce-confirm">
                        <input
                          type="checkbox"
                          disabled={expired}
                          checked={confirmed}
                          onChange={(e) => setConfirmed(e.target.checked)}
                        />
                        我已核对冻结发布、资金、费用与独立基准；创建后尚未启用，不产生订单或窗口。
                      </label>
                    )}
                    {!held && (
                      <Button
                        disabled={!confirmed || expired || checking}
                        onClick={() => void submit()}
                      >
                        <ShieldCheck size={16} />
                        确认创建实验
                      </Button>
                    )}
                  </>
                )
              )}
              <ul className="ce-limitations">
                {check.limitations.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            </div>
          )}
          {held && (
            <div className="ce-pending" role="status">
              <strong>
                {intent.state === 'submitting' ? '正在提交本次创建…' : '创建结果待确认'}
              </strong>
              <p>原配置与操作标识保留。不会取消提交或更换标识；当前其他账户仍可正常查看和操作。</p>
              <code>{intent.command.idempotency_key}</code>
              {intent.state === 'unknown' && (
                <div className="ce-actions">
                  <Button disabled={querying} onClick={() => void verify()}>
                    {querying ? '正在核对原命令…' : '核对本次创建结果'}
                  </Button>
                  <Button
                    variant="outline"
                    disabled={querying}
                    onClick={() => void submit(currentIntent.current!)}
                  >
                    按原操作标识确认重试
                  </Button>
                </div>
              )}
            </div>
          )}
          {error !== null && (
            <div className="sa-notice sa-error" role="alert">
              {error instanceof CreationApiError ? creationError(error) : strategyError(error)}
            </div>
          )}
          {notice && (
            <p className="ce-notice" role="status">
              {notice}
            </p>
          )}
          {created && (
            <div className="ce-success">
              <h3>{created.name}</h3>
              <strong>
                {money(created.initial_cash)} {created.currency}
              </strong>
              <p>
                策略发布 v{release?.version ?? check?.release.version} · {created.instrument_id} ·
                已创建，尚未启用
              </p>
              <p>
                独立买入持有基准已一同创建；两个账户零订单、零执行窗口。打开后须单独检查并明确启用。
              </p>
              <a
                className="button ce-open"
                href={accountTargetUrl({
                  accountId: created.id,
                  releaseId: created.release_id,
                  instrumentId: created.instrument_id,
                  scope: created.data_mode,
                  includeArchived: false,
                  origin: 'creation',
                })}
              >
                打开本次实验账户
              </a>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
