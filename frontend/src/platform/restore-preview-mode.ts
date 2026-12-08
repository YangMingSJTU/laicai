// A server-injected marker changes presentation only. The server and its
// transaction guard remain authoritative even if a client modifies this DOM.
// DTO readers also import this module in Node-based tooling, where no page exists.
const marker =
  typeof document === 'undefined'
    ? []
    : document.querySelectorAll<HTMLMetaElement>('meta[name="laicai-restore-preview"]');
export const restorePreviewMode = marker.length > 0;
export const restorePreviewId =
  marker.length === 1 && /^[0-9a-f]{32}$/.test(marker[0].content) ? marker[0].content : null;

export class RestorePreviewWriteError extends Error {
  constructor() {
    super('恢复副本仅供阅读，未发送更改请求。');
    this.name = 'RestorePreviewWriteError';
  }
}

export function requirePreviewRead(input: RequestInfo | URL, init?: RequestInit) {
  if (!restorePreviewMode) return;
  const url = new URL(input instanceof Request ? input.url : String(input), location.href);
  const method = (init?.method ?? (input instanceof Request ? input.method : 'GET')).toUpperCase();
  const authentication =
    method === 'POST' &&
    ['/api/v1/auth/login', '/api/v1/auth/logout'].includes(url.pathname) &&
    !url.search;
  if (
    url.origin !== location.origin ||
    url.username ||
    url.password ||
    url.hash ||
    url.pathname.endsWith('/export') ||
    (!['GET', 'HEAD'].includes(method) && !authentication)
  )
    throw new RestorePreviewWriteError();
}
