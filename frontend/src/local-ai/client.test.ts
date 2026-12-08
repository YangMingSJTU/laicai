import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  checkedOrigin,
  explainEvidence,
  listLocalModels,
  LocalAiError,
  OLLAMA_ORIGIN,
} from './client';
import { evidence, model } from './fixtures.test-support';

const response = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });
const tags = () => response({ models: [model] });
const show = () =>
  response({ model_info: { 'general.architecture': 'llama' }, details: { format: 'gguf' } });
const chat = () =>
  response({
    model: model.name,
    done: true,
    message: { role: 'assistant', content: 'TEST 原证据解释' },
  });
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('closed local endpoint', () => {
  it.each([
    'https://127.0.0.1:11434',
    'http://localhost:11434',
    'http://127.0.0.2:11434',
    'http://127.0.0.1:1234',
    'http://127.0.0.1:11434/',
    'http://user@127.0.0.1:11434',
    'http://127.0.0.1:11434?q=x',
    'http://2130706433:11434',
    'http://127.0.0.1.evil:11434',
  ])('rejects %s', (origin) => {
    expect(() => checkedOrigin(origin)).toThrow(LocalAiError);
  });
  it.each([OLLAMA_ORIGIN, 'http://127.0.0.1:11435', 'http://[::1]:11434', 'http://[::1]:11435'])(
    'accepts exact %s',
    (origin) => expect(checkedOrigin(origin)).toBe(origin),
  );
});

it('does not request anything until functions are explicitly called and omits credentials', async () => {
  const fetcher = vi.fn().mockResolvedValue(tags());
  vi.stubGlobal('fetch', fetcher);
  expect(fetcher).not.toHaveBeenCalled();
  expect(await listLocalModels(new AbortController().signal)).toEqual([model]);
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(fetcher.mock.calls[0][0]).toBe(OLLAMA_ORIGIN + '/api/tags');
  expect(fetcher.mock.calls[0][1]).toMatchObject({
    credentials: 'omit',
    redirect: 'error',
    cache: 'no-store',
    targetAddressSpace: 'loopback',
    referrerPolicy: 'no-referrer',
  });
});

it('filters declared cloud/remote models and rejects duplicate local identities', async () => {
  const fetcher = vi
    .fn()
    .mockResolvedValueOnce(
      response({
        models: [
          model,
          { ...model, name: 'test-cloud' },
          { ...model, name: 'alias', remote_host: 'https://cloud.example' },
        ],
      }),
    )
    .mockResolvedValueOnce(response({ models: [model, model] }));
  vi.stubGlobal('fetch', fetcher);
  expect(await listLocalModels(new AbortController().signal)).toEqual([model]);
  await expect(listLocalModels(new AbortController().signal)).rejects.toMatchObject({
    code: 'invalid',
  });
});

it('binds fresh model digest, local metadata and plain explanation to one explicit input', async () => {
  const fetcher = vi
    .fn()
    .mockResolvedValueOnce(tags())
    .mockResolvedValueOnce(show())
    .mockResolvedValueOnce(chat());
  vi.stubGlobal('fetch', fetcher);
  expect(
    await explainEvidence(evidence, model, new AbortController().signal, 'http://127.0.0.1:11435'),
  ).toBe('TEST 原证据解释');
  expect(fetcher.mock.calls.map((row) => String(row[0]))).toEqual(
    ['/api/tags', '/api/show', '/api/chat'].map((path) => 'http://127.0.0.1:11435' + path),
  );
  const request = JSON.parse(fetcher.mock.calls[2][1].body);
  expect(request).toMatchObject({
    model: model.name,
    stream: false,
    options: { temperature: 0, num_predict: 700 },
  });
  expect(JSON.parse(request.messages[1].content)).toEqual(evidence);
  expect(request.tools).toBeUndefined();
});

it.each(['digest', 'remote', 'unknown-local'])(
  'never sends inference when preflight fails: %s',
  async (change) => {
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(
        change === 'digest' ? response({ models: [{ ...model, digest: 'b'.repeat(64) }] }) : tags(),
      )
      .mockResolvedValueOnce(
        change === 'remote'
          ? response({ remote_model: 'cloud', model_info: {} })
          : response({ model_info: {} }),
      );
    vi.stubGlobal('fetch', fetcher);
    await expect(
      explainEvidence(evidence, model, new AbortController().signal),
    ).rejects.toBeInstanceOf(LocalAiError);
    expect(fetcher.mock.calls.some(([url]) => String(url).endsWith('/api/chat'))).toBe(false);
  },
);

it('refuses remote markers or tool calls in a returned response', async () => {
  for (const bad of [
    {
      model: model.name,
      remote_host: 'https://cloud.example',
      done: true,
      message: { role: 'assistant', content: 'remote' },
    },
    {
      model: model.name,
      done: true,
      message: { role: 'assistant', content: 'tool', tool_calls: [{}] },
    },
  ]) {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(tags())
        .mockResolvedValueOnce(show())
        .mockResolvedValueOnce(response(bad)),
    );
    await expect(
      explainEvidence(evidence, model, new AbortController().signal),
    ).rejects.toBeInstanceOf(LocalAiError);
  }
});

it('bounds streaming bodies even without content-length and never retries', async () => {
  const cancel = vi.fn();
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue(
      new Response(
        new ReadableStream({
          start(controller) {
            controller.enqueue(new Uint8Array(256 * 1024 + 1));
          },
          cancel,
        }),
        { headers: { 'Content-Type': 'application/json' } },
      ),
    ),
  );
  await expect(listLocalModels(new AbortController().signal)).rejects.toMatchObject({
    code: 'large',
  });
  expect(cancel).toHaveBeenCalled();
  expect(fetch).toHaveBeenCalledTimes(1);
});

it('times out and aborts rather than automatically retrying', async () => {
  vi.useFakeTimers();
  vi.stubGlobal(
    'fetch',
    vi.fn(
      (_url, options: RequestInit) =>
        new Promise((_resolve, reject) =>
          options.signal?.addEventListener('abort', () =>
            reject(new DOMException('Aborted', 'AbortError')),
          ),
        ),
    ),
  );
  const pending = listLocalModels(new AbortController().signal);
  const expected = expect(pending).rejects.toMatchObject({ code: 'timeout' });
  await vi.advanceTimersByTimeAsync(6000);
  await expected;
  expect(fetch).toHaveBeenCalledTimes(1);
});

it('rejects cancelled late success and does not start a pre-aborted request', async () => {
  const controller = new AbortController();
  controller.abort();
  const fetcher = vi.fn();
  vi.stubGlobal('fetch', fetcher);
  await expect(listLocalModels(controller.signal)).rejects.toMatchObject({ code: 'cancelled' });
  expect(fetcher).not.toHaveBeenCalled();
});

it('rejects a fetch completion arriving after cancellation even when the mock ignores abort', async () => {
  let finish!: (response: Response) => void;
  const fetcher = vi.fn(
    () =>
      new Promise<Response>((resolve) => {
        finish = resolve;
      }),
  );
  vi.stubGlobal('fetch', fetcher);
  const controller = new AbortController();
  const pending = listLocalModels(controller.signal);
  const expected = expect(pending).rejects.toMatchObject({ code: 'cancelled' });
  controller.abort();
  finish(tags());
  await expected;
  expect(fetcher).toHaveBeenCalledTimes(1);
});
