import { useEffect, useState } from 'react';
import { validatedPublicMonitorConfig, type PublicMonitorConfig } from '../public-monitor/config';
import { parseOpportunities, parseOpportunityHistory, type Opportunities } from './contract';

export type OpportunitiesReadErrorCode =
  | 'OPPORTUNITIES_NETWORK'
  | 'OPPORTUNITIES_TIMEOUT'
  | 'OPPORTUNITIES_HTTP'
  | 'OPPORTUNITIES_REJECTED';

class PublicReadError extends Error {
  readonly code: OpportunitiesReadErrorCode;
  readonly status?: number;

  constructor(code: OpportunitiesReadErrorCode, message = code as string, status?: number) {
    super(message);
    this.code = code;
    this.status = status;
  }
}

function rejected(message = 'OPPORTUNITIES_INVALID'): never {
  throw new PublicReadError('OPPORTUNITIES_REJECTED', message);
}

function retryDelay(signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    const cancel = () => {
      clearTimeout(timer);
      signal.removeEventListener('abort', cancel);
      reject(new DOMException('Cancelled', 'AbortError'));
    };
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', cancel);
      resolve();
    }, 250);
    signal.addEventListener('abort', cancel, { once: true });
    if (signal.aborted) cancel();
  });
}

export async function readPublic(config: PublicMonitorConfig, path: string, signal: AbortSignal) {
  let endpoint: string;
  try {
    endpoint = `${validatedPublicMonitorConfig(config).public_api_origin}${path}`;
  } catch {
    return rejected('PUBLIC_MONITOR_CONFIG_INVALID');
  }
  let response: Response;
  try {
    response = await fetch(endpoint, {
      method: 'GET',
      credentials: 'omit',
      mode: 'cors',
      cache: 'no-store',
      redirect: 'error',
      referrerPolicy: 'no-referrer',
      headers: { Accept: 'application/json' },
      signal,
    });
  } catch {
    throw new PublicReadError('OPPORTUNITIES_NETWORK');
  }
  if (!response.ok) {
    try {
      await response.body?.cancel();
    } catch {
      // The HTTP status remains the only retained diagnostic; never retain an error body.
    }
    throw new PublicReadError('OPPORTUNITIES_HTTP', 'OPPORTUNITIES_UNAVAILABLE', response.status);
  }
  if (
    response.redirected ||
    (response.url && response.url !== endpoint) ||
    !response.headers.get('content-type')?.toLowerCase().includes('application/json') ||
    !response.headers
      .get('cache-control')
      ?.split(',')
      .some((v) => v.trim().toLowerCase() === 'no-store')
  )
    return rejected('OPPORTUNITIES_UNAVAILABLE');
  const reader = response.body?.getReader();
  if (!reader) return rejected('OPPORTUNITIES_UNAVAILABLE');
  const chunks: Uint8Array[] = [];
  let size = 0;
  try {
    while (true) {
      const result = await reader.read();
      if (result.done) break;
      size += result.value.byteLength;
      if (size > 256 * 1024) rejected('OPPORTUNITIES_TOO_LARGE');
      chunks.push(result.value);
    }
  } catch (error) {
    if (error instanceof PublicReadError) throw error;
    throw new PublicReadError('OPPORTUNITIES_NETWORK');
  } finally {
    try {
      await reader.cancel();
    } catch {
      // Retain only the original closed read result, never arbitrary transport text.
    }
    reader.releaseLock();
  }
  if (signal.aborted) throw new DOMException('Cancelled', 'AbortError');
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.length;
  }
  try {
    return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes)) as unknown;
  } catch {
    return rejected();
  }
}
export async function getOpportunities(
  config: PublicMonitorConfig,
  signal: AbortSignal,
  id?: string,
) {
  if (id !== undefined && !/^[a-f0-9]{64}$/.test(id)) rejected();
  const value = await readPublic(
    config,
    `/api/v1/opportunities${id ? `/history/${id}` : ''}`,
    signal,
  );
  let result: Opportunities;
  try {
    result = parseOpportunities(value);
  } catch {
    return rejected();
  }
  if (
    result.analysis &&
    (!result.analysis.public_eligible ||
      result.candidates.some((item) => !item.instrument_id.startsWith('STOCK:')))
  )
    rejected('OPPORTUNITIES_NOT_PUBLIC');
  if (id && result.analysis?.id !== id) rejected('OPPORTUNITIES_IDENTITY_MISMATCH');
  return result;
}
export async function getOpportunityHistory(config: PublicMonitorConfig, signal: AbortSignal) {
  const value = await readPublic(config, '/api/v1/opportunities/history', signal);
  let result: ReturnType<typeof parseOpportunityHistory>;
  try {
    result = parseOpportunityHistory(value);
  } catch {
    return rejected();
  }
  if (result.items.some((item) => !item.public_eligible)) rejected('OPPORTUNITIES_NOT_PUBLIC');
  return result;
}

/** Read saved public results only. No source collection, persistence or model requests. */
export function useOpportunities(config: PublicMonitorConfig) {
  const [generation, setGeneration] = useState(0);
  const [state, setState] = useState<{
    data?: Opportunities;
    pending: boolean;
    error: boolean;
    errorCode?: OpportunitiesReadErrorCode;
  }>({
    pending: true,
    error: false,
  });
  const [visible, setVisible] = useState(document.visibilityState !== 'hidden');
  const [expired, setExpired] = useState(false);
  useEffect(() => {
    const change = () => {
      setVisible(document.visibilityState !== 'hidden');
      setState({ pending: true, error: false });
      setExpired(true);
    };
    document.addEventListener('visibilitychange', change);
    return () => document.removeEventListener('visibilitychange', change);
  }, []);
  useEffect(() => {
    if (!visible) return;
    let active = true;
    let request: AbortController | undefined;
    let expiry: ReturnType<typeof setTimeout> | undefined;
    let deadline: ReturnType<typeof setTimeout> | undefined;
    const load = async () => {
      if (request) return;
      const controller = new AbortController();
      request = controller;
      let timedOut = false;
      setState((old) => ({ ...old, pending: true }));
      deadline = setTimeout(() => {
        timedOut = true;
        controller.abort();
        if (active) {
          setState({ pending: false, error: true, errorCode: 'OPPORTUNITIES_TIMEOUT' });
          setExpired(true);
        }
      }, 10_000);
      try {
        let data: Opportunities;
        try {
          data = await getOpportunities(config, controller.signal);
        } catch (error) {
          if (
            !active ||
            controller.signal.aborted ||
            !(error instanceof PublicReadError) ||
            error.status !== 503
          )
            throw error;
          // Withdraw old qualifications immediately. This is one saved-result reread,
          // under the original controller/deadline, never a source-collection request.
          clearTimeout(expiry);
          setState({ pending: true, error: false });
          setExpired(true);
          await retryDelay(controller.signal);
          if (!active || controller.signal.aborted) return;
          data = await getOpportunities(config, controller.signal);
        }
        if (!active || controller.signal.aborted) return;
        clearTimeout(expiry);
        const until = data.analysis ? Date.parse(data.analysis.valid_until) : 0;
        const remaining = Math.max(
          0,
          Math.min(until - Date.now(), until - Date.parse(data.checked_at)),
        );
        setExpired(remaining === 0);
        if (remaining > 0) expiry = setTimeout(() => setExpired(true), remaining);
        setState({ data, pending: false, error: false });
      } catch (error) {
        if (active) {
          const errorCode = timedOut
            ? 'OPPORTUNITIES_TIMEOUT'
            : error instanceof PublicReadError
              ? error.code
              : 'OPPORTUNITIES_REJECTED';
          setState({ pending: false, error: true, errorCode });
          setExpired(true);
        }
      } finally {
        clearTimeout(deadline);
        request = undefined;
      }
    };
    void load();
    const poll = setInterval(() => void load(), 60_000);
    return () => {
      active = false;
      request?.abort();
      clearTimeout(deadline);
      clearTimeout(expiry);
      clearInterval(poll);
    };
  }, [config, visible, generation]);
  return {
    ...state,
    data: visible ? state.data : undefined,
    visible,
    expired: expired || !visible,
    refresh: () => {
      setState({ pending: true, error: false });
      setGeneration((v) => v + 1);
    },
  };
}
