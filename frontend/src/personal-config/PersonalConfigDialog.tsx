import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { Download, Upload, X } from 'lucide-react';
import { publicThemeStore } from '../public-monitor/theme-store';
import {
  runtimeNames,
  readRuntimePreference,
  setRuntimePreference,
  type RuntimeId,
} from '../ai-connection/provider-preference';
import {
  favoritesRevision,
  importFavorites,
  listFavorites,
  LocalStorageError,
  type FavoriteImportMode,
} from '../local-ai/storage';
import {
  configErrorMessage,
  readPersonalConfigFile,
  serializePersonalConfig,
  type PersonalConfig,
  type ThemePreference,
} from './contract';
import './personal-config.css';

type Preview = {
  config: PersonalConfig;
  revision: string;
  currentCount: number;
  added: number;
  duplicates: number;
  fileName: string;
};
const themeName: Record<ThemePreference, string> = {
  system: '跟随系统',
  light: '浅色',
  dark: '深色',
};

export function PersonalConfigDialog({
  trigger,
  onClose,
}: {
  trigger: HTMLButtonElement;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const themeStore = publicThemeStore();
  const preference = useSyncExternalStore(themeStore.subscribe, themeStore.preferenceSnapshot);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [mode, setMode] = useState<FavoriteImportMode>('merge');
  const [replaceConfirmed, setReplaceConfirmed] = useState(false);
  const [applyTheme, setApplyTheme] = useState(true);
  const [applyRuntime, setApplyRuntime] = useState(true);
  const [reading, setReading] = useState(false);
  const [writing, setWriting] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [themeRetry, setThemeRetry] = useState<ThemePreference | null>(null);
  const [runtimeRetry, setRuntimeRetry] = useState<RuntimeId | null>(null);
  const hasRetry = themeRetry !== null || runtimeRetry !== null;
  const generation = useRef(0);
  useEffect(() => {
    const element = dialog.current!;
    const lifetime = generation;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    element.showModal();
    return () => {
      lifetime.current++;
      element.close();
      document.body.style.overflow = previousOverflow;
      if (trigger.isConnected) trigger.focus({ preventScroll: true });
    };
  }, [trigger]);
  const close = () => {
    if (!writing) onClose();
  };

  function changeTheme(value: ThemePreference) {
    setError('');
    try {
      themeStore.setPreference(value, { requirePersistence: true });
    } catch {
      setError('主题未能保存，当前偏好保持不变。请检查浏览器存储权限。');
    }
  }
  async function exportConfig() {
    const id = ++generation.current;
    setReading(true);
    setError('');
    setNotice('');
    setPreview(null);
    try {
      const rows = await listFavorites();
      if (id !== generation.current) return;
      const now = new Date();
      const source = serializePersonalConfig(
        themeStore.preferenceSnapshot(),
        rows,
        now,
        readRuntimePreference(),
      );
      const url = URL.createObjectURL(
        new Blob([source], { type: 'application/json;charset=utf-8' }),
      );
      const link = document.createElement('a');
      link.href = url;
      link.download = `laicai-personal-config-${now.toISOString().slice(0, 10)}.json`;
      try {
        document.body.append(link);
        link.click();
      } finally {
        link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 30_000);
      }
      setNotice('配置文件已生成，请确认浏览器已完成下载。');
    } catch {
      if (id === generation.current) setError('配置导出未完成，请检查浏览器本地存储和下载权限。');
    } finally {
      if (id === generation.current) setReading(false);
    }
  }
  async function choose(file?: File) {
    const id = ++generation.current;
    setPreview(null);
    setReplaceConfirmed(false);
    setMode('merge');
    setApplyTheme(true);
    setApplyRuntime(true);
    setError('');
    setNotice('');
    if (!file) {
      setReading(false);
      return;
    }
    setReading(true);
    try {
      const config = await readPersonalConfigFile(file);
      const current = await listFavorites();
      if (id !== generation.current) return;
      const ids = new Set(current.map((row) => row.instrument_id));
      const duplicates = config.watchlist.filter((row) => ids.has(row.instrument_id)).length;
      setPreview({
        config,
        revision: favoritesRevision(current),
        currentCount: current.length,
        added: config.watchlist.length - duplicates,
        duplicates,
        fileName: file.name.slice(0, 180),
      });
    } catch (reason) {
      if (id === generation.current)
        setError(
          reason instanceof LocalStorageError
            ? '无法核对当前观察列表，尚未导入。请检查本地存储后重试。'
            : configErrorMessage(reason),
        );
    } finally {
      if (id === generation.current) setReading(false);
    }
  }
  async function confirmImport() {
    if (!preview || writing || reading || (mode === 'replace' && !replaceConfirmed)) return;
    const original = preview;
    const requestedMode = mode;
    const requestedTheme = applyTheme ? original.config.appearance.theme : null;
    const requestedRuntime = applyRuntime ? (original.config.ai?.runtime ?? null) : null;
    const id = ++generation.current;
    setWriting(true);
    setError('');
    setNotice('');
    try {
      await importFavorites(original.config.watchlist, requestedMode, original.revision);
      if (id !== generation.current) return;
      // The IDB transaction is committed. Do not retry the whole import if localStorage is unavailable.
      setPreview(null);
      let themeFailed = false,
        runtimeFailed = false;
      if (requestedTheme !== null) {
        try {
          themeStore.setPreference(requestedTheme, { requirePersistence: true });
        } catch {
          setThemeRetry(requestedTheme);
          themeFailed = true;
        }
      }
      if (requestedRuntime !== null) {
        try {
          setRuntimePreference(requestedRuntime);
        } catch {
          setRuntimeRetry(requestedRuntime);
          runtimeFailed = true;
        }
      }
      setNotice(
        themeFailed || runtimeFailed
          ? `观察列表已导入，${themeFailed ? '主题' : ''}${themeFailed && runtimeFailed ? '和 ' : ''}${runtimeFailed ? 'AI 工具偏好' : ''}保存未确认。可单独重试，无需再次导入列表。`
          : '个人配置已导入',
      );
    } catch (reason) {
      if (id !== generation.current) return;
      if (reason instanceof LocalStorageError && reason.code === 'conflict') {
        setPreview(null);
        setError('观察列表已在其他操作中变化，请重新选择文件并核对预览。尚未应用导入配置。');
      } else
        setError(
          reason instanceof LocalStorageError && reason.code === 'full'
            ? '合并后将超过 100 个观察标的，请整理列表或明确选择替换。'
            : '观察列表保存未确认，请重新读取并核对后再操作；主题未修改。',
        );
    } finally {
      if (id === generation.current) setWriting(false);
    }
  }
  function retryTheme() {
    let failed = false;
    if (themeRetry !== null) {
      try {
        themeStore.setPreference(themeRetry, { requirePersistence: true });
        setThemeRetry(null);
      } catch {
        failed = true;
      }
    }
    if (runtimeRetry !== null) {
      try {
        setRuntimePreference(runtimeRetry);
        setRuntimeRetry(null);
      } catch {
        failed = true;
      }
    }
    setNotice(failed ? '观察列表已导入，部分偏好仍未能保存。可稍后单独重试。' : '个人配置已导入');
  }
  return (
    <dialog
      ref={dialog}
      className="personal-config-dialog"
      aria-labelledby="personal-config-title"
      onCancel={(event) => {
        event.preventDefault();
        close();
      }}
    >
      <header className="personal-config-header">
        <div>
          <span>仅保存在当前浏览器</span>
          <h2 id="personal-config-title">个人配置</h2>
        </div>
        <button type="button" aria-label="关闭个人配置" onClick={close} disabled={writing}>
          <X size={20} />
        </button>
      </header>
      <div className="personal-config-body">
        <section aria-labelledby="personal-appearance-title">
          <h3 id="personal-appearance-title">外观</h3>
          <label className="personal-config-theme">
            外观主题
            <select
              value={preference}
              disabled={writing || hasRetry}
              onChange={(event) => changeTheme(event.target.value as ThemePreference)}
            >
              <option value="system">跟随系统</option>
              <option value="light">浅色</option>
              <option value="dark">深色</option>
            </select>
          </label>
        </section>
        <section aria-labelledby="personal-transfer-title">
          <h3 id="personal-transfer-title">备份与迁移</h3>
          <p>
            一份可读的 JSON 文件，包含主题、我的观察列表和 AI
            工具偏好。换电脑或浏览器后导入即可恢复。
          </p>
          <div className="personal-config-transfer">
            <button
              type="button"
              onClick={() => void exportConfig()}
              disabled={reading || writing || hasRetry}
            >
              <Download size={16} aria-hidden="true" />
              导出配置
            </button>
            <label className="personal-config-file">
              <Upload size={16} aria-hidden="true" />
              选择配置文件
              <input
                type="file"
                accept=".json,application/json"
                disabled={writing || hasRetry}
                onChange={(event) => {
                  void choose(event.target.files?.[0]);
                  event.target.value = '';
                }}
              />
            </label>
          </div>
          <p className="personal-config-muted">
            JSON v2（兼容导入 v1）· 最多 100 个观察标的 · 文件上限 128
            KiB。文件只在当前浏览器读取，不上传服务器。
          </p>
          {reading && <p role="status">正在读取本地配置…</p>}
          {preview && (
            <div className="personal-config-preview">
              <h4>导入预览</h4>
              <p className="personal-config-filename">{preview.fileName}</p>
              <p>
                文件包含 {preview.config.watchlist.length} 个观察标的，当前有 {preview.currentCount}{' '}
                个。
              </p>
              <p>
                合并将新增 {preview.added} 个；{preview.duplicates}{' '}
                个重复标的保留当前名称和加入时间。
              </p>
              <details>
                <summary>查看文件中的观察列表</summary>
                {preview.config.watchlist.length ? (
                  <ul>
                    {preview.config.watchlist.map((row) => (
                      <li key={row.instrument_id}>
                        {row.name}
                        <span>{row.instrument_id}</span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p>文件中的观察列表为空。</p>
                )}
              </details>
              <fieldset disabled={writing}>
                <legend>导入方式</legend>
                <label>
                  <input
                    type="radio"
                    name="personal-import-mode"
                    checked={mode === 'merge'}
                    onChange={() => {
                      setMode('merge');
                      setReplaceConfirmed(false);
                    }}
                  />
                  合并观察列表（推荐）
                </label>
                <label>
                  <input
                    type="radio"
                    name="personal-import-mode"
                    checked={mode === 'replace'}
                    onChange={() => setMode('replace')}
                  />
                  替换观察列表
                </label>
                {mode === 'replace' && (
                  <label className="personal-config-replace">
                    <input
                      type="checkbox"
                      checked={replaceConfirmed}
                      onChange={(event) => setReplaceConfirmed(event.target.checked)}
                    />
                    我确认用文件中的 {preview.config.watchlist.length} 个标的替换当前观察列表
                    {preview.config.watchlist.length === 0 ? '（将清空列表）' : ''}
                  </label>
                )}
                <label>
                  <input
                    type="checkbox"
                    checked={applyTheme}
                    onChange={(event) => setApplyTheme(event.target.checked)}
                  />
                  同时应用文件主题：{themeName[preview.config.appearance.theme]}
                </label>
                {preview.config.ai && (
                  <label>
                    <input
                      type="checkbox"
                      checked={applyRuntime}
                      onChange={(event) => setApplyRuntime(event.target.checked)}
                    />
                    同时应用 AI 工具偏好：{runtimeNames[preview.config.ai.runtime]}
                  </label>
                )}
              </fieldset>
              <button
                className="personal-config-primary"
                type="button"
                disabled={writing || (mode === 'replace' && !replaceConfirmed)}
                onClick={() => void confirmImport()}
              >
                {writing ? '正在保存…' : '确认导入'}
              </button>
            </div>
          )}
          {notice && (
            <p role="status" className="personal-config-notice">
              {notice}
            </p>
          )}
          {hasRetry && (
            <div className="personal-config-transfer">
              <button type="button" onClick={retryTheme}>
                {runtimeRetry === null ? '重试保存主题' : '重试保存偏好'}
              </button>
              <button
                type="button"
                onClick={() => {
                  setThemeRetry(null);
                  setRuntimeRetry(null);
                  setNotice('观察列表已导入，保留当前偏好。');
                }}
              >
                保留当前偏好
              </button>
            </div>
          )}
          {error && (
            <p role="alert" className="personal-config-error">
              {error}
            </p>
          )}
        </section>
        <p className="personal-config-boundary">
          配置文件不包含行情、推荐、AI 分析缓存、配对授权或模型密钥。Codex／cc-switch
          的模型配置仍由原工具管理；换机后重新配对 AI
          连接。本机采集规则和浏览器通知权限也不会随文件迁移。
        </p>
      </div>
    </dialog>
  );
}
