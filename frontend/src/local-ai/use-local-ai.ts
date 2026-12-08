import { useEffect, useState, useRef } from 'react';
import {
  canonical,
  makeAnalysis,
  validEvidence,
  type LocalAiEvidence,
  type LocalAiAnalysis,
  type LocalModel,
} from './contract';
import { explainEvidence, listLocalModels, localAiErrorMessage, OLLAMA_ORIGIN } from './client';
import { listAnalyses, saveAnalysis, clearLocalAiData, localStorageErrorMessage } from './storage';

export function useLocalAi(evidence: LocalAiEvidence | null) {
  const [origin, setOrigin] = useState(OLLAMA_ORIGIN);
  const [connection, setConnection] = useState<{ origin: string; models: LocalModel[] } | null>(
    null,
  );
  const [modelName, setModelName] = useState('');
  const [operation, setOperation] = useState<{ key: string; kind: 'connect' | 'analyse' } | null>(
    null,
  );
  const [error, setError] = useState('');
  const [cacheError, setCacheError] = useState('');
  const [history, setHistory] = useState<LocalAiAnalysis[]>([]);
  const [result, setResult] = useState<LocalAiAnalysis | null>(null);
  const [storageOperations, setStorageOperations] = useState(0);
  const owner = useRef(0);
  const controller = useRef<AbortController | null>(null);
  const activeKey = useRef<string | null>(null);
  const evidenceKey = validEvidence(evidence) ? canonical(evidence) : '';
  const key = origin + '\0' + evidenceKey;
  useEffect(
    () => () => {
      if (activeKey.current === key) {
        owner.current += 1;
        controller.current?.abort();
        activeKey.current = null;
      }
    },
    [key],
  );
  useEffect(() => {
    let active = true;
    void listAnalyses()
      .then((rows) => {
        if (active) setHistory(rows);
      })
      .catch((reason) => {
        if (active) setCacheError(localStorageErrorMessage(reason));
      });
    return () => {
      active = false;
    };
  }, []);
  const models = connection?.origin === origin ? connection.models : [];
  const model = models.find((item) => item.name === modelName) ?? null;
  const busy = operation?.key === key ? operation.kind : null;
  function cancel() {
    owner.current += 1;
    controller.current?.abort();
    controller.current = null;
    activeKey.current = null;
    setOperation(null);
    setError('已取消本页等待。');
  }
  function changeOrigin(next: string) {
    if (![OLLAMA_ORIGIN, 'http://127.0.0.1:11435'].includes(next)) return;
    cancel();
    setOrigin(next);
    setConnection(null);
    setModelName('');
    setError('');
  }
  function changeModel(next: string) {
    cancel();
    setModelName(next);
    setError('');
  }
  function begin(kind: 'connect' | 'analyse') {
    owner.current += 1;
    controller.current?.abort();
    const signal = new AbortController();
    controller.current = signal;
    activeKey.current = key;
    setError('');
    setOperation({ key, kind });
    return { id: owner.current, signal: signal.signal };
  }
  async function connect() {
    const current = begin('connect');
    try {
      const next = await listLocalModels(current.signal, origin);
      if (owner.current !== current.id) return;
      setConnection({ origin, models: next });
      setModelName(next[0]?.name ?? '');
    } catch (reason) {
      if (owner.current === current.id) {
        setConnection(null);
        setModelName('');
        setError(localAiErrorMessage(reason));
      }
    } finally {
      if (owner.current === current.id) setOperation(null);
    }
  }
  async function analyse() {
    if (!evidenceKey || !model) return;
    const input = JSON.parse(evidenceKey) as LocalAiEvidence;
    const chosen = { ...model };
    const current = begin('analyse');
    try {
      const response = await explainEvidence(input, chosen, current.signal, origin);
      if (owner.current !== current.id) return;
      const next = await makeAnalysis(input, chosen, response);
      if (owner.current !== current.id) return;
      setResult(next);
      setStorageOperations((count) => count + 1);
      try {
        await saveAnalysis(next);
        if (owner.current === current.id) {
          setHistory(await listAnalyses());
          setCacheError('');
        }
      } catch (reason) {
        if (owner.current === current.id)
          setCacheError('本次解释已完成，但本地保存未确认。' + localStorageErrorMessage(reason));
      } finally {
        setStorageOperations((count) => count - 1);
      }
    } catch (reason) {
      if (owner.current === current.id) setError(localAiErrorMessage(reason));
    } finally {
      if (owner.current === current.id) setOperation(null);
    }
  }
  async function clearHistory() {
    cancel();
    setError('');
    setStorageOperations((count) => count + 1);
    try {
      await clearLocalAiData('analyses');
      setHistory([]);
      setResult(null);
      setCacheError('');
    } catch (reason) {
      setCacheError(localStorageErrorMessage(reason));
    } finally {
      setStorageOperations((count) => count - 1);
    }
  }
  return {
    origin,
    changeOrigin,
    models,
    modelName,
    changeModel,
    busy,
    error,
    cacheError,
    history,
    result,
    saving: storageOperations > 0,
    connect,
    analyse,
    cancel,
    clearHistory,
    evidenceReady: evidenceKey !== '',
    connected: connection?.origin === origin,
  };
}
