/** Read-only, bounded copies keep streamed summary responses observable. */
import type { Page } from '@playwright/test';

export type DatasetResponseCopy = {
  url: string;
  bytes: number;
  sha256: string | null;
  error: string | null;
};

export async function installDatasetResponseObserver(page: Page) {
  await page.addInitScript(() => {
    const nativeFetch = window.fetch;
    const retained: { response: Response; copy: Response; promise: Promise<Response> }[] = [];
    const observations: {
      url: string;
      bytes: number;
      sha256: string | null;
      error: string | null;
    }[] = [];
    Object.defineProperty(window, '__laicaiDatasetResponseCopies', { value: observations });
    window.fetch = function (this: unknown, ...args: Parameters<typeof fetch>) {
      const promise = Reflect.apply(nativeFetch, this, args) as Promise<Response>;
      void promise
        .then((response) => {
          if (
            ![
              '/api/v1/backtests/dataset-preparation',
              '/api/v1/backtests/datasets/reviewed-registration',
            ].includes(new URL(response.url).pathname)
          )
            return;
          const item = {
            url: response.url,
            bytes: 0,
            sha256: null as string | null,
            error: null as string | null,
          };
          observations.push(item);
          if (retained.length >= 2) {
            item.error = 'OBSERVER_LIMIT';
            return;
          }
          const copy = response.clone();
          retained.push({ response, copy, promise });
          void (async () => {
            const reader = copy.body!.getReader();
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
              const bytes = new Uint8Array(item.bytes);
              let offset = 0;
              for (const chunk of chunks) {
                bytes.set(chunk, offset);
                offset += chunk.length;
              }
              item.sha256 = [...new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))]
                .map((value) => value.toString(16).padStart(2, '0'))
                .join('');
            } finally {
              reader.releaseLock();
            }
          })().catch(() => {
            item.error = 'OBSERVER_BODY_FAILED';
          });
        })
        .catch(() => {});
      // The original native Promise, args and Response still reach the app.
      return promise;
    };
  });
}
