import { RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import type {
  HostJournalAction,
  HostJournalDetails,
  HostJournalRecord,
  HostJournalVersion,
} from './host-journal-api';
import { useHostJournal } from './use-host-journal';
import './host-journal.css';

const actions: Record<HostJournalAction, string> = {
  'config.observed_effective': '有效配置观察',
  'backup.create': '创建备份',
  'backup.inspect': '核验备份',
  'backup.restore': '恢复备份',
  'backup.schedule.plan': '生成备份计划',
  'backup.schedule.install': '安装备份计划',
  'backup.schedule.remove': '移除备份计划',
  'backup.schedule.run': '备份计划运行',
  'report.prepare_export': '准备回测报告导出',
  'prediction.prepare_export': '准备预测导出',
  'account.prepare_export': '准备账户账本导出',
  'comparison.prepare_export': '准备账户比较导出',
  'review_candidate.write': '写入私有工程候选文件',
  'worker.control.prepare': '准备 Worker 控制票据',
  'worker.control.stop': '核验 Worker 停止完成结果',
};
const outcomes = {
  observed_effective: '已观察有效配置',
  created: '已创建备份',
  archive_verified: '原备份包核验已确认',
  restored_verified: '恢复核验已确认',
  planned: '已生成计划',
  installed: '安装结果已确认',
  removed: '移除结果已确认',
  prepared: '服务端已准备导出正文',
  candidate_only: '私有工程候选文件已写入（仍未批准）',
  control_prepared: 'Worker 控制票据已准备',
  stop_verified: '原停止完成结果已核验',
  not_due: '尚未到期',
  disabled: '来源功能未启用',
  rejected: '操作未通过',
  unconfirmed: '业务结果尚未确认',
};
const objects = {
  api_instance: '服务实例',
  backup_archive: '备份包',
  restore: '恢复核验',
  backup_plan: '备份计划',
  backup_schedule_run: '计划运行回执',
  backtest_report: '回测报告',
  prediction_export: '预测记录',
  account_ledger: '账户账本',
  comparison_report: '账户比较报告',
  private_review_candidate: '私有工程候选文件',
  worker_control_launch: 'Worker 原控制票据',
};
const versions: Record<HostJournalVersion['kind'] | 'schedule_run_started', string> = {
  configuration_summary: '配置摘要',
  archive_manifest: '备份清单',
  restore_receipt: '恢复回执',
  schedule_safe_projection: '计划安全摘要',
  schedule_install_receipt: '计划安装回执',
  schedule_remove_receipt: '计划移除回执',
  schedule_run_started: '原运行开始回执',
  schedule_run_result: '原运行结果回执',
  backtest_report: '回测报告',
  review_candidate_receipt: '候选文件原收据',
};
const runStatuses = {
  created: '原运行回执：已生成归档',
  not_due: '原运行回执：本周期无需新增归档',
  rejected: '原运行回执：本次处理被拒绝',
  unconfirmed: '原运行回执：本次结果未确认',
};
function Version({ value }: { value: HostJournalVersion | null }) {
  return value === null ? (
    <>未记录</>
  ) : (
    <>
      {versions[value.kind]}
      <code>{value.id}</code>
      <code>{value.sha256}</code>
    </>
  );
}
const flags = {
  market_collection_enabled: '行情采集',
  fund_distributions_enabled: '基金分红',
  fund_profiles_enabled: '基金概况',
  fund_cash_sources_enabled: '基金现金来源',
  stock_profiles_enabled: '股票概况',
  stock_daily_display_enabled: '股票日线展示',
  stock_cash_evidence_enabled: '股票现金证据',
  stock_share_evidence_enabled: '股票股本证据',
  incident_monitor_enabled: '提醒监测',
  auth_enabled: '访问认证',
  database_configured: '数据库配置',
  static_serving_configured: '静态服务配置',
  backup_schedule_configured: '备份计划配置',
};
function Details({ value }: { value: HostJournalDetails | null }) {
  if (value === null) return null;
  switch (value.kind) {
    case 'worker_control_prepared':
      return (
        <>
          <p>原准备模式：{value.research_only ? '研究模式' : '完整队列模式'}。</p>
          <p>prepare 只准备私有控制票据；此操作未启动 Worker，也不证明 Worker 正在运行。</p>
          <p>模式来自原 prepare 输入，不表示队列已消费或权限已授予；读取 ready 不登记操作记录。</p>
        </>
      );
    case 'worker_control_stopped':
      return (
        <>
          <p>这是命令返回的原停止完成结果观察，不是本次对控制目录原件的重新核验。</p>
          <dl>
            <div>
              <dt>原 Worker 退出码</dt>
              <dd>{value.worker_exit_code}</dd>
            </div>
            <div>
              <dt>原 launcher 退出码</dt>
              <dd>{value.launcher_exit_code}</dd>
            </div>
          </dl>
          <p>重复 stop 可能只复核既有完成结果；不能据此推断本次新发 STOP、首次停止或取消任务。</p>
          <p>所列时间是登记器的观察采样，不是原 Worker 停止时间；本页没有启动或停止操作。</p>
        </>
      );
    case 'review_candidate_written':
      return (
        <>
          <p>仅供私有工程复核；本资料包未批准金融用途，也未授予业务衍生导出权限。</p>
          <p>这是本机候选文件写入的原结果，不是 HTTP 下载、浏览器收取或文件保存回报。</p>
          <dl>
            {(
              [
                ['read_started_at', '原读取开始时间'],
                ['read_completed_at', '原读取结束时间'],
                ['write_started_at', '原文件写入开始时间'],
                ['files_verified_at', '原文件检查采样时间'],
              ] as const
            ).map(([key, label]) => (
              <div key={key}>
                <dt>{label}</dt>
                <dd>
                  <time dateTime={value[key]}>{value[key]}</time>
                </dd>
              </div>
            ))}
          </dl>
          <p>
            原 files_verified_at 在写入收据之前采样，不是三文件最终重开完成时间；原读取时钟来自
            reader 返回值。
          </p>
          <details>
            <summary>查看三个文件的长度与摘要</summary>
            <dl>
              {(
                [
                  ['candidate', '候选正文'],
                  ['review', '复核摘要'],
                  ['receipt', '操作收据'],
                ] as const
              ).map(([key, label]) => (
                <div key={key}>
                  <dt>{label}</dt>
                  <dd>
                    {value.files[key].bytes} 字节<code>{value.files[key].sha256}</code>
                  </dd>
                </div>
              ))}
            </dl>
            <p>
              本次登记只绑定这些原文件元数据，不在页面展示私有路径、读取
              token、数据库身份或候选正文。
            </p>
          </details>
        </>
      );
    case 'schedule_run_observed':
      return (
        <>
          <dl>
            <div>
              <dt>原运行开始时间</dt>
              <dd>
                <time dateTime={value.started_at}>{value.started_at}</time>
              </dd>
            </div>
            <div>
              <dt>原运行结束时间</dt>
              <dd>
                <time dateTime={value.finished_at}>{value.finished_at}</time>
              </dd>
            </div>
            <div>
              <dt>本次运行回执中的归档</dt>
              <dd>
                {value.archive ? (
                  <>
                    <code>{value.archive.id}</code>原归档完成时间{' '}
                    <time dateTime={value.archive.completed_at}>{value.archive.completed_at}</time>
                  </>
                ) : (
                  '原运行回执未确认归档；不表示磁盘上没有归档。'
                )}
              </dd>
            </div>
          </dl>
          {value.archive && (
            <p>原运行回执记录归档目录核验（toc_only）；本次读取未重新核验归档或执行恢复。</p>
          )}
          {value.status === 'not_due' && (
            <p>本周期无需新增归档，不表示本次创建了备份或完成了采集。</p>
          )}
          {value.status === 'unconfirmed' && value.archive && (
            <p>归档记录与本次运行结果分别保留；归档存在不代表运行结果已确认。</p>
          )}
          <p>原运行回执未记录保留策略结果或移除数量，不能据此推断旧归档已移除。</p>
        </>
      );
    case 'configuration_effective':
    case 'configuration_effective_v2':
      return (
        <dl>
          {Object.entries(flags).map(([key, label]) => (
            <div key={key}>
              <dt>{label}</dt>
              <dd>
                {value.summary[key as keyof typeof flags] ? '已启用 / 已配置' : '未启用 / 未配置'}
              </dd>
            </div>
          ))}
          <div>
            <dt>数据库连接超时</dt>
            <dd>{value.summary.db_connect_timeout} 秒</dd>
          </div>
          {value.kind === 'configuration_effective_v2' && (
            <>
              <div>
                <dt>盘中监控开关</dt>
                <dd>{value.summary.intraday_monitor_enabled ? '已启用' : '未启用'}</dd>
              </div>
              <div>
                <dt>盘中来源配置摘要</dt>
                <dd>
                  {value.summary.intraday_source_fingerprint ? (
                    <code>{value.summary.intraday_source_fingerprint}</code>
                  ) : (
                    '未配置'
                  )}
                </dd>
              </div>
            </>
          )}
        </dl>
      );
    case 'backup_created':
      return (
        <p>
          归档检查：仅目录核验（toc_only）；保留策略
          {value.retention === 'confirmed'
            ? `已确认，移除 ${value.removed_count} 个旧备份`
            : '尚未确认，不能认定旧备份已移除'}
          。
        </p>
      );
    case 'backup_inspected':
      return <p>核验原备份包记录的目录检查（toc_only），不表示本次重新执行恢复。</p>;
    case 'restore_verified':
      return (
        <>
          <p>恢复目标已保留，服务未启动。</p>
          <p>
            核验 {value.verification.table_count} 张表、{value.verification.protection_count}{' '}
            项保护和 {value.verification.sequence_count} 个序列。
          </p>
          <p>
            逻辑摘要<code>{value.verification.logical_sha256}</code>
          </p>
        </>
      );
    case 'schedule_planned':
      return (
        <dl>
          <div>
            <dt>备份根标识</dt>
            <dd>
              <code>{value.safe_projection.backup_root_id}</code>
            </dd>
          </div>
          <div>
            <dt>结构版本</dt>
            <dd>{value.safe_projection.schema_revision}</dd>
          </div>
          <div>
            <dt>工作区摘要</dt>
            <dd>
              <code>{value.safe_projection.workspace_fingerprint}</code>
            </dd>
          </div>
          <div>
            <dt>配置目标摘要</dt>
            <dd>
              <code>{value.safe_projection.configured_target_fingerprint}</code>
            </dd>
          </div>
        </dl>
      );
    case 'report_prepared':
      return (
        <>
          <p>
            正文 {value.format.toUpperCase()} · {value.bytes} 字节
          </p>
          <code>{value.sha256}</code>
          <p>仅证明服务端准备了这些正文，不证明浏览器收取或文件已保存到磁盘。</p>
        </>
      );
  }
}
function RecordItem({ record }: { record: HostJournalRecord }) {
  const s = record.started,
    f = record.finished;
  return (
    <li className="host-journal-record">
      <article aria-label={`${actions[s.action]} · ${s.occurrence_id}`}>
        <strong>{actions[s.action]}</strong>
        <p>
          {f
            ? f.details?.kind === 'schedule_run_observed'
              ? runStatuses[f.details.status]
              : outcomes[f.outcome]
            : '仅观察到开始登记，业务结果尚未确认'}{' '}
          · {record.journal_status === 'recorded' ? '完成登记原件已核验' : '未核验到完成登记原件'}
        </p>
        <p>
          {s.actor.kind === 'local_program'
            ? '本机程序'
            : s.actor.kind === 'authenticated_single_user'
              ? '已认证单用户请求'
              : '未认证请求'}{' '}
          ·{' '}
          {s.actor.channel === 'cli'
            ? '命令行'
            : s.actor.channel === 'startup'
              ? '服务启动'
              : 'HTTP'}
        </p>
        <p>{f?.object ? `${objects[f.object.kind]} · ${f.object.id}` : '尚无已核验的业务对象'}</p>
        <p>
          开始观察时间 <time dateTime={s.occurred_at}>{s.occurred_at}</time>
        </p>
        <details>
          <summary>查看观察依据与结果</summary>
          <dl>
            <div>
              <dt>操作标识</dt>
              <dd>
                <code>{s.occurrence_id}</code>
              </dd>
            </div>
            <div>
              <dt>动作</dt>
              <dd>{s.action}</dd>
            </div>
            <div>
              <dt>开始登记时间</dt>
              <dd>
                <time dateTime={s.recorded_at}>{s.recorded_at}</time>
              </dd>
            </div>
            <div>
              <dt>原版本引用</dt>
              <dd>
                <Version value={s.before_version} />
              </dd>
            </div>
            <div>
              <dt>结果版本引用</dt>
              <dd>
                <Version value={f?.after_version ?? null} />
              </dd>
            </div>
            {f && (
              <>
                <div>
                  <dt>结果观察时间</dt>
                  <dd>
                    <time dateTime={f.occurred_at}>{f.occurred_at}</time>
                  </dd>
                </div>
                <div>
                  <dt>完成登记时间</dt>
                  <dd>
                    <time dateTime={f.recorded_at}>{f.recorded_at}</time>
                  </dd>
                </div>
                <div>
                  <dt>结果原因</dt>
                  <dd>{f.reason}</dd>
                </div>
              </>
            )}
            <div>
              <dt>记录摘要</dt>
              <dd>
                <code>{record.id}</code>
              </dd>
            </div>
          </dl>
          <Details value={f?.details ?? null} />
          {f?.object?.kind === 'backup_schedule_run' && (
            <p>
              原计划标识<code>{f.object.plan_id}</code>
            </p>
          )}
          {f?.object?.kind === 'backtest_report' && (
            <p>
              发布版本<code>{f.object.release_id}</code>回测任务<code>{f.object.run_id}</code>
            </p>
          )}
          {f?.object?.kind === 'prediction_export' && (
            <dl>
              <div>
                <dt>发布版本</dt>
                <dd>
                  <code>{f.object.release_id}</code>
                </dd>
              </div>
              <div>
                <dt>配置摘要</dt>
                <dd>
                  <code>{f.object.config_hash}</code>
                </dd>
              </div>
              <div>
                <dt>数据范围与预测类型</dt>
                <dd>
                  {f.object.data_mode} · {f.object.prediction_kind}
                </dd>
              </div>
              <div>
                <dt>读取上下文摘要</dt>
                <dd>
                  <code>{f.object.context_sha256}</code>
                </dd>
              </div>
              <div>
                <dt>原预测读取时点</dt>
                <dd>{f.object.as_of}</dd>
              </div>
              <div>
                <dt>评价版本</dt>
                <dd>
                  {f.object.evaluation ? (
                    <>
                      <code>{f.object.evaluation.id}</code> · {f.object.evaluation.version}
                    </>
                  ) : (
                    '未记录'
                  )}
                </dd>
              </div>
            </dl>
          )}
          {f?.object?.kind === 'account_ledger' && (
            <dl>
              <div>
                <dt>账户</dt>
                <dd>
                  <code>{f.object.account_id}</code>
                </dd>
              </div>
              <div>
                <dt>发布版本</dt>
                <dd>
                  <code>{f.object.release_id}</code>
                </dd>
              </div>
              <div>
                <dt>账本版本</dt>
                <dd>{f.object.revision} · TEST</dd>
              </div>
              <div>
                <dt>状态摘要</dt>
                <dd>
                  <code>{f.object.state_hash}</code>
                </dd>
              </div>
              <div>
                <dt>绑定摘要</dt>
                <dd>
                  <code>{f.object.binding_hash}</code>
                </dd>
              </div>
            </dl>
          )}
          {f?.object?.kind === 'comparison_report' && (
            <dl>
              <div>
                <dt>比较账户对</dt>
                <dd>
                  <code>{f.object.pair_id}</code>
                </dd>
              </div>
              <div>
                <dt>原比较范围</dt>
                <dd>
                  {f.object.data_mode} · {f.object.start_at} 至 {f.object.end_at}
                </dd>
              </div>
              <div>
                <dt>原结果已知时间</dt>
                <dd>{f.object.known_at}</dd>
              </div>
              <div>
                <dt>原结果发布时间</dt>
                <dd>{f.object.published_at}</dd>
              </div>
            </dl>
          )}
          {f?.object?.kind === 'restore' && (
            <p>
              来源备份<code>{f.object.backup_id}</code>备份根<code>{f.object.root_id}</code>
            </p>
          )}
          {f?.source_refs.map((ref) => (
            <p key={`${ref.kind}:${ref.id}`}>
              {versions[ref.kind]} · {ref.bytes} 字节<code>{ref.id}</code>
              <code>{ref.sha256}</code>
            </p>
          ))}
          <p className="host-journal-muted">
            本机文件观察与业务结果分别登记；仅有开始记录不代表操作仍在运行，也不授予重试或恢复权限。
            登记状态指本次读取对原件的核验；所列时间是记录器采样，不是事务提交或下载完成时间。
          </p>
        </details>
      </article>
    </li>
  );
}
function Reader() {
  const journal = useHostJournal(),
    page = journal.page;
  return (
    <>
      <div className="host-journal-toolbar">
        <p>按开始观察时间由新到旧，最多展示最近 20 条。没有自动刷新。</p>
        <Button
          size="small"
          variant="outline"
          aria-disabled={journal.status === 'pending' || undefined}
          onClick={() => {
            if (journal.status !== 'pending') void journal.refresh();
          }}
        >
          <RefreshCw size={14} aria-hidden="true" />
          重新读取本机记录
        </Button>
      </div>
      {journal.status === 'pending' && <p role="status">正在核验本机记录…</p>}
      {journal.status === 'error' && (
        <p role="alert">
          {journal.error === 'CAPACITY'
            ? '本机目录超过 1000 次操作的完整读取上限，当前列表未确认。请保留原件，并通过本机配置指定新的记录目录；页面不会自动清理或切换目录。'
            : journal.error === 'WITHDRAWN'
              ? '当前不可读取本机记录，已清除先前内容。'
              : '本机记录读取尚未确认，已清除先前内容；这不表示没有历史记录。'}
        </p>
      )}
      {page && (
        <p>
          本次读取时间 <time dateTime={page.checked_at}>{page.checked_at}</time>
        </p>
      )}
      {page?.state === 'disabled' && <p role="status">本机操作登记未启用，未读取本机记录目录。</p>}
      {page?.state === 'available' && (
        <>
          <p>
            已核验本机目录内 {page.member_count} 条记录，展示最近 {page.items.length} 条。
          </p>
          {page.items.length === 0 ? (
            <p>本次核验的目录暂无记录。</p>
          ) : (
            <ol className="host-journal-list">
              {page.items.map((record) => (
                <RecordItem key={record.id} record={record} />
              ))}
            </ol>
          )}
          <details>
            <summary>查看本次目录核验依据</summary>
            <dl>
              <div>
                <dt>本机目录标识</dt>
                <dd>
                  <code>{page.root_id}</code>
                </dd>
              </div>
              <div>
                <dt>完整成员摘要</dt>
                <dd>
                  <code>{page.member_hash}</code>
                </dd>
              </div>
            </dl>
            <p>服务端已核验整个有界目录，页面只展示最近 20 条；此摘要不是签名或外部审计证明。</p>
          </details>
        </>
      )}
    </>
  );
}
export function HostJournalHistory({ explicitOpen }: { explicitOpen: boolean }) {
  return (
    <section className="host-journal" aria-label="本机敏感操作记录">
      <p className="host-journal-muted">
        仅覆盖受管理的有效配置、备份、恢复、备份计划、回测/预测/账户账本/账户比较导出准备、私有工程候选文件写入及
        Worker 控制票据准备/停止完成结果观察；不代表全部系统活动，也不替代业务命令或访问记录。
      </p>
      {explicitOpen ? <Reader /> : <p>展开后才读取本机记录。</p>}
    </section>
  );
}
