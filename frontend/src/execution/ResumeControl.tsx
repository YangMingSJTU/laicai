import { useEffect, useRef, useState } from 'react';
import { Button } from '../components/ui/button';
import {
  accountError,
  getResumeCheck,
  type AccountDetail,
  type AccountScope,
  type ResumeCheck,
} from './accounts-api';

const stamp = (value: string) =>
  `${new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'UTC',
    dateStyle: 'short',
    timeStyle: 'medium',
    hour12: false,
  }).format(new Date(value))} UTC`;

// This short-lived component is keyed by scope/account/revision/read generation.
// Checks never enter the shared account cache and never authorize another write.
export function ResumeControl({
  account,
  scope,
  onResume,
}: {
  account: AccountDetail;
  scope: AccountScope;
  onResume: (checkId: string) => void;
}) {
  const activating = account.desired_state === 'created';
  const verb = activating ? '启用' : '恢复';
  const [result, setResult] = useState<{
    report: ResumeCheck;
    expiresAt: number;
  } | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [expired, setExpired] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  useEffect(() => {
    if (!result || result.report.status !== 'ready') return;
    const timer = window.setTimeout(
      () => {
        setExpired(true);
        setConfirming(false);
      },
      Math.max(0, Math.min(2_147_483_647, result.expiresAt - performance.now())),
    );
    return () => window.clearTimeout(timer);
  }, [result]);
  async function check() {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    const startedAt = performance.now();
    setResult(null);
    setError(null);
    setExpired(false);
    setConfirming(false);
    setLoading(true);
    try {
      const report = await getResumeCheck(account, scope, controller.signal);
      if (controller.signal.aborted) return;
      // The response validator requires the current server-side expiry contract.
      const validUntil = report.valid_until;
      const lifetime = validUntil ? Date.parse(validUntil) - Date.parse(report.checked_at) : 0;
      const expiresAt = startedAt + lifetime;
      setExpired(report.status === 'ready' && performance.now() >= expiresAt);
      setResult({ report, expiresAt });
    } catch (failure) {
      if (!controller.signal.aborted) setError(failure);
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }
  const report = result?.report;
  const fresh = () =>
    result !== null &&
    report?.status === 'ready' &&
    !expired &&
    performance.now() < result.expiresAt;
  return (
    <div className="sa-resume">
      <div className="sa-row">
        <p className="sa-muted">
          {activating
            ? '实验尚未启用；先核验当前条件，再明确登记后续合法机会，不补造历史订单。'
            : '恢复前重新核验当前条件；不会补单或立即下单。'}
        </p>
        <Button variant="outline" disabled={loading} onClick={() => void check()}>
          {loading
            ? `正在核验${verb}条件…`
            : result || error
              ? `重新检查${verb}条件`
              : `检查${verb}条件`}
        </Button>
      </div>
      {loading && (
        <p className="sa-muted" role="status">
          正在核验账户版本、数据资格与下一次决策窗口…
        </p>
      )}
      {error !== null && (
        <div className="sa-notice sa-error" role="alert">
          {accountError(error)}
        </div>
      )}
      {report?.status === 'blocked' && (
        <div className="sa-notice" role="status">
          <strong>暂不能{verb}运行</strong>
          <ul>
            {report.reasons.map((reason, index) => (
              <li key={`${reason.category}:${reason.code}:${index}`}>
                {reason.message}
                <span className="sa-reason-code">{reason.code}</span>
              </li>
            ))}
          </ul>
          <p>解决阻断条件后重新检查；本次没有改变账户。</p>
        </div>
      )}
      {report?.status === 'ready' && result && (
        <div className="sa-resume-result">
          {expired ? (
            <p className="sa-warning" role="status">
              {verb}检查已过期，请重新检查后再确认。
            </p>
          ) : (
            <>
              <p className="sa-success" role="status">
                本次{verb}条件已通过，尚未{verb}运行。
              </p>
              <dl className="sa-details">
                <div>
                  <dt>首次决策收盘</dt>
                  <dd>{stamp(report.first_decision!.closes_at)}</dd>
                </div>
                <div>
                  <dt>后台决策窗口</dt>
                  <dd>
                    {stamp(report.first_decision!.window_start)} —{' '}
                    {stamp(report.first_decision!.window_end)}
                  </dd>
                </div>
                <div>
                  <dt>对应执行开盘</dt>
                  <dd>{stamp(report.first_decision!.opens_at)}</dd>
                </div>
                <div>
                  <dt>本次检查有效至</dt>
                  <dd>{stamp(report.valid_until!)}</dd>
                </div>
              </dl>
              {!confirming ? (
                <Button
                  onClick={() => {
                    if (fresh()) setConfirming(true);
                    else setExpired(true);
                  }}
                >
                  继续{verb}
                </Button>
              ) : (
                <div className="sa-confirm" role="group" aria-label={`确认${verb}运行`}>
                  <strong>确认{verb}账户的后续决策？</strong>
                  <p>
                    {activating
                      ? '启用会登记策略账户的后续决策窗口，策略不立即下单；独立基准按本次已确认方案提交首笔模拟订单，尚不代表成交。'
                      : '恢复只登记后续决策窗口，不立即下单，不改变现金、持仓或旧订单。'}
                    后台仍需按时取得正式输入并通过校验；“期望运行”不代表后台已在线。
                  </p>
                  <div className="sa-actions">
                    <Button
                      onClick={() => {
                        if (!fresh()) {
                          setExpired(true);
                          setConfirming(false);
                          return;
                        }
                        setConfirming(false);
                        setResult(null);
                        onResume(report.check_id!);
                      }}
                    >
                      确认{verb}运行
                    </Button>
                    <Button variant="outline" onClick={() => setConfirming(false)}>
                      暂不{verb}
                    </Button>
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}
