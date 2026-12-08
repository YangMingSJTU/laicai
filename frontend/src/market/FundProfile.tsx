import type { ReactNode } from 'react';
import { ChevronDown, Database, LoaderCircle, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import { decimalText } from '../execution/account-format';
import { FundProfileApiError } from './fund-profile-api';
import { useFundProfile } from './use-fund-profile';
import { useFundProfileRefresh } from './use-fund-profile-refresh';
import type { FundProfileRefresh } from './fund-profile-refresh-api';
import { FUND_PROFILE_ID } from './fund-profile-api';
import { RememberedMarketDetails, useMarketDisclosure } from './market-disclosures';
import './fund-profile.css';

function percent(value: string) {
  const [whole, fraction = ''] = value.split('.');
  const digits = fraction.padEnd(2, '0');
  return `${decimalText(`${whole}${digits.slice(0, 2)}.${digits.slice(2) || '0'}`, 6, true)}%`;
}
function netAssets(value: string) {
  const [whole, fraction = ''] = value.split('.');
  const places = BigInt(whole) >= 100_000_000n ? 8 : BigInt(whole) >= 10_000n ? 4 : 0;
  const padded = whole.padStart(places + 1, '0');
  return {
    value: places
      ? decimalText(`${padded.slice(0, -places)}.${padded.slice(-places)}${fraction}`, 2)
      : decimalText(value, BigInt(whole) === 0n ? 8 : 2, BigInt(whole) === 0n),
    unit: places === 8 ? '亿元' : places === 4 ? '万元' : '元',
  };
}
const received = (value: string) =>
  new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    dateStyle: 'short',
    timeStyle: 'medium',
    hour12: false,
  }).format(new Date(value));
function message(error: unknown) {
  if (!(error instanceof FundProfileApiError)) return '资料读取未完成，请重试。';
  if (error.code === 'INVALID_RESPONSE') return '资料响应未通过核验，已撤下本区旧资料。';
  if (error.status === 403) return '资料展示权限已撤回；已收取的历史未删除，本页不再展示。';
  if (error.status === 404) return '当前品种或资料入口已不可用，已撤下本区旧资料。';
  return '资料服务暂不可用；不会使用行情或演示资料补齐。';
}
const refreshStates: Record<FundProfileRefresh['state'], string> = {
  disabled: '本接口核查配置关闭',
  not_recorded: '等待首次核查记录',
  in_progress: '正在核查官方报告',
  unconfirmed: '上次核查尚未确认结束',
  scheduled: '按计划核查报告来源',
  retry_wait: '上次核查未完成，等待重试',
  overdue: '核查计划已过期，待核对',
};
const refreshReasons = {
  PROFILE_REFRESH_IN_PROGRESS: '本次尝试尚无结束记录，不代表已经取得新报告。',
  PROFILE_REFRESH_PUBLISHED: '已取得并核验报告，保存了新的资料快照。',
  PROFILE_REFRESH_UNCHANGED: '实际核查确认来源与已存报告一致，没有改写原快照的获取时点。',
  PROFILE_SOURCE_REJECTED: '来源未通过核验；保留已存报告，不以旧模板推断新报告内容。',
  PROFILE_ACCESS_WITHDRAWN: '资料展示权限已撤回；不会以本次尝试重新开启。',
  PROFILE_REFRESH_FAILED: '本次尝试未完成，未把扫描返回或服务可达当作采集成功。',
};
function RefreshEvidence({ response }: { response: FundProfileRefresh }) {
  return (
    <div className="fund-profile-refresh-evidence">
      <h3>资料自动核查</h3>
      <dl>
        <div>
          <dt>接口采集配置</dt>
          <dd>{response.collection_enabled ? '已开启' : '已关闭'}；不是 Worker 在线证明</dd>
        </div>
        <div>
          <dt>最近尝试</dt>
          <dd>
            {response.last_attempt_at
              ? `${received(response.last_attempt_at)} · 北京时间`
              : '尚无记录'}
          </dd>
        </div>
        <div>
          <dt>最近尝试结束</dt>
          <dd>
            {response.last_finished_at
              ? `${received(response.last_finished_at)} · 北京时间`
              : '尚无结束记录'}
          </dd>
        </div>
        <div>
          <dt>最近核查成功</dt>
          <dd>
            {response.last_success_at
              ? `${received(response.last_success_at)} · 北京时间`
              : '尚无成功记录'}
          </dd>
        </div>
        <div>
          <dt>下次核查计划</dt>
          <dd>
            {response.next_attempt_at
              ? `${received(response.next_attempt_at)} · 北京时间；仅是计划`
              : '尚无计划'}
          </dd>
        </div>
        <div>
          <dt>连续未成功次数</dt>
          <dd>
            {response.consecutive_failures === 6 ? '6+' : response.consecutive_failures}
            ；本次进行中尚未计入，不是报告缺失或业务任务数量
          </dd>
        </div>
        <div>
          <dt>本次核查依据</dt>
          <dd>
            {response.reason_code ? refreshReasons[response.reason_code] : '尚无实际尝试依据'}
          </dd>
        </div>
        {response.snapshot_id && (
          <div>
            <dt>最近成功快照</dt>
            <dd>
              <code>{response.snapshot_id}</code>
            </dd>
          </div>
        )}
      </dl>
      <p>核查成功不代表报告数值为当前规模或现行费率；后台扫描返回也不等于资料采集成功。</p>
    </div>
  );
}
function FundProfileContent({ id, disabled }: { id: string; disabled: boolean }) {
  const { query, snapshot } = useFundProfile(id, disabled);
  const refreshWithdrawn =
    disabled ||
    (query.error instanceof FundProfileApiError &&
      (query.error.status === 403 ||
        query.error.status === 404 ||
        query.error.code === 'INVALID_RESPONSE'));
  const refresh = useFundProfileRefresh(id, refreshWithdrawn);
  const [expanded, setExpanded] = useMarketDisclosure('fund.profile-evidence');
  const batch = snapshot?.summary;
  const size = batch ? netAssets(batch.net_assets_cny) : null;
  return (
    <section
      className="panel detail-section real-detail fund-profile"
      id="real-profile"
      aria-label="基金资料"
    >
      <div className="section-heading">
        <div>
          <h2>基金资料</h2>
          <p className="real-section-caption">固定报告期 · 独立资料口径</p>
        </div>
        <div className="fund-profile-actions">
          <span className="badge badge-neutral">
            {batch ? '报告期末 · 未经审计' : '独立数据口径'}
          </span>
          {!disabled && (
            <Button
              variant="ghost"
              size="small"
              onClick={() => {
                void query.refetch();
                if (id === FUND_PROFILE_ID && !refreshWithdrawn) void refresh.query.refetch();
              }}
              disabled={query.isFetching || refresh.query.isFetching}
              aria-label="刷新基金资料"
            >
              <RefreshCw size={14} className={query.isFetching ? 'spin' : ''} />
              刷新
            </Button>
          )}
        </div>
      </div>
      {!refreshWithdrawn && id === FUND_PROFILE_ID && (
        <p
          className="fund-profile-refresh"
          role="status"
          data-state={refresh.response?.state ?? 'unavailable'}
        >
          <span>
            {refresh.response
              ? refreshStates[refresh.response.state]
              : refresh.query.isError || refresh.expired
                ? '核查状态待确认'
                : '正在读取核查状态'}
          </span>
          <span>
            {refresh.response?.last_success_at
              ? `最近核查成功 ${received(refresh.response.last_success_at)} · 北京时间`
              : refresh.response
                ? '尚无成功核查记录'
                : '暂不展示旧状态；不影响已核验报告阅读'}
          </span>
        </p>
      )}
      {disabled ? (
        <div className="service-notice" role="status">
          <Database size={18} />
          <div>
            <h3>基金资料展示已停用</h3>
            <p>资料能力已撤回；本页不再显示已收取的报告资料，历史未删除。</p>
          </div>
        </div>
      ) : (
        query.isError && (
          <div className="service-notice service-notice-error" role="alert">
            <Database size={18} />
            <div>
              <h3>{snapshot ? '基金资料刷新未完成' : '基金资料读取失败'}</h3>
              <p>
                {message(query.error)}
                {snapshot && ' 保留所列报告期的已核验快照，尚未确认更新。'}
              </p>
              <Button
                variant="link"
                size="small"
                onClick={() => void query.refetch()}
                disabled={query.isFetching}
              >
                <RefreshCw size={14} />
                重试此区块
              </Button>
            </div>
          </div>
        )
      )}
      {!disabled &&
        (batch && snapshot && size ? (
          <>
            <p className="fund-profile-period">
              报告期 {batch.report.period_start} — {batch.report.period_end}
              <span>公告日 {batch.report.announced_on}</span>
            </p>
            <p className="fund-profile-name">{batch.full_name}</p>
            <dl className="fund-profile-summary">
              <div>
                <dt>期末基金净资产</dt>
                <dd>
                  {size.value}
                  <small>{size.unit}</small>
                </dd>
                <p>人民币 · 截至 {snapshot.as_of}</p>
              </div>
              <div>
                <dt>报告期年费率</dt>
                <dd className="fund-profile-rates">
                  {percent(batch.management_fee_annual_rate)}
                  <small>管理费</small>
                </dd>
                <p>托管费 {percent(batch.custody_fee_annual_rate)} / 年</p>
              </div>
            </dl>
            <p className="fund-profile-boundary">{snapshot.quality.reason}</p>
            <Button
              variant="link"
              size="small"
              aria-expanded={expanded}
              aria-controls="fund-profile-evidence"
              onClick={() => setExpanded(!expanded)}
            >
              {expanded ? '收起报告资料与来源' : '展开报告资料与来源'}
              <ChevronDown size={14} className={expanded ? 'rotate' : ''} />
            </Button>
            {expanded && (
              <div className="fund-profile-evidence" id="fund-profile-evidence">
                {refresh.response && <RefreshEvidence response={refresh.response} />}
                <dl>
                  <div>
                    <dt>基金管理人</dt>
                    <dd>{batch.manager}</dd>
                  </div>
                  <div>
                    <dt>基金托管人</dt>
                    <dd>{batch.custodian}</dd>
                  </div>
                  <div>
                    <dt>业绩比较基准</dt>
                    <dd>{batch.benchmark}</dd>
                  </div>
                  <div>
                    <dt>成立 / 上市</dt>
                    <dd>
                      {batch.inception_date} / {batch.listing_date}
                    </dd>
                  </div>
                  <div>
                    <dt>报告净资产原值</dt>
                    <dd>{decimalText(batch.net_assets_cny, 8, true)} 元人民币</dd>
                  </div>
                  <div>
                    <dt>期末基金份额</dt>
                    <dd>{decimalText(batch.total_units, 8, true)} 份</dd>
                  </div>
                  <div>
                    <dt>期末份额净值</dt>
                    <dd>{decimalText(batch.unit_nav_cny, 8, true)} 元 / 份；不是实时交易价格</dd>
                  </div>
                  <div>
                    <dt>费率生效日</dt>
                    <dd>报告未提供；不能推断当前适用费率</dd>
                  </div>
                  <div>
                    <dt>报告标题</dt>
                    <dd>{batch.report.title}</dd>
                  </div>
                  <div>
                    <dt>报告实际获取</dt>
                    <dd>{received(batch.report.received_at)} · 北京时间</dd>
                  </div>
                  <div>
                    <dt>依据页码</dt>
                    <dd>PDF 第 {batch.report.evidence_pages.join('、')} 页 · 未经审计</dd>
                  </div>
                  <div>
                    <dt>公告文件</dt>
                    <dd>
                      <code>{batch.report.document_url}</code>
                    </dd>
                  </div>
                  <div>
                    <dt>文件指纹</dt>
                    <dd>
                      <code>{batch.report.document_sha256}</code>
                    </dd>
                  </div>
                  <div>
                    <dt>资料快照</dt>
                    <dd>
                      <code>{batch.snapshot_id}</code>
                    </dd>
                  </div>
                  <div>
                    <dt>来源 / 解析版本</dt>
                    <dd>
                      <code>
                        {batch.source_id} · {batch.parser_version}
                      </code>
                    </dd>
                  </div>
                </dl>
                <p>资料仅供报告阅读，不证明完整公司行动覆盖，不改变策略、模拟账户或交易许可。</p>
                <a
                  href="https://www.sse.com.cn"
                  target="_blank"
                  rel="noopener noreferrer"
                  referrerPolicy="no-referrer"
                >
                  上海证券交易所
                </a>
              </div>
            )}
          </>
        ) : query.isPending ? (
          <div className="service-notice" role="status">
            <LoaderCircle size={18} className="spin" />
            <div>
              <h3>正在读取基金资料</h3>
              <p>资料与行情独立核验，不使用示例记录补齐。</p>
            </div>
          </div>
        ) : (
          !query.isError && (
            <div className="service-notice" role="status">
              <Database size={18} />
              <div>
                <h3>基金资料尚未接入</h3>
                <p>{query.data?.quality.reason ?? '尚未取得可核验的基金报告资料。'}</p>
                <p>基金规模、管理费率和持仓资料暂未提供。</p>
              </div>
            </div>
          )
        ))}
      {!disabled && !batch && refresh.response && (
        <RememberedMarketDetails
          disclosureKey="fund.profile-refresh-evidence"
          className="fund-profile-evidence fund-profile-refresh-only"
        >
          <summary>展开核查记录与计划</summary>
          <RefreshEvidence response={refresh.response} />
        </RememberedMarketDetails>
      )}
    </section>
  );
}
export function FundProfile({ id, disabled = false }: { id: string; disabled?: boolean }) {
  return <FundProfileContent key={id} id={id} disabled={disabled} />;
}

export function ReportedFundAssets({
  id,
  disabled = false,
  fallback,
}: {
  id: string;
  disabled?: boolean;
  fallback: ReactNode;
}) {
  const { snapshot, query } = useFundProfile(id, disabled);
  if (!snapshot) return fallback;
  const size = netAssets(snapshot.summary.net_assets_cny);
  return (
    <div className="fund-profile-quote-stat">
      <dt>期末基金净资产</dt>
      <dd>
        {size.value}
        <small>{size.unit}</small>
      </dd>
      <p>截至 {snapshot.as_of} · 报告期末</p>
      {query.isError && <p className="fund-profile-quote-stale">资料刷新未完成</p>}
    </div>
  );
}
