import { useEffect, useRef, useState } from 'react';
import { Button } from '../components/ui/button';
import { EXPECTED_API_SCHEMA, getApiRuntime, type ApiRuntime } from './api-runtime';
import './api-runtime.css';

type Reading =
  | { state: 'idle' | 'pending' | 'unavailable'; value: null }
  | { state: 'received'; value: ApiRuntime };

export function ApiRuntimeStatus() {
  const [reading, setReading] = useState<Reading>({ state: 'idle', value: null });
  const request = useRef<AbortController | null>(null);
  useEffect(
    () => () => {
      request.current?.abort();
      request.current = null;
    },
    [],
  );

  async function check() {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setReading({ state: 'pending', value: null });
    try {
      const value = await getApiRuntime(controller.signal);
      if (request.current === controller && !controller.signal.aborted)
        setReading({ state: 'received', value });
    } catch {
      if (request.current === controller && !controller.signal.aborted)
        setReading({ state: 'unavailable', value: null });
    } finally {
      if (request.current === controller) request.current = null;
    }
  }

  const value = reading.value;
  const outcome = value
    ? value.schema_revision === EXPECTED_API_SCHEMA
      ? 'matching'
      : 'mismatch'
    : 'unchecked';
  const label =
    outcome === 'matching'
      ? 'API结构版本一致'
      : outcome === 'mismatch'
        ? 'API结构版本不一致'
        : '尚未核对';

  return (
    <section className="api-runtime-status" aria-label="API连接诊断">
      <div className="api-runtime-summary">
        <div className="api-runtime-caption">
          <strong>API连接版本</strong>
          <span className={`api-runtime-label api-runtime-${outcome}`} role="status">
            {label}
          </span>
        </div>
        <Button
          variant="outline"
          size="small"
          disabled={reading.state === 'pending'}
          onClick={() => void check()}
        >
          核对API版本
        </Button>
      </div>
      <p className="api-runtime-hint">
        {reading.state === 'pending'
          ? '正在获取API进程依据，旧结果已撤下。'
          : reading.state === 'unavailable'
            ? '未取得符合协议的API进程依据；可再次核对，不会改用健康检查替代。'
            : value
              ? '仅比较本页面预期的结构版本与本次API返回值，不代表整体服务健康。'
              : '点击后才读取当前连接的API，不切换数据模式或权限。'}
      </p>
      {value && (
        <details className="api-runtime-evidence">
          <summary>查看API进程依据</summary>
          <dl>
            <div>
              <dt>页面预期结构</dt>
              <dd>
                <code>{EXPECTED_API_SCHEMA}</code>
              </dd>
            </div>
            <div>
              <dt>API声明结构</dt>
              <dd>
                <code>{value.schema_revision}</code>
              </dd>
            </div>
            <div>
              <dt>API启动时点 · UTC</dt>
              <dd>
                <time dateTime={value.started_at}>{value.started_at}</time>
              </dd>
            </div>
            <div>
              <dt>API进程实例</dt>
              <dd>
                <code>{value.api_instance_id}</code>
              </dd>
            </div>
            <div>
              <dt>启动源文件指纹</dt>
              <dd>
                <code>{value.source_fingerprint}</code>
              </dd>
            </div>
            <div>
              <dt>配置目标指纹</dt>
              <dd>
                <code>{value.database_target_fingerprint}</code>
              </dd>
            </div>
            <div>
              <dt>启动访问策略指纹</dt>
              <dd>
                <code>{value.access_policy_fingerprint}</code>
              </dd>
            </div>
          </dl>
        </details>
      )}
      <p className="api-runtime-boundary">
        源文件、配置目标和访问策略由启动脚本比较；这里只比较结构版本，不证明实际数据库身份、Worker版本、登录状态或权限。
      </p>
    </section>
  );
}
