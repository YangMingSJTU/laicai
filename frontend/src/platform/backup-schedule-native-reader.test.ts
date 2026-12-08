// VM-only transport tests. No browser, HTTP, scheduler or database resources.
import { createHash, webcrypto } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { runInNewContext } from 'node:vm';
import { describe, expect, it, vi } from 'vitest';
import type { Page } from '@playwright/test';
import {
  installBackupScheduleNativeReader,
  type BackupResponseCopy,
} from '../../e2e/backup-schedule-native-reader';

const ENDPOINT = 'http://127.0.0.1:8054/api/v1/backup-schedule';
function response(
  body = '{"contract":"synthetic-only","text":"中文"}',
  url = ENDPOINT,
  status = 200,
) {
  const value = new Response(body, { status });
  Object.defineProperty(value, 'url', { value: url });
  return value;
}
async function install(
  native = vi.fn(function () {
    return Promise.resolve(response());
  }),
) {
  const socket = vi.fn();
  const window = { fetch: native, WebSocket: socket };
  const scope = {
    window,
    URL,
    DOMException,
    Uint8Array,
    crypto: webcrypto,
    btoa: (value: string) => Buffer.from(value, 'binary').toString('base64'),
  };
  const page = {
    addInitScript: async (fn: () => void) => runInNewContext(`(${fn.toString()})()`, scope),
  } as unknown as Page;
  await installBackupScheduleNativeReader(page);
  return {
    window: window as unknown as { fetch: typeof fetch; WebSocket: typeof WebSocket },
    native,
    socket,
    copies: Reflect.get(window, '__laicaiBackupResponseCopies') as BackupResponseCopy[],
    rejected: Reflect.get(window, '__laicaiBackupGuardRejections') as string[],
  };
}

describe('native backup transport guard and single bounded copy', () => {
  it('preserves the exact native Promise, original receiver and one-argument arity', async () => {
    const answer = response();
    const promise = Promise.resolve(answer);
    let originalArgs: unknown[] = [];
    const native = vi.fn(function (this: unknown, ...args: unknown[]) {
      originalArgs = args;
      return promise;
    });
    const value = await install(native);
    const owner = { original: true };
    const result = value.window.fetch.call(owner, '/api/v1/backup-schedule');
    expect(result).toBe(promise);
    expect(await result).toBe(answer);
    expect(native.mock.contexts[0]).toBe(owner);
    expect(originalArgs).toEqual(['/api/v1/backup-schedule']);
    expect(answer.bodyUsed).toBe(false);
    await answer.text();
    await vi.waitFor(() => expect(value.copies[0]?.sha256).toMatch(/^[a-f0-9]{64}$/));
  });
  it('preserves the original options object and native response while hashing only a read-only clone', async () => {
    const text = '{"original":"中文","known":true}';
    const answer = response(text),
      promise = Promise.resolve(answer);
    let originalArgs: unknown[] = [];
    const native = vi.fn(function (...args: unknown[]) {
      originalArgs = args;
      return promise;
    });
    const value = await install(native);
    const options = {
      method: 'GET',
      cache: 'no-store',
      signal: new AbortController().signal,
    } as const;
    const actual = value.window.fetch(ENDPOINT, options);
    expect(actual).toBe(promise);
    expect(originalArgs[1]).toBe(options);
    expect(await actual).toBe(answer);
    expect(await answer.text()).toBe(text);
    await vi.waitFor(() => expect(value.copies[0]?.finished_at).toEqual(expect.any(String)));
    expect(value.copies).toHaveLength(1);
    const copy = value.copies[0],
      bytes = Buffer.from(copy.raw_base64!, 'base64');
    expect(bytes.toString('utf8')).toBe(text);
    expect(copy.bytes).toBe(Buffer.byteLength(text));
    expect(copy.sha256).toBe(createHash('sha256').update(bytes).digest('hex'));
    expect(copy.error).toBeNull();
    expect(copy.url).toBe(ENDPOINT);
    expect(value.rejected).toEqual([]);
  });
  it.each([
    ['/api/v1/backup-schedule?x=1', undefined],
    ['/api/v1/backup-schedule#secret', undefined],
    ['/api/v1/backup-schedule', { method: 'POST' }],
    ['/api/v1/backup-schedule', { method: 'GET', body: 'secret' }],
    ['/api/v1/backup-schedule', { method: 'get' }],
    ['/api/v1/unknown', undefined],
    ['/api/v1/system/scans?scope=real', undefined],
    ['/api/v1/system/scans?scope=fixture&scope=fixture', undefined],
    ['http://127.0.0.1:1/api/v1/backup-schedule', undefined],
    ['http://user:secret@127.0.0.1:8054/api/v1/backup-schedule', undefined],
  ] as [string, RequestInit | undefined][])(
    'rejects unapproved native fetch parameters before IO: %s',
    async (url, options) => {
      const value = await install();
      expect(() => value.window.fetch(url, options)).toThrow('NATIVE_BACKUP_REQUEST_REJECTED');
      expect(value.native).not.toHaveBeenCalled();
      expect(value.copies).toHaveLength(0);
      expect(value.rejected).toEqual(['FETCH_PARAMETERS_REJECTED']);
      expect(JSON.stringify(value.rejected)).not.toContain('secret');
    },
  );
  it('rejects Request objects rather than consuming or rebuilding an unsupported body', async () => {
    const value = await install();
    expect(() => value.window.fetch(new Request(ENDPOINT))).toThrow();
    expect(value.native).not.toHaveBeenCalled();
    expect(value.rejected).toEqual(['FETCH_TARGET_REJECTED']);
  });
  it('blocks WebSockets before constructing a native socket', async () => {
    const value = await install();
    expect(() => new value.window.WebSocket('ws://127.0.0.1:8054/secret')).toThrow();
    expect(value.socket).not.toHaveBeenCalled();
    expect(value.rejected).toEqual(['WEBSOCKET_REJECTED']);
  });
  it.each([
    '/api/v1/system/scans?scope=fixture',
    '/api/v1/system/incident-monitor?scope=fixture',
    '/api/v1/system/alerts?scope=fixture&status=active&limit=20',
  ])('delegates the approved surrounding GET without cloning it: %s', async (url) => {
    const answer = response('{}', 'http://127.0.0.1:8054' + url);
    const clone = vi.spyOn(answer, 'clone');
    const native = vi.fn(() => Promise.resolve(answer));
    const value = await install(native);
    expect(await value.window.fetch(url)).toBe(answer);
    expect(await answer.text()).toBe('{}');
    expect(clone).not.toHaveBeenCalled();
    expect(value.copies).toHaveLength(0);
  });
  it.each([65536, 65537])(
    'bounds the one retained copy at %i bytes without cancelling the original body',
    async (length) => {
      const text = 'x'.repeat(length),
        answer = response(text);
      const value = await install(vi.fn(() => Promise.resolve(answer)));
      const promise = value.window.fetch(ENDPOINT);
      expect(await promise).toBe(answer);
      expect(await answer.text()).toBe(text);
      await vi.waitFor(() => expect(value.copies[0]?.finished_at).toEqual(expect.any(String)));
      if (length === 65536) {
        expect(value.copies[0].error).toBeNull();
        expect(value.copies[0].bytes).toBe(length);
        expect(Buffer.from(value.copies[0].raw_base64!, 'base64').length).toBe(length);
      } else {
        expect(value.copies[0].error).toBe('OBSERVER_BODY_FAILED');
        expect(value.copies[0].sha256).toBeNull();
        expect(value.copies[0].raw_base64).toBeNull();
      }
    },
  );
  it('does not turn a second summary request into another retained clone or change its Promise', async () => {
    const native = vi.fn(() => Promise.resolve(response()));
    const value = await install(native);
    await (await value.window.fetch(ENDPOINT)).text();
    await vi.waitFor(() => expect(value.copies[0]?.finished_at).toEqual(expect.any(String)));
    await (await value.window.fetch(ENDPOINT)).text();
    expect(value.native).toHaveBeenCalledTimes(2);
    expect(value.copies).toHaveLength(1);
    expect(value.copies[0].error).toBe('OBSERVER_LIMIT');
  });
  it('does not clone or retain a non-success body', async () => {
    const answer = response('secret', ENDPOINT, 503),
      clone = vi.spyOn(answer, 'clone');
    const value = await install(vi.fn(() => Promise.resolve(answer)));
    expect(await value.window.fetch(ENDPOINT)).toBe(answer);
    expect(await answer.text()).toBe('secret');
    expect(clone).not.toHaveBeenCalled();
    expect(value.copies[0].error).toBe('OBSERVER_RESPONSE_REJECTED');
    expect(value.copies[0].raw_base64).toBeNull();
  });
  it('preserves the original rejected Promise without retaining exception messages', async () => {
    const error = new Error('secret'),
      promise = Promise.reject(error);
    const value = await install(vi.fn(() => promise));
    const actual = value.window.fetch(ENDPOINT);
    expect(actual).toBe(promise);
    await expect(actual).rejects.toBe(error);
    expect(value.copies).toHaveLength(0);
  });
  it('keeps the known interception conditions out of this collector and requires original PW bytes too', () => {
    const spec = readFileSync(resolve('e2e/backup-schedule-live.spec.ts'), 'utf8');
    const config = readFileSync(resolve('playwright.backup-schedule-live.config.ts'), 'utf8');
    expect(spec).not.toMatch(/page\.route(?:WebSocket)?\(/);
    expect(spec).not.toContain('requestfinished');
    expect(spec).not.toContain('.finished(');
    expect(spec).toContain('await response.body()');
    expect(spec).toContain('bytes.equals(await readFile(');
    expect(config).toContain("trace: 'off'");
  });
});
