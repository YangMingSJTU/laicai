import { useEffect } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AccessBoundary } from './AccessBoundary';
import { AccessSessionControl } from './AccessSessionControl';
import { accessEntryEnabled } from './access-entry';
import { apiFetch, configureApiAccess } from './api-fetch';

const anonymous = {
  contract: 'single-user-session/v1',
  mode: 'password',
  state: 'anonymous',
  csrf_token: null,
  expires_in_seconds: null,
};
const authenticated = {
  ...anonymous,
  state: 'authenticated',
  csrf_token: 'a'.repeat(64),
  expires_in_seconds: 1800,
};
function json(value: unknown) {
  return new Response(JSON.stringify(value), {
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
}
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((accept) => {
    resolve = accept;
  });
  return { promise, resolve };
}
function PrivateApp({
  mounted = () => {},
}: {
  mounted?: (client: ReturnType<typeof useQueryClient>) => void;
}) {
  const client = useQueryClient();
  useEffect(() => {
    mounted(client);
  }, [client, mounted]);
  const query = useQuery({
    queryKey: ['private'],
    queryFn: ({ signal }) =>
      apiFetch('/api/v1/private', { signal }).then((response) => response.json()),
  });
  return (
    <>
      <p>私有研究内容</p>
      <p>{query.data?.value}</p>
      <AccessSessionControl />
    </>
  );
}
afterEach(() => {
  configureApiAccess(false);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('single-user entry boundary', () => {
  it.each(['unconfirmed', 'invalid', 'read_only'] as const)(
    'admits login with%s registration feedback and no history query or repair',
    async (status) => {
      const login = json(authenticated);
      login.headers.set('X-Laicai-Access-Audit-ID', 'c'.repeat(32));
      login.headers.set('X-Laicai-Access-Audit-Status', status);
      const fetcher = vi
        .fn()
        .mockResolvedValueOnce(json(anonymous))
        .mockResolvedValueOnce(login)
        .mockResolvedValue(json({ value: '已验证内容' }));
      vi.stubGlobal('fetch', fetcher);
      render(
        <AccessBoundary>
          <PrivateApp />
        </AccessBoundary>,
      );
      await userEvent.type(await screen.findByLabelText('访问口令'), 'not-real');
      await userEvent.click(screen.getByRole('button', { name: '进入观察台' }));
      await screen.findByText('已验证内容');
      const notice = screen.getByRole('status');
      expect(notice).toHaveTextContent('访问已验证');
      expect(notice).toHaveTextContent('工作区仍可使用');
      expect(notice).toHaveTextContent(status === 'read_only' ? '只读模式' : '登记未确认');
      expect(fetcher.mock.calls.map(([url]) => url)).toEqual([
        '/api/v1/auth/session',
        '/api/v1/auth/login',
        '/api/v1/private',
      ]);
      expect(localStorage.length).toBe(0);
      expect(sessionStorage.length).toBe(0);
    },
  );
  it('shows confirmed login registration compactly without saying a session GET recorded a login', async () => {
    const login = json(authenticated);
    login.headers.set('X-Laicai-Access-Audit-ID', 'c'.repeat(32));
    login.headers.set('X-Laicai-Access-Audit-Status', 'recorded');
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(json(anonymous))
      .mockResolvedValueOnce(login)
      .mockResolvedValue(json({ value: '已验证内容' }));
    vi.stubGlobal('fetch', fetcher);
    render(
      <AccessBoundary>
        <PrivateApp />
      </AccessBoundary>,
    );
    await userEvent.type(await screen.findByLabelText('访问口令'), 'not-real');
    await userEvent.click(screen.getByRole('button', { name: '进入观察台' }));
    await screen.findByText('已验证内容');
    expect(screen.getByText('本次登录记录：已确认登记。')).toBeVisible();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });
  it('keeps rejected authentication separate from a confirmed record of that failed attempt', async () => {
    const rejected = new Response('PRIVATE_FAILURE_BODY', {
      status: 401,
      headers: {
        'X-Laicai-Access-Audit-ID': 'd'.repeat(32),
        'X-Laicai-Access-Audit-Status': 'recorded',
      },
    });
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValueOnce(json(anonymous)).mockResolvedValueOnce(rejected),
    );
    render(
      <AccessBoundary>
        <PrivateApp />
      </AccessBoundary>,
    );
    await userEvent.type(await screen.findByLabelText('访问口令'), 'wrong');
    await userEvent.click(screen.getByRole('button', { name: '进入观察台' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('访问口令未通过验证');
    expect(screen.getByText('本次登录记录：已确认登记。')).toBeVisible();
    expect(screen.queryByText('私有研究内容')).not.toBeInTheDocument();
    expect(screen.queryByText('PRIVATE_FAILURE_BODY')).not.toBeInTheDocument();
  });
  it('keeps successful logout confirmed while its audit registration is unconfirmed', async () => {
    const fetcher = vi.fn((url: RequestInfo | URL) =>
      Promise.resolve(
        String(url).endsWith('/session')
          ? json(authenticated)
          : String(url).endsWith('/logout')
            ? json(anonymous)
            : json({ value: '已验证内容' }),
      ),
    );
    vi.stubGlobal('fetch', fetcher);
    render(
      <AccessBoundary>
        <PrivateApp />
      </AccessBoundary>,
    );
    await screen.findByText('已验证内容');
    expect(screen.queryByText(/本次登录记录/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '退出访问' }));
    await screen.findByLabelText('访问口令');
    expect(screen.getByText('退出已确认，本页私有内容已清除。')).toBeVisible();
    expect(screen.getByText('本次退出记录：登记未确认。')).toBeVisible();
    expect(screen.queryByText('私有研究内容')).not.toBeInTheDocument();
    expect(fetcher.mock.calls.filter(([url]) => String(url).endsWith('/logout'))).toHaveLength(1);
  });
  it('does not upgrade unknown logout registration from a later read-only session recheck', async () => {
    let checks = 0;
    const fetcher = vi.fn((url: RequestInfo | URL) => {
      if (String(url).endsWith('/session')) {
        checks++;
        const reply = json(checks === 1 ? authenticated : anonymous);
        reply.headers.set('X-Laicai-Access-Audit-ID', 'c'.repeat(32));
        reply.headers.set('X-Laicai-Access-Audit-Status', 'recorded');
        return Promise.resolve(reply);
      }
      if (String(url).endsWith('/logout')) return Promise.reject(new Error('PRIVATE'));
      return Promise.resolve(json({ value: '已验证内容' }));
    });
    vi.stubGlobal('fetch', fetcher);
    render(
      <AccessBoundary>
        <PrivateApp />
      </AccessBoundary>,
    );
    await screen.findByText('已验证内容');
    await userEvent.click(screen.getByRole('button', { name: '退出访问' }));
    await screen.findByText(/服务端退出尚未确认/);
    await userEvent.click(screen.getByRole('button', { name: '重新核验会话' }));
    await screen.findByLabelText('访问口令');
    expect(screen.getByText('本次退出记录：登记未确认。')).toBeVisible();
    expect(screen.queryByText(/已确认登记/)).not.toBeInTheDocument();
  });
  it('ignores an authentication receipt finishing after the original boundary unmounts', async () => {
    const pending = deferred<Response>(),
      mounted = vi.fn();
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(json(anonymous))
      .mockReturnValueOnce(pending.promise);
    vi.stubGlobal('fetch', fetcher);
    const view = render(
      <AccessBoundary>
        <PrivateApp mounted={mounted} />
      </AccessBoundary>,
    );
    await userEvent.type(await screen.findByLabelText('访问口令'), 'not-real');
    await userEvent.click(screen.getByRole('button', { name: '进入观察台' }));
    view.unmount();
    const reply = json(authenticated);
    reply.headers.set('X-Laicai-Access-Audit-ID', 'c'.repeat(32));
    reply.headers.set('X-Laicai-Access-Audit-Status', 'recorded');
    await act(async () => pending.resolve(reply));
    expect(mounted).not.toHaveBeenCalled();
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
  it('withdraws the unconfirmed-login notice with the original access lease before the next paint', async () => {
    const clock = vi.spyOn(performance, 'now').mockReturnValue(0);
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(json(anonymous))
      .mockResolvedValueOnce(json({ ...authenticated, expires_in_seconds: 1 }))
      .mockResolvedValue(json({ value: '已验证内容' }));
    vi.stubGlobal('fetch', fetcher);
    render(
      <AccessBoundary>
        <PrivateApp />
      </AccessBoundary>,
    );
    await userEvent.type(await screen.findByLabelText('访问口令'), 'not-real');
    await userEvent.click(screen.getByRole('button', { name: '进入观察台' }));
    await screen.findByText('已验证内容');
    expect(screen.getByRole('status')).toHaveTextContent('访问已验证');
    clock.mockReturnValue(1001);
    act(() => document.dispatchEvent(new Event('visibilitychange')));
    expect(screen.queryByText('私有研究内容')).not.toBeInTheDocument();
    expect(screen.queryByText(/本次登录记录/)).not.toBeInTheDocument();
    expect(screen.getByLabelText('访问口令')).toBeVisible();
    expect(fetcher).toHaveBeenCalledTimes(3);
  });
  it('does not abort or replay an already submitted write, nor accept its old success after logout', async () => {
    const pending = deferred<Response>();
    const success = vi.fn();
    function WriteApp() {
      const mutation = useMutation({
        mutationFn: () =>
          apiFetch('/api/v1/write', { method: 'POST', body: '{}' }).then((response) =>
            response.json(),
          ),
        onSuccess: success,
      });
      return (
        <>
          <button onClick={() => mutation.mutate()}>提交受控测试操作</button>
          <AccessSessionControl />
        </>
      );
    }
    const fetcher = vi.fn((url: RequestInfo | URL) =>
      String(url).endsWith('/session')
        ? Promise.resolve(json(authenticated))
        : String(url).endsWith('/write')
          ? pending.promise
          : Promise.resolve(json(anonymous)),
    );
    vi.stubGlobal('fetch', fetcher);
    render(
      <AccessBoundary>
        <WriteApp />
      </AccessBoundary>,
    );
    await userEvent.click(await screen.findByRole('button', { name: '提交受控测试操作' }));
    const write = fetcher.mock.calls.find(([url]) => String(url).endsWith('/write'));
    expect(write).toBeDefined();
    await userEvent.click(screen.getByRole('button', { name: '退出访问' }));
    await screen.findByLabelText('访问口令');
    await act(async () => {
      pending.resolve(json({ value: 'old result' }));
    });
    expect(success).not.toHaveBeenCalled();
    expect(fetcher.mock.calls.filter(([url]) => String(url).endsWith('/write'))).toHaveLength(1);
    expect(
      (fetcher.mock.calls.find(([url]) => String(url).endsWith('/write')) as unknown[])[1],
    ).not.toHaveProperty('signal');
  });
  it('enables only from the fixed password marker or explicit dev opt-in', () => {
    expect(accessEntryEnabled(document, undefined)).toBe(false);
    expect(accessEntryEnabled(document, 'true')).toBe(false);
    expect(accessEntryEnabled(document, '1')).toBe(true);
    const marker = document.createElement('meta');
    marker.name = 'laicai-access';
    marker.content = 'password';
    document.head.append(marker);
    expect(accessEntryEnabled(document, undefined)).toBe(true);
    marker.remove();
  });
  it('makes no business query or child mount before admission and stores no secrets', async () => {
    const gate = deferred<Response>();
    const mounted = vi.fn();
    const fetcher = vi
      .fn()
      .mockReturnValueOnce(gate.promise)
      .mockResolvedValueOnce(json(authenticated))
      .mockResolvedValue(json({ value: '已验证内容' }));
    vi.stubGlobal('fetch', fetcher);
    render(
      <AccessBoundary>
        <PrivateApp mounted={mounted} />
      </AccessBoundary>,
    );
    expect(mounted).not.toHaveBeenCalled();
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(screen.queryByText('私有研究内容')).not.toBeInTheDocument();
    await act(async () => {
      gate.resolve(json(anonymous));
    });
    const input = await screen.findByLabelText('访问口令');
    expect(input.closest('form')).toHaveAttribute('method', 'post');
    expect(input.closest('form')).toHaveAttribute('action', '/api/v1/auth/login');
    await userEvent.type(input, 'not-real-password');
    await userEvent.click(screen.getByRole('button', { name: '进入观察台' }));
    expect(await screen.findByText('已验证内容')).toBeVisible();
    expect(mounted).toHaveBeenCalledTimes(1);
    expect(sessionStorage.length).toBe(0);
    expect(localStorage.length).toBe(0);
    expect(window.location.href).not.toContain('not-real-password');
    expect(screen.queryByLabelText('访问口令')).not.toBeInTheDocument();
    expect(fetcher.mock.calls.map(([url]) => String(url))).toEqual([
      '/api/v1/auth/session',
      '/api/v1/auth/login',
      '/api/v1/private',
    ]);
  });
  it('keeps a failed or disabled check closed with only explicit retry', async () => {
    const mounted = vi.fn();
    const fetcher = vi
      .fn()
      .mockResolvedValue(json({ ...anonymous, mode: 'disabled', state: 'disabled' }));
    vi.stubGlobal('fetch', fetcher);
    render(
      <AccessBoundary>
        <PrivateApp mounted={mounted} />
      </AccessBoundary>,
    );
    expect(await screen.findByRole('alert')).toHaveTextContent('不会跳过登录');
    expect(mounted).not.toHaveBeenCalled();
    expect(fetcher).toHaveBeenCalledTimes(1);
    await userEvent.click(screen.getByRole('button', { name: '重新核验会话' }));
    await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
    expect(mounted).not.toHaveBeenCalled();
  });
  it('keeps rejected login private, clears the input and exposes no server body', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(json(anonymous))
        .mockResolvedValueOnce(new Response('RAW PRIVATE BODY', { status: 401 })),
    );
    render(
      <AccessBoundary>
        <PrivateApp />
      </AccessBoundary>,
    );
    await userEvent.type(await screen.findByLabelText('访问口令'), 'wrong');
    await userEvent.click(screen.getByRole('button', { name: '进入观察台' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('访问口令未通过验证');
    expect(screen.getByLabelText('访问口令')).toHaveValue('');
    expect(screen.queryByText('RAW PRIVATE BODY')).not.toBeInTheDocument();
    expect(screen.queryByText('私有研究内容')).not.toBeInTheDocument();
  });
  it('retires the old client on logout and admits a fresh empty client on later login', async () => {
    const clients: ReturnType<typeof useQueryClient>[] = [];
    const mounted = (client: ReturnType<typeof useQueryClient>) => {
      clients.push(client);
    };
    const fetcher = vi.fn((url: RequestInfo | URL) =>
      Promise.resolve(
        String(url).endsWith('/session') || String(url).endsWith('/login')
          ? json(authenticated)
          : String(url).endsWith('/logout')
            ? json(anonymous)
            : json({ value: '已验证内容' }),
      ),
    );
    vi.stubGlobal('fetch', fetcher);
    render(
      <AccessBoundary>
        <PrivateApp mounted={mounted} />
      </AccessBoundary>,
    );
    await screen.findByText('已验证内容');
    clients[0].setQueryData(['secret'], 'old facts');
    await userEvent.click(screen.getByRole('button', { name: '退出访问' }));
    await screen.findByLabelText('访问口令');
    expect(screen.queryByText('私有研究内容')).not.toBeInTheDocument();
    expect(clients[0].getQueryCache().getAll()).toHaveLength(0);
    await userEvent.type(screen.getByLabelText('访问口令'), 'not-real');
    await userEvent.click(screen.getByRole('button', { name: '进入观察台' }));
    await screen.findByText('已验证内容');
    expect(clients).toHaveLength(2);
    expect(clients[1]).not.toBe(clients[0]);
    expect(clients[1].getQueryData(['secret'])).toBeUndefined();
  });
  it('withdraws immediately on a current 401 and does not retry or mount a new client', async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(json(authenticated))
      .mockResolvedValueOnce(new Response('', { status: 401 }));
    vi.stubGlobal('fetch', fetcher);
    render(
      <AccessBoundary>
        <PrivateApp />
      </AccessBoundary>,
    );
    expect(await screen.findByLabelText('访问口令')).toBeVisible();
    expect(screen.getByText('当前访问会话已失效，私有内容已收起。')).toBeVisible();
    expect(screen.queryByText('私有研究内容')).not.toBeInTheDocument();
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
  it.each(['visibilitychange', 'pageshow', 'focus'])(
    'checks the original deadline synchronously on %s without polling',
    async (event) => {
      const clock = vi.spyOn(performance, 'now').mockReturnValue(100);
      const fetcher = vi
        .fn()
        .mockResolvedValueOnce(json({ ...authenticated, expires_in_seconds: 60 }))
        .mockResolvedValue(json({ value: '已验证内容' }));
      vi.stubGlobal('fetch', fetcher);
      render(
        <AccessBoundary>
          <PrivateApp />
        </AccessBoundary>,
      );
      await screen.findByText('已验证内容');
      clock.mockReturnValue(60_100);
      act(() => {
        (event === 'visibilitychange' ? document : window).dispatchEvent(new Event(event));
      });
      expect(screen.queryByText('私有研究内容')).not.toBeInTheDocument();
      expect(screen.getByLabelText('访问口令')).toBeVisible();
      expect(fetcher).toHaveBeenCalledTimes(2);
    },
  );
  it('does not claim server revocation after an unknown logout and rechecks without reopening private UI', async () => {
    let checks = 0;
    let exits = 0;
    const fetcher = vi.fn((url: RequestInfo | URL) => {
      if (String(url).endsWith('/session')) {
        checks += 1;
        return Promise.resolve(json(authenticated));
      }
      if (String(url).endsWith('/logout')) {
        exits += 1;
        return exits === 1
          ? Promise.reject(new Error('PRIVATE TRANSPORT MESSAGE'))
          : Promise.resolve(json(anonymous));
      }
      return Promise.resolve(json({ value: '已验证内容' }));
    });
    vi.stubGlobal('fetch', fetcher);
    render(
      <AccessBoundary>
        <PrivateApp />
      </AccessBoundary>,
    );
    await screen.findByText('已验证内容');
    await userEvent.click(screen.getByRole('button', { name: '退出访问' }));
    await screen.findByText(/服务端退出尚未确认/);
    expect(screen.queryByText('私有研究内容')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('访问口令')).not.toBeInTheDocument();
    expect(screen.queryByText(/PRIVATE TRANSPORT/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '重新核验会话' }));
    await screen.findByText(/服务端会话仍然有效/);
    expect(checks).toBe(2);
    expect(screen.queryByText('私有研究内容')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '再次退出' }));
    await screen.findByLabelText('访问口令');
    expect(exits).toBe(2);
    expect(screen.getByText(/退出已确认/)).toBeVisible();
  });
  it('prevents duplicate login submits while the original request outcome is pending', async () => {
    const pending = deferred<Response>();
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(json(anonymous))
      .mockReturnValueOnce(pending.promise)
      .mockResolvedValue(json({ value: '已验证内容' }));
    vi.stubGlobal('fetch', fetcher);
    render(
      <AccessBoundary>
        <PrivateApp />
      </AccessBoundary>,
    );
    const input = await screen.findByLabelText('访问口令');
    fireEvent.change(input, { target: { value: 'not-real' } });
    fireEvent.submit(input.closest('form')!);
    fireEvent.submit(input.closest('form')!);
    expect(fetcher).toHaveBeenCalledTimes(2);
    await act(async () => {
      pending.resolve(json(authenticated));
    });
    await screen.findByText('已验证内容');
  });
});
