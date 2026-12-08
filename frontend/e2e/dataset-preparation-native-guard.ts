/**
 * Test-only business-fetch parameter gate. Native requests and response bodies
 * remain untouched. Parser-loaded assets and all HTTP are separately audited;
 * this is neither a network firewall nor a replacement for server permission.
 */
import type { Page } from '@playwright/test';

type GuardOptions = {
  origin: string;
  releaseId: string;
  draftId: string;
  preview: { view_context_id: string; review_hash: string; dataset_id: string | null };
};

export async function installNativeDatasetGuard(page: Page, options: GuardOptions) {
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
  const hash = /^[0-9a-f]{64}$/;
  if (
    options.origin !== 'http://127.0.0.1:8053' ||
    !uuid.test(options.releaseId) ||
    options.releaseId.length !== 36 ||
    !uuid.test(options.draftId) ||
    options.draftId.length !== 36 ||
    !hash.test(options.preview.review_hash) ||
    options.preview.review_hash.length !== 64 ||
    typeof options.preview.dataset_id !== 'string' ||
    !hash.test(options.preview.dataset_id) ||
    options.preview.dataset_id.length !== 64 ||
    !/^v1:[0-9a-f]{64}:(?:none|[0-9a-f]{64}):[1-9][0-9]{0,18}$/.test(
      options.preview.view_context_id,
    ) ||
    /[\r\n]/.test(options.preview.view_context_id)
  )
    throw new Error('NATIVE_DATASET_GUARD_INPUT_INVALID');
  await page.addInitScript((fixed) => {
    const nativeFetch = window.fetch;
    const rejected: { method: string; url: string }[] = [];
    let reportTarget: { runId: string; reportId: string } | null = null;
    const deny = (method: string, url: string): never => {
      rejected.push({ method, url });
      throw new DOMException('NATIVE_DATASET_REQUEST_REJECTED', 'SecurityError');
    };
    Object.defineProperty(window, '__laicaiDatasetGuardRejections', { value: rejected });
    Object.defineProperty(window, '__laicaiAdmitObservedDatasetReport', {
      value: (value: unknown) => {
        const target = value as { runId?: unknown; reportId?: unknown } | null;
        if (
          !target ||
          Array.isArray(target) ||
          Object.keys(target).length !== 2 ||
          !Object.hasOwn(target, 'runId') ||
          !Object.hasOwn(target, 'reportId') ||
          typeof target.runId !== 'string' ||
          target.runId.length !== 36 ||
          !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(target.runId) ||
          typeof target.reportId !== 'string' ||
          target.reportId.length !== 64 ||
          !/^[0-9a-f]{64}$/.test(target.reportId) ||
          (reportTarget !== null &&
            (reportTarget.runId !== target.runId || reportTarget.reportId !== target.reportId))
        )
          deny('ADMIT_REPORT', '/api/v1/backtests/reports/<invalid>');
        reportTarget = { runId: target!.runId as string, reportId: target!.reportId as string };
      },
    });
    const query = (url: URL, expected: Record<string, string>) =>
      [...url.searchParams].length === Object.keys(expected).length &&
      Object.entries(expected).every(
        ([key, value]) =>
          url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
      );
    const plain = new Set([
      '/api/v1/auth/session',
      '/api/v1/runtime',
      '/api/v1/market-categories',
      '/api/v1/instruments',
      '/api/v1/watchlist',
      '/api/v1/strategies/templates',
      '/api/v1/strategies/drafts',
      `/api/v1/strategies/drafts/${fixed.draftId}`,
      `/api/v1/strategies/releases/${fixed.releaseId}/runtime`,
    ]);
    const read = (url: URL) => {
      const path = url.pathname;
      if (plain.has(path)) return query(url, {});
      if (path === '/api/v1/strategies/releases')
        return query(url, { draft_id: fixed.draftId, include_archived: 'true' });
      if (path === '/api/v1/strategies/overview')
        return query(url, { scope: 'real', include_archived: 'false', sort: 'published' });
      if (path === `/api/v1/strategies/releases/${fixed.releaseId}/observations`)
        return query(url, { limit: '20' });
      if (path === `/api/v1/predictions/releases/${fixed.releaseId}`)
        return query(url, { scope: 'formal', limit: '20' });
      if (path === '/api/v1/backtests/datasets')
        return query(url, { instrument_id: 'XSHG:510300' });
      if (path === '/api/v1/backtests/runs')
        return query(url, { release_id: fixed.releaseId, limit: '20' });
      if (path === '/api/v1/backtests/dataset-preparation')
        return query(url, { release_id: fixed.releaseId });
      if (
        reportTarget !== null &&
        path === `/api/v1/strategies/releases/${fixed.releaseId}/backtests/${reportTarget.runId}`
      )
        return query(url, {
          scope: 'real',
          instrument_id: 'XSHG:510300',
          report_id: reportTarget.reportId,
        });
      if (reportTarget !== null && path === `/api/v1/backtests/reports/${reportTarget.reportId}`)
        return query(url, {});
      if (['/api/v1/system/scans', '/api/v1/system/incident-monitor'].includes(path))
        return query(url, { scope: 'real' });
      if (path === '/api/v1/system/alerts')
        return query(url, { scope: 'real', status: 'active', limit: '20' });
      return false;
    };
    const write = (url: URL, raw: unknown) => {
      if (url.search || typeof raw !== 'string' || raw.length > 4096) return false;
      let body: Record<string, unknown>;
      try {
        body = JSON.parse(raw) as Record<string, unknown>;
        // Original application JSON.stringify output only: rejects duplicate
        // keys without consuming, rebuilding or replacing the submitted body.
        if (!body || Array.isArray(body) || JSON.stringify(body) !== raw) return false;
      } catch {
        return false;
      }
      const exact = (keys: string[]) =>
        Object.keys(body).length === keys.length && keys.every((key) => Object.hasOwn(body, key));
      if (url.pathname === '/api/v1/backtests/datasets/reviewed-registration')
        return (
          exact(['release_id', 'view_context_id', 'review_hash', 'expected_dataset_id']) &&
          body.release_id === fixed.releaseId &&
          body.view_context_id === fixed.preview.view_context_id &&
          body.review_hash === fixed.preview.review_hash &&
          body.expected_dataset_id === fixed.preview.dataset_id
        );
      return (
        url.pathname === '/api/v1/backtests/runs' &&
        exact(['release_id', 'dataset_id', 'initial_cash', 'idempotency_key']) &&
        body.release_id === fixed.releaseId &&
        body.dataset_id === fixed.preview.dataset_id &&
        body.initial_cash === '100000' &&
        typeof body.idempotency_key === 'string' &&
        body.idempotency_key.length === 36 &&
        /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(body.idempotency_key)
      );
    };
    window.fetch = function (this: unknown, input: RequestInfo | URL, init?: RequestInit) {
      const target =
        typeof input === 'string'
          ? input
          : input instanceof URL
            ? input.href
            : '<unsupported-target>';
      const method = typeof init?.method === 'string' ? init.method : 'GET';
      if (typeof input !== 'string' && !(input instanceof URL)) return deny(method, target);
      let url: URL;
      try {
        url = new URL(target, fixed.origin);
      } catch {
        return deny(method, target);
      }
      if (
        url.origin !== fixed.origin ||
        url.username ||
        url.password ||
        target.includes('#') ||
        (method === 'GET'
          ? init?.body != null || !read(url)
          : method !== 'POST' || !write(url, init?.body))
      )
        return deny(method, target);
      // Deliberately synchronous: preserve the exact native Promise and args.
      return Reflect.apply(nativeFetch, this, [input, init]) as Promise<Response>;
    };
    window.WebSocket = new Proxy(window.WebSocket, {
      construct: (_target, args) =>
        deny('WEBSOCKET', typeof args[0] === 'string' ? args[0] : '<unsupported-target>'),
      apply: (_target, _owner, args) =>
        deny('WEBSOCKET', typeof args[0] === 'string' ? args[0] : '<unsupported-target>'),
    });
  }, options);
}
