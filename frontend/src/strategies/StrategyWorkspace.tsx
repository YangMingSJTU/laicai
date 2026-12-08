import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useIsMutating, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  Copy,
  FileCheck2,
  GitBranch,
  Layers3,
  LoaderCircle,
  LockKeyhole,
  Plus,
  Save,
  ShieldCheck,
  TrendingUp,
} from 'lucide-react';
import { Button } from '../components/ui/button';
import { getInstruments, type Instrument } from '../market/api';
import { marketAnalysisMarkersKey } from '../market/analysis-markers-api';
import { ReadonlyFields, WorkspaceNotice, WorkspaceSection } from './WorkspaceParts';
import {
  executeCommand,
  getDraft,
  getDrafts,
  getReleases,
  getTemplates,
  strategyError,
  StrategyApiError,
  type Command,
  type CommandResult,
  type Draft,
  type Release,
  type StrategyConfig,
  type StrategyTemplate,
} from './api';
import './workspace.css';
import { BacktestPanel } from './BacktestPanel';
import { StrategyObservationPanel } from './StrategyObservationPanel';
import { PredictionTargetFields, PredictionTargetSummary } from './PredictionTargetFields';
import { predictionTargetIssue } from './prediction-target';
import { PredictionPanel } from './PredictionPanel';
import { strategyTargetUrl } from './strategy-links';
import { StrategyOverview } from './StrategyOverview';
import type { OverviewScope } from './overview-api';
import type { RegisterDraftLeaveGuard } from './draft-leave-guard';
import { draftStartingConfig, type DraftStartingPoint } from './draft-starting-point';

const WRITE_KEY = ['strategy-workspace', 'write'];
const DRAFTS_KEY = ['strategy-workspace', 'drafts'];
const draftKey = (id: string) => ['strategy-workspace', 'draft', id];
const releasesKey = (id: string) => ['strategy-workspace', 'releases', id];
type Perform = (
  command: Command,
  refreshOnSuccess?: () => boolean,
) => Promise<CommandResult | null>;
const date = (value: string) =>
  new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(new Date(value));
const algorithmName = (id: string) => (id === 'dual-ma' ? '双均线趋势' : '价格动量');
const copyConfig = (value: StrategyConfig): StrategyConfig => structuredClone(value);

function TemplateChooser({
  templates,
  pending,
  perform,
  onCreated,
}: {
  templates: StrategyTemplate[];
  pending: boolean;
  perform: Perform;
  onCreated: (draft: Draft) => void;
}) {
  const [selected, setSelected] = useState<string | null>(null);
  const [startingPoint, setStartingPoint] = useState<DraftStartingPoint>('template');
  const [error, setError] = useState<unknown>(null);
  const selectedTemplate = templates.find((item) => item.id === selected);
  const config = selectedTemplate
    ? draftStartingConfig(selectedTemplate.default_config, startingPoint)
    : null;
  const create = async () => {
    if (!config) return;
    setError(null);
    try {
      const result = await perform({ kind: 'create', config });
      if (result?.kind === 'draft') onCreated(result.data);
    } catch (caught) {
      setError(caught);
    }
  };
  return (
    <WorkspaceSection
      title="从已登记的规则开始"
      description="选择一个可解释的起点，再写下你的假设。创建草稿不会启用调度。"
    >
      <div className="sw-template-grid">
        {templates.map((item) => (
          <button
            key={item.id}
            className="sw-template"
            aria-pressed={selected === item.id}
            onClick={() => setSelected(item.id)}
            disabled={pending}
          >
            <span className="sw-template-icon">
              {item.id === 'dual-ma' ? <Layers3 size={23} /> : <TrendingUp size={23} />}
            </span>
            <strong>{item.name}</strong>
            <p>{item.description}</p>
            <span className="sw-template-meta">
              方向与目标权重{' '}
              <span>{selected === item.id ? <Check size={16} /> : <ArrowRight size={16} />}</span>
            </span>
          </button>
        ))}
      </div>
      <div className="sw-subsection">
        <label className="sw-field">
          草稿起点
          <select
            aria-label="草稿起点"
            value={startingPoint}
            disabled={pending}
            onChange={(event) => setStartingPoint(event.target.value as DraftStartingPoint)}
          >
            <option value="template">普通研究 · 保留模板默认配置</option>
            <option value="reviewed-history">沪深300ETF · 已审历史研究（180分钟）</option>
          </select>
        </label>
        {startingPoint === 'reviewed-history' ? (
          <>
            <p className="sw-note">
              为沪深300ETF（XSHG:510300）的受限历史研究填写品种与收盘后180分钟决策；算法、参数、风险及其他时序沿用所选登记模板。
            </p>
            <ReadonlyFields
              fields={[
                ['固定研究区间', '2026-02-02 — 2026-06-30'],
                ['预热起点', '2026-01-05起预热；不代表当时已知信息。'],
              ]}
            />
            <p className="sw-note">
              预设不代表本地数据已封存或用途权限已就绪。创建后仍需保存、校验并明确发布，再在回测区核对数据；不会自动启用调度、登记数据或创建回测，不开放前瞻模拟。
            </p>
            {selectedTemplate && !config && (
              <p className="sw-note" role="status">
                登记模板的截止时点不晚于180分钟，无法使用此起点；请选择其他模板或保留默认配置，不会自动修改截止时点。
              </p>
            )}
          </>
        ) : (
          <p className="sw-note">保留所选登记模板的默认品种与时序，创建后可继续编辑。</p>
        )}
      </div>
      {error !== null && (
        <div className="sw-subsection">
          <WorkspaceNotice title="草稿未创建" error>
            {strategyError(error)}
          </WorkspaceNotice>
        </div>
      )}
      <div className="sw-action-row">
        <Button onClick={() => void create()} disabled={!config || pending}>
          {pending ? <LoaderCircle size={15} className="spin" /> : <Plus size={15} />}创建草稿
        </Button>
        <small>仅使用登记实现；不支持上传代码或在线执行脚本。</small>
      </div>
    </WorkspaceSection>
  );
}

function VersionHistory({
  draft,
  releases,
  pending,
  dirty,
  perform,
  onCreated,
}: {
  draft: Draft;
  releases: Release[];
  pending: boolean;
  dirty: boolean;
  perform: Perform;
  onCreated: (draft: Draft) => void;
}) {
  const [error, setError] = useState<unknown>(null);
  const [showArchived, setShowArchived] = useState(false);
  const visible = releases.filter((item) => showArchived || !item.archived);
  const archive = async (release: Release) => {
    setError(null);
    try {
      await perform({
        kind: 'visibility',
        id: release.id,
        revision: release.lifecycle.revision,
        archived: !release.archived,
      });
    } catch (caught) {
      setError(caught);
    }
  };
  const copy = async (id: string) => {
    setError(null);
    try {
      const result = await perform({ kind: 'copy', id });
      if (result?.kind === 'draft') onCreated(result.data);
    } catch (caught) {
      setError(caught);
    }
  };
  return (
    <WorkspaceSection
      number="04"
      title="已发布版本"
      description="版本记录冻结当时的完整配置。修改从新草稿开始，旧版本与旧结果始终保留。"
      actions={
        <label className="sw-archive-toggle">
          <input
            type="checkbox"
            checked={showArchived}
            onChange={(event) => setShowArchived(event.target.checked)}
          />
          显示已归档（{releases.filter((item) => item.archived).length}）
        </label>
      }
    >
      {!releases.length ? (
        <WorkspaceNotice title="还没有发布版本">
          先保存并校验草稿；通过后再明确确认发布。校验通过不代表策略会盈利。
        </WorkspaceNotice>
      ) : (
        <ul className="sw-versions">
          {visible.map((item) => (
            <li className="sw-version" key={item.id}>
              <div className="sw-version-heading">
                <div>
                  <strong>v{item.version}</strong>
                  <span className="badge badge-neutral">
                    <LockKeyhole size={11} />
                    {item.archived ? '已归档 · 只读' : '只读版本'}
                  </span>
                </div>
                <small>
                  发布于 {date(item.published_at)} · 草稿修订 {item.draft_revision}
                </small>
              </div>
              <div className="sw-version-actions">
                <small>
                  {item.config.name} · {algorithmName(item.config.algorithm_id)}
                </small>
                {pending || dirty ? (
                  <Button variant="link" size="small" disabled>
                    查看此版本 <ArrowRight size={13} />
                  </Button>
                ) : (
                  <Button asChild variant="link" size="small">
                    <a
                      href={strategyTargetUrl({
                        kind: 'release',
                        releaseId: item.id,
                        instrumentId: item.config.instrument_ids[0],
                        scope: item.config.instrument_ids[0].startsWith('TEST:')
                          ? 'fixture'
                          : 'real',
                      })}
                    >
                      查看此版本 <ArrowRight size={13} />
                    </a>
                  </Button>
                )}
                <Button
                  variant="outline"
                  size="small"
                  disabled={pending || dirty}
                  onClick={() => void copy(item.id)}
                >
                  <Copy size={13} />
                  复制为新草稿
                </Button>
                <Button
                  variant="ghost"
                  size="small"
                  disabled={pending}
                  onClick={() => void archive(item)}
                >
                  {item.archived ? '恢复版本' : '归档版本'}
                </Button>
              </div>
              <details>
                <summary>查看此版本的完整配置与标识</summary>
                <ReadonlyFields
                  fields={[
                    ['研究假设', item.config.hypothesis],
                    ['适用品种', item.config.instrument_ids.join('、')],
                    [
                      '参数',
                      Object.entries(item.config.parameters)
                        .map(([key, value]) => `${key} = ${value}`)
                        .join(' / '),
                    ],
                    ['最小输入', `${item.config.minimum_history} 条已完成日线 · 不复权收盘价`],
                    [
                      '调度窗口',
                      `收盘后 ${item.config.timing.delay_minutes} 至 ${item.config.timing.deadline_minutes} 分钟；最多延迟 ${item.config.timing.max_data_delay_sessions} 个交易日`,
                    ],
                    [
                      '风险上限',
                      `最大目标仓位 ${item.config.risk.max_position_weight} / 最低现金比例 ${item.config.risk.min_cash_weight}`,
                    ],
                    [
                      '输出与映射',
                      '方向与目标权重；偏多时做多，其他状态持有现金；仅允许下一可执行开盘',
                    ],
                    ['版本说明', item.config.note || '未填写'],
                    ['发布 ID', <code>{item.id}</code>],
                    ['策略实现版本', <code>{item.strategy_version_id}</code>],
                    ['代码指纹', <code>{item.code_hash}</code>],
                    ['配置指纹', <code>{item.config_hash}</code>],
                  ]}
                />
                <h4>冻结预测目标</h4>
                <PredictionTargetSummary target={item.config.prediction_target} />
              </details>
            </li>
          ))}
        </ul>
      )}
      {releases.length > 0 && (
        <p className="sw-note">
          归档只控制版本列表可见性，不会暂停或停止调度，也不删除旧报告。
          {!visible.length && '当前版本均已归档，可勾选上方选项查看。'}
        </p>
      )}
      {dirty && releases.length > 0 && (
        <p className="sw-note">
          当前草稿有未保存修改，保存或明确重新载入后才能切换到复制的新草稿。
        </p>
      )}
      {draft.origin_release_id && (
        <p className="sw-note">
          本草稿复制自发布版本 <code>{draft.origin_release_id}</code>；原版本不会改变。
        </p>
      )}
      {error !== null && (
        <WorkspaceNotice title="版本复制未完成" error>
          {strategyError(error)}
        </WorkspaceNotice>
      )}
    </WorkspaceSection>
  );
}

function DraftEditor({
  initial,
  templates,
  instruments,
  pending,
  perform,
  onCreated,
  onDirty,
  onLeaveGuard,
}: {
  initial: Draft;
  templates: StrategyTemplate[];
  instruments: Instrument[];
  pending: boolean;
  perform: Perform;
  onCreated: (draft: Draft) => void;
  onDirty: (dirty: boolean) => void;
  onLeaveGuard?: RegisterDraftLeaveGuard;
}) {
  const [base, setBase] = useState(initial);
  const [form, setForm] = useState(() => copyConfig(initial.config));
  const [error, setError] = useState<unknown>(null);
  const [feedback, setFeedback] = useState('');
  const [confirmPublish, setConfirmPublish] = useState(false);
  const [publishAccepted, setPublishAccepted] = useState(false);
  const [confirmReload, setConfirmReload] = useState(false);
  const [reloading, setReloading] = useState(false);
  const dirty = JSON.stringify(form) !== JSON.stringify(base.config);
  const busy = pending || reloading;
  const targetIssue = predictionTargetIssue(form.prediction_target);
  const template = templates.find((item) => item.id === form.algorithm_id);
  const [leaveOwner] = useState(() => crypto.randomUUID());
  const saveForLeave = useRef<(willContinue: () => boolean) => Promise<boolean>>(async () => false);
  useLayoutEffect(() => {
    saveForLeave.current = (willContinue) => act('save', () => !willContinue());
  });
  useEffect(
    () =>
      onLeaveGuard?.({
        owner: leaveOwner,
        name: form.name || '当前策略草稿',
        dirty,
        busy,
        canSave: dirty && !busy && !targetIssue,
        save: (willContinue) => saveForLeave.current(willContinue),
      }),
    [onLeaveGuard, leaveOwner, form.name, dirty, busy, targetIssue],
  );
  const validation = base.validation;
  const validated =
    !dirty &&
    base.status === 'validated' &&
    validation?.passed &&
    validation.checked_revision === base.revision;
  const releases = useQuery({
    queryKey: releasesKey(base.id),
    queryFn: ({ signal }) => getReleases(base.id, signal),
    retry: false,
  });
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (dirty || busy) {
        event.preventDefault();
        event.returnValue = '';
      }
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty, busy]);
  const change = (next: StrategyConfig) => {
    setForm(next);
    setFeedback('');
    setConfirmPublish(false);
    onDirty(JSON.stringify(next) !== JSON.stringify(base.config));
  };
  const accept = (draft: Draft) => {
    setBase(draft);
    setForm(copyConfig(draft.config));
    onDirty(false);
    setConfirmReload(false);
    setConfirmPublish(false);
  };
  const act = async (kind: 'save' | 'validate' | 'publish', refreshOnSuccess?: () => boolean) => {
    if (targetIssue || busy) return false;
    setError(null);
    setFeedback('');
    try {
      const result = await perform(
        kind === 'save'
          ? { kind, id: base.id, revision: base.revision, config: form }
          : { kind, id: base.id, revision: base.revision },
        refreshOnSuccess,
      );
      if (result?.kind === 'draft') {
        accept(result.data);
        setFeedback(
          kind === 'save'
            ? '草稿已保存，发布前请校验当前修订。'
            : result.data.validation?.passed
              ? '当前修订校验通过；发布仍需你明确确认。'
              : '校验未通过，请根据原因修改草稿。',
        );
        return kind === 'save';
      }
      if (result?.kind === 'release') {
        setConfirmPublish(false);
        setPublishAccepted(false);
        setFeedback(`v${result.data.version} 已发布。观察调度仍需单独启用。`);
      }
    } catch (caught) {
      setError(caught);
    }
    return false;
  };
  const reload = async () => {
    setReloading(true);
    setError(null);
    try {
      accept(await getDraft(base.id));
      setFeedback('已载入服务器保存的草稿。');
    } catch (caught) {
      setError(caught);
    } finally {
      setReloading(false);
    }
  };
  return (
    <>
      <div className={`sw-save-bar ${dirty || busy ? 'sw-save-bar-active' : ''}`}>
        <div>
          <strong>{dirty ? '本地修改尚未保存' : `草稿修订 ${base.revision}`}</strong>
          <small role="status">
            {feedback || (busy ? '正在等待服务器确认，请勿重复操作。' : '保存不发布，发布不交易。')}
          </small>
        </div>
        <div className="sw-action-row">
          <Button variant="ghost" disabled={busy} onClick={() => setConfirmReload(true)}>
            重新载入
          </Button>
          <Button
            disabled={!dirty || busy || Boolean(targetIssue)}
            onClick={() => void act('save')}
          >
            {busy ? <LoaderCircle size={14} className="spin" /> : <Save size={14} />}保存草稿
          </Button>
        </div>
      </div>
      {error !== null && (
        <WorkspaceNotice
          title={
            error instanceof StrategyApiError && error.code === 'REVISION_CONFLICT'
              ? '草稿版本发生冲突'
              : '操作未完成'
          }
          error
        >
          {strategyError(error)}
        </WorkspaceNotice>
      )}
      <WorkspaceSection
        number="01"
        title="研究假设与范围"
        description={`${algorithmName(form.algorithm_id)} · 草稿修订 ${base.revision} · 保存于 ${date(base.updated_at)}`}
        actions={
          <span className={`badge ${validated ? 'badge-green' : 'badge-neutral'}`}>
            {dirty ? '有未保存修改' : validated ? '校验通过' : '草稿'}
          </span>
        }
      >
        <div className="sw-form-grid">
          <label className="sw-field sw-field-wide">
            策略名称
            <input
              value={form.name}
              maxLength={80}
              disabled={busy}
              onChange={(event) => change({ ...form, name: event.target.value })}
            />
          </label>
          <label className="sw-field sw-field-wide">
            研究假设
            <textarea
              aria-label="研究假设"
              value={form.hypothesis}
              maxLength={2000}
              disabled={busy}
              onChange={(event) => change({ ...form, hypothesis: event.target.value })}
            />
            <small>说明你要观察的现象与可能失效的条件，不以“稳定盈利”等结论代替假设。</small>
          </label>
          <label className="sw-field">
            适用品种
            <select
              aria-label="适用品种"
              value={form.instrument_ids[0]}
              disabled={busy}
              onChange={(event) => change({ ...form, instrument_ids: [event.target.value] })}
            >
              {!instruments.some((item) => item.id === form.instrument_ids[0]) && (
                <option value={form.instrument_ids[0]}>
                  {form.instrument_ids[0]} · 目录待确认
                </option>
              )}
              {instruments.map((item) => (
                <option value={item.id} key={item.id}>
                  {item.name} · {item.id}
                </option>
              ))}
            </select>
            <small>首版固定单品种；目录收录不表示行情源已通过核验。</small>
          </label>
          <label className="sw-field">
            登记算法
            <input aria-label="登记算法" readOnly value={algorithmName(form.algorithm_id)} />
            <small>切换算法请新建草稿；不原位改写旧版本。</small>
          </label>
        </div>
      </WorkspaceSection>
      <WorkspaceSection
        number="02"
        title="参数、输入与风险"
        description="参数与边界一起保存。所有比例使用十进制字符串传输，前端不参与策略计算。"
      >
        <div className="sw-form-grid">
          {template?.parameter_definitions.map((parameter) => (
            <label className="sw-field" key={parameter.name}>
              {parameter.label}
              <input
                aria-label={parameter.label}
                type="number"
                value={form.parameters[parameter.name] ?? ''}
                min={parameter.min}
                max={parameter.max}
                step={parameter.type === 'integer' ? 1 : 'any'}
                disabled={busy}
                onChange={(event) =>
                  change({
                    ...form,
                    parameters: {
                      ...form.parameters,
                      [parameter.name]:
                        parameter.type === 'integer'
                          ? Number(event.target.value)
                          : event.target.value,
                    },
                  })
                }
              />
              <small>
                {parameter.min}–{parameter.max} {parameter.unit} · 默认 {parameter.default}
              </small>
            </label>
          ))}
          <label className="sw-field">
            最小历史长度
            <input
              aria-label="最小历史长度"
              type="number"
              min={2}
              max={5000}
              step={1}
              value={form.minimum_history}
              disabled={busy}
              onChange={(event) => change({ ...form, minimum_history: Number(event.target.value) })}
            />
            <small>有效已完成交易日；不足或存在未解释缺口时不输出信号。</small>
          </label>
        </div>
        <div className="sw-subsection">
          <h3>输入要求</h3>
          <ReadonlyFields
            fields={[
              ['数据源与字段', '已完成日线 · 不复权收盘价 close'],
              ['交易日历', '适用品种的已核验交易日历，不以周一至周五替代'],
            ]}
          />
        </div>
        <div className="sw-subsection">
          <h3>输出与交易映射</h3>
          <ReadonlyFields
            fields={[
              ['输出定义', '方向与目标权重，不产生未来价格路径或盈利概率'],
              ['映射规则', '偏多时持有多头目标仓位，否则持有现金；最早使用下一可执行开盘'],
            ]}
          />
          <p className="sw-note">
            映射只是冻结的研究规则，发布不会生成订单；实际交易仍需独立的行情、执行与账户能力验收。
          </p>
        </div>
        <div className="sw-subsection">
          <h3>风险边界</h3>
          <div className="sw-form-grid">
            <label className="sw-field">
              最大目标仓位（比例）
              <input
                aria-label="最大目标仓位（比例）"
                type="number"
                min="0"
                max="1"
                step="0.01"
                value={form.risk.max_position_weight}
                disabled={busy}
                onChange={(event) =>
                  change({
                    ...form,
                    risk: { ...form.risk, max_position_weight: event.target.value },
                  })
                }
              />
              <small>0.9 表示 90%；只做多、不加杠杆。</small>
            </label>
            <label className="sw-field">
              最低现金缓冲（比例）
              <input
                aria-label="最低现金缓冲（比例）"
                type="number"
                min="0"
                max="1"
                step="0.01"
                value={form.risk.min_cash_weight}
                disabled={busy}
                onChange={(event) =>
                  change({ ...form, risk: { ...form.risk, min_cash_weight: event.target.value } })
                }
              />
              <small>最大目标仓位与最低现金比例之和不可超过 1。</small>
            </label>
          </div>
        </div>
      </WorkspaceSection>
      <WorkspaceSection
        title="预测目标与评价口径"
        description="趋势观察不是可计分的预测。只有明确目标、期限与阈值后，才能冻结未来评价口径。"
      >
        <PredictionTargetFields
          target={form.prediction_target}
          disabled={busy}
          onChange={(prediction_target) => change({ ...form, prediction_target })}
        />
      </WorkspaceSection>
      <WorkspaceSection
        number="03"
        title="运行规则与发布"
        description="按交易日收盘触发，只使用已完成数据；运行边界属于版本的一部分。"
      >
        <div className="sw-form-grid">
          <label className="sw-field">
            收盘后开始（分钟）
            <input
              type="number"
              min={30}
              max={180}
              value={form.timing.delay_minutes}
              disabled={busy}
              onChange={(event) =>
                change({
                  ...form,
                  timing: { ...form.timing, delay_minutes: Number(event.target.value) },
                })
              }
            />
          </label>
          <label className="sw-field">
            收盘后截止（分钟）
            <input
              type="number"
              min={60}
              max={360}
              value={form.timing.deadline_minutes}
              disabled={busy}
              onChange={(event) =>
                change({
                  ...form,
                  timing: { ...form.timing, deadline_minutes: Number(event.target.value) },
                })
              }
            />
          </label>
          <label className="sw-field">
            允许数据延迟（交易日）
            <input
              type="number"
              min={0}
              max={5}
              value={form.timing.max_data_delay_sessions}
              disabled={busy}
              onChange={(event) =>
                change({
                  ...form,
                  timing: { ...form.timing, max_data_delay_sessions: Number(event.target.value) },
                })
              }
            />
          </label>
          <label className="sw-field sw-field-wide">
            版本说明
            <textarea
              value={form.note}
              maxLength={2000}
              disabled={busy}
              onChange={(event) => change({ ...form, note: event.target.value })}
              placeholder="记录参数调整的原因、适用范围与已知限制"
            />
          </label>
        </div>
        <div className="sw-subsection">
          <h3>当前保存修订的校验</h3>
          {!validation ? (
            <p className="sw-note">尚未校验。保存草稿后，校验参数、输入长度、品种与运行规则。</p>
          ) : (
            <>
              <p className="sw-note">
                修订 {validation.checked_revision} · {date(validation.checked_at)}
                {dirty && ' · 本地修改尚未包含在此结果中'}
              </p>
              <ul className="sw-validation">
                {validation.passed && (
                  <li>
                    <CheckCircle2 size={15} />
                    配置校验通过，不等同数据已接入或策略盈利认证。
                  </li>
                )}
                {validation.errors.map((item, index) => (
                  <li key={`${item.code}-${index}`} className="sw-check-error">
                    <FileCheck2 size={15} />
                    <span>
                      {item.message} <small>（{item.field}）</small>
                    </span>
                  </li>
                ))}
                {validation.warnings?.map((item, index) => (
                  <li key={`${item.code}-${index}`} className="sw-check-error">
                    <ShieldCheck size={15} />
                    {item.message}
                  </li>
                ))}
              </ul>
            </>
          )}
          <div className="sw-action-row">
            <Button variant="outline" disabled={dirty || busy} onClick={() => void act('validate')}>
              <FileCheck2 size={15} />
              校验已保存草稿
            </Button>
            <Button
              disabled={!validated || busy}
              onClick={() => {
                setConfirmPublish(true);
                setPublishAccepted(false);
              }}
            >
              <GitBranch size={15} />
              发布此修订
            </Button>
          </div>
          {confirmPublish && (
            <div className="sw-confirm">
              <h3>确认发布不可变版本</h3>
              <p>
                将冻结“{base.config.name}”的修订 {base.revision}
                。之后修改必须保存为新修订或复制为新草稿，不能修改已经发布的参数与规则。
              </p>
              {base.config.prediction_target && (
                <p>
                  本次同时冻结明确预测目标；发布本身不产生预测记录、不启用真实任务，也不提供未来价格曲线或概率。
                </p>
              )}
              <label>
                <input
                  type="checkbox"
                  checked={publishAccepted}
                  onChange={(event) => setPublishAccepted(event.target.checked)}
                  disabled={busy}
                />
                我理解发布只冻结研究配置，不启动调度，也不执行交易。
              </label>
              <div className="sw-action-row">
                <Button disabled={!publishAccepted || busy} onClick={() => void act('publish')}>
                  确认发布版本
                </Button>
                <Button variant="ghost" disabled={busy} onClick={() => setConfirmPublish(false)}>
                  取消
                </Button>
              </div>
            </div>
          )}
        </div>
      </WorkspaceSection>
      {releases.isError ? (
        <WorkspaceNotice title="发布版本读取失败" error retry={() => void releases.refetch()}>
          {strategyError(releases.error)}
        </WorkspaceNotice>
      ) : releases.isPending ? (
        <WorkspaceNotice title="正在读取版本记录" pending>
          已发布配置独立读取，不影响当前草稿编辑。
        </WorkspaceNotice>
      ) : (
        <>
          <VersionHistory
            draft={base}
            releases={releases.data.items}
            pending={busy}
            dirty={dirty}
            perform={perform}
            onCreated={onCreated}
          />
          <StrategyObservationPanel
            releases={releases.data.items}
            pending={busy}
            perform={perform}
          />
          <PredictionPanel releases={releases.data.items} />
          <BacktestPanel releases={releases.data.items} canOpenReport={!dirty && !busy} />
        </>
      )}
      {confirmReload && (
        <div className="sw-confirm">
          <h3>重新载入服务器草稿？</h3>
          <p>载入后会替换当前输入。请先自行保留需要的本地修改；已发布版本不受影响。</p>
          <div className="sw-action-row">
            <Button variant="outline" disabled={busy} onClick={() => void reload()}>
              放弃本地修改并载入
            </Button>
            <Button variant="ghost" disabled={busy} onClick={() => setConfirmReload(false)}>
              继续编辑
            </Button>
          </div>
        </div>
      )}
    </>
  );
}

function SelectedDraft({
  id,
  templates,
  instruments,
  pending,
  perform,
  onCreated,
  onDirty,
  onLeaveGuard,
}: {
  id: string;
  templates: StrategyTemplate[];
  instruments: Instrument[];
  pending: boolean;
  perform: Perform;
  onCreated: (draft: Draft) => void;
  onDirty: (dirty: boolean) => void;
  onLeaveGuard?: RegisterDraftLeaveGuard;
}) {
  const detail = useQuery({
    queryKey: draftKey(id),
    queryFn: ({ signal }) => getDraft(id, signal),
    retry: false,
  });
  if (detail.isError && !detail.data)
    return (
      <WorkspaceNotice title="草稿读取失败" error retry={() => void detail.refetch()}>
        {strategyError(detail.error)}
      </WorkspaceNotice>
    );
  if (!detail.data)
    return (
      <WorkspaceNotice title="正在读取保存的草稿" pending>
        从服务载入修订与校验记录，不使用演示配置替代。
      </WorkspaceNotice>
    );
  return (
    <>
      {detail.isError && (
        <WorkspaceNotice
          title="草稿刷新失败，本地输入仍保留"
          error
          retry={() => void detail.refetch()}
        >
          {strategyError(detail.error)}
        </WorkspaceNotice>
      )}
      <DraftEditor
        key={id}
        initial={detail.data}
        templates={templates}
        instruments={instruments}
        pending={pending}
        perform={perform}
        onCreated={onCreated}
        onDirty={onDirty}
        onLeaveGuard={onLeaveGuard}
      />
    </>
  );
}

export function StrategyWorkspace({
  onBack,
  overviewScope = 'real',
  onLeaveGuard,
}: {
  onBack?: () => void;
  overviewScope?: OverviewScope;
  onLeaveGuard?: RegisterDraftLeaveGuard;
}) {
  const client = useQueryClient();
  const [selected, setSelected] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [listLimit, setListLimit] = useState(3);
  const [search, setSearch] = useState('');
  const templates = useQuery({
    queryKey: ['strategy-workspace', 'templates'],
    queryFn: ({ signal }) => getTemplates(signal),
    retry: false,
    staleTime: 60_000,
  });
  const drafts = useQuery({
    queryKey: DRAFTS_KEY,
    queryFn: ({ signal }) => getDrafts(signal),
    retry: false,
  });
  const instruments = useQuery({
    queryKey: ['service', 'v1', 'catalog', ''],
    queryFn: ({ signal }) => getInstruments('', signal),
    retry: false,
  });
  const commandRef = useRef<{ fingerprint: string; key: string } | null>(null);
  const mutation = useMutation({
    mutationKey: WRITE_KEY,
    mutationFn: ({
      command,
      key,
    }: {
      command: Command;
      key: string;
      refreshOnSuccess?: () => boolean;
    }) => executeCommand(command, key),
    retry: false,
    onSuccess: (result, { command, refreshOnSuccess }) => {
      commandRef.current = null;
      // An acknowledged leave-save marks caches stale without starting reads
      // that the imminent real unmount would cancel. Cancelling the leave before
      // acknowledgement preserves the normal active refresh path.
      const refetchType = refreshOnSuccess?.() === false ? 'none' : 'active';
      if (result.kind === 'draft') client.setQueryData(draftKey(result.data.id), result.data);
      void client.invalidateQueries({ queryKey: DRAFTS_KEY, refetchType });
      void client.invalidateQueries({ queryKey: ['strategy-workspace', 'releases'], refetchType });
      void client.invalidateQueries({
        queryKey: ['strategy-overview', 'v1', overviewScope],
        refetchType,
      });
      if (command.kind === 'publish' || command.kind === 'visibility')
        void client.invalidateQueries({ queryKey: marketAnalysisMarkersKey });
    },
  });
  const pending = useIsMutating({ mutationKey: WRITE_KEY }) > 0;
  const perform: Perform = async (command, refreshOnSuccess) => {
    if (client.isMutating({ mutationKey: WRITE_KEY })) return null;
    const fingerprint = JSON.stringify(command);
    if (commandRef.current?.fingerprint !== fingerprint)
      commandRef.current = { fingerprint, key: crypto.randomUUID() };
    return mutation.mutateAsync({ command, key: commandRef.current.key, refreshOnSuccess });
  };
  const open = (draft: Draft) => {
    setSelected(draft.id);
    setCreating(false);
    setDirty(false);
  };
  const items = [...(drafts.data?.items ?? [])].sort(
    (a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at),
  );
  const selectedId = selected ?? items[0]?.id;
  const filteredItems = items.filter((item) =>
    `${item.config.name} ${item.config.hypothesis} ${algorithmName(item.config.algorithm_id)}`
      .toLocaleLowerCase()
      .includes(search.trim().toLocaleLowerCase()),
  );
  // Fix the initial identity once; a later list refresh must not select a different draft.
  if (selected === null && items.length) setSelected(items[0].id);
  return (
    <div className="strategy-workspace">
      {onBack && (
        <Button variant="link" size="small" onClick={onBack} disabled={pending || dirty}>
          <ArrowLeft size={14} />
          返回当前品种
        </Button>
      )}
      <div className="sw-page-heading">
        <div>
          <span className="eyebrow">RESEARCH STUDIO / 策略工作区</span>
          <h1>把想法，写成可验证的规则。</h1>
          <p>从研究假设开始，保留每一次配置与发布的依据。</p>
        </div>
        <div className="sw-safety-label">
          <ShieldCheck size={16} />
          版本化研究 · 不自动交易
        </div>
      </div>
      <StrategyOverview scope={overviewScope} navigationLocked={pending || dirty} />
      <div className="sw-layout">
        <aside className="panel sw-sidebar" aria-label="策略列表">
          <div className="sw-sidebar-heading">
            <h2>我的策略</h2>
            <Button
              variant="ghost"
              size="small"
              disabled={pending || dirty || !templates.isSuccess}
              onClick={() => setCreating(true)}
            >
              <Plus size={14} />
              新建
            </Button>
          </div>
          <p className="sw-sidebar-caption">按最近操作排序 · 不按收益排名</p>
          {items.length > 3 && (
            <input
              className="sw-sidebar-search"
              type="search"
              aria-label="搜索策略名称或假设"
              placeholder="搜索名称或研究假设"
              value={search}
              onChange={(event) => {
                setSearch(event.target.value);
                setListLimit(3);
              }}
            />
          )}
          {drafts.isError ? (
            <WorkspaceNotice title="列表读取失败" error retry={() => void drafts.refetch()}>
              {strategyError(drafts.error)}
            </WorkspaceNotice>
          ) : drafts.isPending ? (
            <WorkspaceNotice title="正在读取策略" pending>
              连接持久化服务。
            </WorkspaceNotice>
          ) : !items.length ? (
            <p className="sw-side-empty">还没有保存的策略。选择右侧模板，开始第一份研究草稿。</p>
          ) : (
            <ul className="sw-list">
              {filteredItems.slice(0, listLimit).map((item) => (
                <li key={item.id}>
                  <button
                    aria-pressed={!creating && item.id === selectedId}
                    disabled={pending || (dirty && item.id !== selectedId)}
                    onClick={() => {
                      setSelected(item.id);
                      setCreating(false);
                    }}
                  >
                    <span className="sw-list-row">
                      <strong>{item.config.name}</strong>
                      {item.id === selectedId && !creating && <Check size={14} />}
                    </span>
                    <small>
                      {algorithmName(item.config.algorithm_id)} ·{' '}
                      {item.status === 'validated' ? '已校验' : '草稿'}
                      <br />
                      修订 {item.revision} · {date(item.updated_at)}
                    </small>
                  </button>
                </li>
              ))}
            </ul>
          )}
          {items.length > 0 && !filteredItems.length && (
            <p className="sw-side-empty">没有匹配的策略，试试其他名称或清空搜索。</p>
          )}
          {filteredItems.length > listLimit && (
            <Button
              variant="link"
              size="small"
              className="sw-list-more"
              onClick={() => setListLimit(listLimit + 10)}
            >
              展开更多策略（{filteredItems.length - listLimit}）
            </Button>
          )}
          {dirty && <p className="sw-side-empty">请先保存或明确重新载入，再切换草稿。</p>}
        </aside>
        <div className="sw-main">
          {templates.isError && !templates.data ? (
            <WorkspaceNotice title="策略模板读取失败" error retry={() => void templates.refetch()}>
              {strategyError(templates.error)}
            </WorkspaceNotice>
          ) : !templates.data ? (
            <WorkspaceNotice title="正在读取登记模板" pending>
              模板来自当前服务，不回退到演示规则。
            </WorkspaceNotice>
          ) : drafts.isSuccess && (creating || !selectedId) ? (
            <TemplateChooser
              templates={templates.data.items}
              pending={pending}
              perform={perform}
              onCreated={open}
            />
          ) : (
            selectedId && (
              <SelectedDraft
                key={selectedId}
                id={selectedId}
                templates={templates.data.items}
                instruments={instruments.data?.items ?? []}
                pending={pending}
                perform={perform}
                onCreated={open}
                onDirty={setDirty}
                onLeaveGuard={onLeaveGuard}
              />
            )
          )}
        </div>
      </div>
    </div>
  );
}
