import type { LocalAiAnalysis, LocalAiEvidence } from './contract';
import { useLocalAi } from './use-local-ai';
import './local-ai.css';

const stamp = (value: string) =>
  new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false });
function Analysis({ value }: { value: LocalAiAnalysis }) {
  return (
    <article className="local-ai-result">
      <h4>历史辅助解释 · 原证据快照</h4>
      <p>
        证据截至 {stamp(value.evidence.as_of)} · 模型 {value.model.name}
      </p>
      <p>
        生成于 {stamp(value.created_at)} · 规则 {value.rule_version}
      </p>
      <p>不代表当前买卖信号。行情与条件变化后，应按新证据重新分析。</p>
      <div className="local-ai-text">{value.text}</div>
    </article>
  );
}

export function LocalAiPanel({ evidence }: { evidence: LocalAiEvidence | null }) {
  const ai = useLocalAi(evidence);
  return (
    <section className="local-ai-panel" aria-labelledby="local-ai-title">
      <div className="local-ai-heading">
        <div>
          <h3 id="local-ai-title">用本机模型解释证据</h3>
          <p>可选功能。点击后才连接本机 Ollama，结果保存在当前浏览器，不同步给其他访客。</p>
        </div>
        <span className="local-ai-badge">免登录 · 本地可选</span>
      </div>
      <div className="local-ai-controls">
        <label>
          本机接口
          <select value={ai.origin} onChange={(event) => ai.changeOrigin(event.target.value)}>
            <option value="http://127.0.0.1:11434">11434 · 默认 Ollama</option>
            <option value="http://127.0.0.1:11435">11435 · 临时验证实例</option>
          </select>
        </label>
        <button
          className="local-ai-button"
          type="button"
          disabled={!!ai.busy}
          onClick={() => void ai.connect()}
        >
          {ai.busy === 'connect' ? '正在连接…' : '连接本机 Ollama'}
        </button>
        <label>
          本地模型
          <select
            value={ai.modelName}
            disabled={!ai.models.length || !!ai.busy}
            onChange={(event) => ai.changeModel(event.target.value)}
          >
            {!ai.models.length && <option value="">连接后选择模型</option>}
            {ai.models.map((model) => (
              <option key={model.name + model.digest} value={model.name}>
                {model.name}
              </option>
            ))}
          </select>
        </label>
        <button
          className="local-ai-button local-ai-primary"
          type="button"
          disabled={!ai.evidenceReady || !ai.modelName || !!ai.busy || ai.saving}
          onClick={() => void ai.analyse()}
        >
          {ai.busy === 'analyse' ? '正在解释…' : '解释这份推荐证据'}
        </button>
        {ai.busy && (
          <button className="local-ai-button" type="button" onClick={ai.cancel}>
            取消本页等待
          </button>
        )}
      </div>
      <div className="local-ai-note">
        {ai.connected && (
          <p role="status">
            已连接，找到 {ai.models.length} 个本地模型。
            {ai.models.length === 0 ? '请先在 Ollama 中准备本地模型，再重新连接。' : ''}
          </p>
        )}
        {!ai.evidenceReady && <p>尚无可解释的结构化推荐证据；可以先连接模型，补齐证据后再分析。</p>}
        <p>目标地址 {ai.origin}。手机的本机地址指手机本身。浏览器可能要求允许本地网络访问。</p>
        <p>
          当前网页来源：<code>{globalThis.location?.origin ?? '当前页面来源'}</code>。
        </p>
        <p>
          若连接被拒，请在自己的 Ollama
          配置中允许此网页的精确来源并重启服务；本页不会代改配置。请求仅发往本机接口，运行方式仍以
          Ollama 配置为准。
        </p>
      </div>
      {ai.error && (
        <p role="alert" className="local-ai-error">
          {ai.error}
        </p>
      )}
      {ai.cacheError && (
        <p role="status" className="local-ai-error">
          {ai.cacheError}
        </p>
      )}
      {ai.result && <Analysis value={ai.result} />}
      <details className="local-ai-history">
        <summary>本机 AI 历史（{ai.history.length}）</summary>
        <p>最多保存 20 份。仅为历史快照，不延长原行情或候选的有效期；清理浏览器数据后可能丢失。</p>
        <button
          className="local-ai-button"
          type="button"
          disabled={ai.saving}
          onClick={() => void ai.clearHistory()}
        >
          清除 AI 历史（保留收藏）
        </button>
        {ai.history.map((item) => (
          <details key={item.id}>
            <summary>
              {stamp(item.evidence.as_of)} · {item.model.name}
            </summary>
            <Analysis value={item} />
          </details>
        ))}
      </details>
    </section>
  );
}
