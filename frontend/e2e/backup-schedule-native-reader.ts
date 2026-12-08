/** Test-only parameter admission and one bounded response copy, not a network firewall or timing probe. */
import type { Page } from '@playwright/test';

export type BackupResponseCopy = {
  url: string;
  bytes: number;
  sha256: string | null;
  raw_base64: string | null;
  error: string | null;
  started_at: string;
  finished_at: string | null;
};
export async function installBackupScheduleNativeReader(page: Page) {
  await page.addInitScript(() => {
    const origin = 'http://127.0.0.1:8054';
    const endpoint = '/api/v1/backup-schedule';
    const nativeFetch = window.fetch;
    const rejected: string[] = [];
    const copies: BackupResponseCopy[] = [];
    // Keep the original response, native Promise and clone alive until this document closes.
    const retained: { response: Response; copy: Response; promise: Promise<Response> }[] = [];
    Object.defineProperty(window, '__laicaiBackupGuardRejections', { value: rejected });
    Object.defineProperty(window, '__laicaiBackupResponseCopies', { value: copies });
    const deny = (reason: string): never => {
      rejected.push(reason);
      throw new DOMException('NATIVE_BACKUP_REQUEST_REJECTED', 'SecurityError');
    };
    const query = (url: URL, expected: Record<string, string>) =>
      [...url.searchParams].length === Object.keys(expected).length &&
      Object.entries(expected).every(
        ([key, value]) =>
          url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
      );
    const allowed = (url: URL) => {
      if (url.pathname === endpoint) return query(url, {});
      if (['/api/v1/system/scans', '/api/v1/system/incident-monitor'].includes(url.pathname))
        return query(url, { scope: 'fixture' });
      return (
        url.pathname === '/api/v1/system/alerts' &&
        query(url, { scope: 'fixture', status: 'active', limit: '20' })
      );
    };
    window.fetch = function (this: unknown, ...args: Parameters<typeof fetch>) {
      const [input, init] = args;
      if (typeof input !== 'string' && !(input instanceof URL))
        return deny('FETCH_TARGET_REJECTED');
      let url: URL;
      try {
        url = new URL(typeof input === 'string' ? input : input.href, origin);
      } catch {
        return deny('FETCH_TARGET_REJECTED');
      }
      if (
        (init?.method ?? 'GET') !== 'GET' ||
        init?.body != null ||
        url.origin !== origin ||
        url.username ||
        url.password ||
        url.hash ||
        !allowed(url)
      )
        return deny('FETCH_PARAMETERS_REJECTED');
      // Not async: the caller receives the exact native Promise and original arguments/receiver.
      const promise = Reflect.apply(nativeFetch, this, args) as Promise<Response>;
      void promise
        .then((response) => {
          if (url.pathname !== endpoint) return;
          if (copies.length) {
            copies[0].error = 'OBSERVER_LIMIT';
            return;
          }
          const item: BackupResponseCopy = {
            url: response.url,
            bytes: 0,
            sha256: null,
            raw_base64: null,
            error: null,
            started_at: new Date().toISOString(),
            finished_at: null,
          };
          copies.push(item);
          if (response.status !== 200 || response.url !== origin + endpoint) {
            item.error = 'OBSERVER_RESPONSE_REJECTED';
            item.finished_at = new Date().toISOString();
            return;
          }
          let copy: Response;
          try {
            copy = response.clone();
          } catch {
            item.error = 'OBSERVER_CLONE_FAILED';
            item.finished_at = new Date().toISOString();
            return;
          }
          retained.push({ response, copy, promise });
          void (async () => {
            const reader = copy.body?.getReader();
            if (!reader) throw new Error('OBSERVER_BODY_MISSING');
            const chunks: Uint8Array[] = [];
            try {
              while (true) {
                const part = await reader.read();
                if (part.done) break;
                item.bytes += part.value.byteLength;
                if (item.bytes > 65536) {
                  void reader.cancel().catch(() => {});
                  throw new Error('OBSERVER_BODY_LIMIT');
                }
                chunks.push(part.value);
              }
              if (!item.bytes) throw new Error('OBSERVER_BODY_EMPTY');
              const bytes = new Uint8Array(item.bytes);
              let offset = 0;
              for (const chunk of chunks) {
                bytes.set(chunk, offset);
                offset += chunk.byteLength;
              }
              item.sha256 = [...new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))]
                .map((v) => v.toString(16).padStart(2, '0'))
                .join('');
              let binary = '';
              for (let offset = 0; offset < bytes.length; offset += 8192)
                binary += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
              item.raw_base64 = btoa(binary);
            } finally {
              reader.releaseLock();
            }
          })()
            .catch(() => {
              item.error = 'OBSERVER_BODY_FAILED';
            })
            .finally(() => {
              item.finished_at = new Date().toISOString();
            });
        })
        .catch(() => {});
      return promise;
    };
    window.WebSocket = new Proxy(window.WebSocket, {
      construct: () => deny('WEBSOCKET_REJECTED'),
      apply: () => deny('WEBSOCKET_REJECTED'),
    });
  });
}
