import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { flushSync } from 'react-dom';
import { ArrowRight, LoaderCircle, LockKeyhole, ShieldCheck, TrendingUp } from 'lucide-react';
import { Button } from '../components/ui/button';
import { AccessContext } from './access-context';
import { AccessRegistrationNotice } from './AccessRegistrationNotice';
import {
  AccessRequestError,
  accessRegistration,
  getAccessSession,
  loginAccess,
  logoutAccess,
  type ReceivedAccessSession,
  type AccessRegistration,
} from './access-api';
import {
  admitApiAccess,
  checkApiAccess,
  configureApiAccess,
  retireApiAccess,
  type ApiAccessLease,
} from './api-fetch';
import './access.css';

type Admission = { lease: ApiAccessLease; client: QueryClient };
type View =
  | 'checking'
  | 'anonymous'
  | 'failed'
  | 'authenticated'
  | 'logging_out'
  | 'logout_unknown'
  | 'logout_present';

function discard(admission: Admission | null) {
  if (!admission) return;
  retireApiAccess(admission.lease);
  // Query cancellation affects reads only. Already submitted writes are not cancelled or replayed.
  void admission.client.cancelQueries().finally(() => admission.client.clear());
  admission.client.clear();
}

export function AccessBoundary({ children }: { children: ReactNode }) {
  const [view, setView] = useState<View>('checking');
  const [password, setPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [registration, setRegistration] = useState<AccessRegistration | null>(null);
  const admission = useRef<Admission | null>(null);
  const logoutToken = useRef<string | null>(null);
  const operation = useRef(0);
  const mounted = useRef(false);

  const close = useCallback((reason: 'expired' | 'unauthorized') => {
    discard(admission.current);
    admission.current = null;
    logoutToken.current = null;
    // Browser resume/visibility events must withdraw the old DOM before its next paint.
    flushSync(() => {
      setPassword('');
      setRegistration(null);
      setError('');
      setNotice(
        reason === 'expired'
          ? '本页的访问核验已到期，私有内容已收起。'
          : '当前访问会话已失效，私有内容已收起。',
      );
      setView('anonymous');
    });
  }, []);

  const accept = useCallback(
    (received: ReceivedAccessSession) => {
      const { session, deadline } = received;
      if (session.state !== 'authenticated' || !session.csrf_token || deadline === null)
        throw new AccessRequestError('INVALID_RESPONSE');
      discard(admission.current);
      const client = new QueryClient({
        defaultOptions: {
          queries: { retry: false, staleTime: Infinity, refetchOnWindowFocus: false },
          mutations: { retry: false },
        },
      });
      admission.current = { client, lease: admitApiAccess(session.csrf_token, deadline, close) };
      logoutToken.current = null;
      setPassword('');
      setError('');
      setView('authenticated');
    },
    [close],
  );

  const check = useCallback(
    async (afterLogout = false) => {
      const own = ++operation.current;
      setError('');
      setView('checking');
      try {
        const received = await getAccessSession();
        if (!mounted.current || operation.current !== own) return;
        if (received.session.state === 'authenticated') {
          if (afterLogout) {
            logoutToken.current = received.session.csrf_token;
            setNotice('服务端会话仍然有效，私有内容保持收起。请再次退出以确认撤销。');
            setView('logout_present');
          } else accept(received);
        } else {
          logoutToken.current = null;
          setNotice(afterLogout ? '已确认当前浏览器没有有效访问会话。' : '');
          setView('anonymous');
        }
      } catch {
        if (!mounted.current || operation.current !== own) return;
        setError('未能核验访问状态。请确认服务连接后重新核验，不会跳过登录。');
        setView(afterLogout ? 'logout_unknown' : 'failed');
      }
    },
    [accept],
  );

  useLayoutEffect(() => {
    configureApiAccess(true);
    mounted.current = true;
    return () => {
      mounted.current = false;
      operation.current += 1;
      discard(admission.current);
      admission.current = null;
    };
  }, []);
  useEffect(() => {
    void check();
  }, [check]);

  useLayoutEffect(() => {
    const current = admission.current;
    if (view !== 'authenticated' || !current) return;
    const validate = () => {
      checkApiAccess(current.lease);
    };
    const timer = window.setTimeout(
      validate,
      Math.max(0, current.lease.deadline - performance.now()),
    );
    document.addEventListener('visibilitychange', validate);
    window.addEventListener('pageshow', validate);
    window.addEventListener('focus', validate);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', validate);
      window.removeEventListener('pageshow', validate);
      window.removeEventListener('focus', validate);
    };
  }, [view]);

  async function login(event: FormEvent) {
    event.preventDefault();
    if (submitting || !password) return;
    const own = ++operation.current;
    setSubmitting(true);
    setError('');
    setRegistration(null);
    try {
      const received = await loginAccess(password);
      if (mounted.current && operation.current === own) {
        setRegistration(received.registration);
        accept(received);
      }
    } catch (caught) {
      if (mounted.current && operation.current === own) {
        setRegistration(
          caught instanceof AccessRequestError ? caught.registration : accessRegistration('login'),
        );
        setError(
          caught instanceof AccessRequestError && caught.code === 'LOGIN_REJECTED'
            ? '访问口令未通过验证，请重新输入。'
            : caught instanceof AccessRequestError && caught.code === 'RATE_LIMITED'
              ? '尝试过于频繁，请稍后再试。'
              : '登录结果未能确认。私有内容仍已锁定，可重新核验会话。',
        );
      }
    } finally {
      if (mounted.current && operation.current === own) {
        setSubmitting(false);
        setPassword('');
      }
    }
  }

  async function logout() {
    const token = admission.current?.lease.csrfToken ?? logoutToken.current;
    if (!token) return;
    logoutToken.current = token;
    const own = ++operation.current;
    discard(admission.current);
    admission.current = null;
    setPassword('');
    setError('');
    setView('logging_out');
    setRegistration(null);
    try {
      const received = await logoutAccess(token);
      if (!mounted.current || operation.current !== own) return;
      setRegistration(received.registration);
      logoutToken.current = null;
      setNotice('退出已确认，本页私有内容已清除。');
      setView('anonymous');
    } catch (caught) {
      if (!mounted.current || operation.current !== own) return;
      setRegistration(
        caught instanceof AccessRequestError ? caught.registration : accessRegistration('logout'),
      );
      setNotice('本页私有内容已清除，但服务端退出尚未确认。请重新核验或再次退出。');
      setView('logout_unknown');
    }
  }

  const current = admission.current;
  if (view === 'authenticated' && current)
    return (
      <AccessContext.Provider value={{ logout: () => void logout(), registration }}>
        <QueryClientProvider client={current.client}>
          <AccessRegistrationNotice registration={registration} authenticated />
          {children}
        </QueryClientProvider>
      </AccessContext.Provider>
    );

  const busy = view === 'checking' || view === 'logging_out';
  return (
    <main className="access-page">
      <div className="access-wordmark">
        <TrendingUp size={24} />
        <span>
          策略观察台<small>LAICAI / PRIVATE WORKSPACE</small>
        </span>
      </div>
      <section
        className="access-card"
        aria-labelledby="access-title"
        aria-busy={busy || submitting}
      >
        <div className="access-emblem">
          <LockKeyhole size={24} strokeWidth={1.6} />
        </div>
        <p className="access-eyebrow">只属于你的研究空间</p>
        <h1 id="access-title">
          {view === 'logging_out' ? '正在确认退出' : busy ? '正在核验访问' : '欢迎回到观察台'}
        </h1>
        <p className="access-intro">
          以清晰的依据，做从容的判断。
          <br />
          请输入单用户访问口令，继续你的研究。
        </p>
        {busy && (
          <p className="access-status" role="status">
            <LoaderCircle className="access-spinner" size={18} />
            {view === 'logging_out'
              ? '私有内容已收起，等待服务端确认。'
              : '正在与当前服务核验会话…'}
          </p>
        )}
        {notice && (
          <p className="access-notice" role="status">
            {notice}
          </p>
        )}
        {error && (
          <p className="access-error" role="alert">
            {error}
          </p>
        )}
        <AccessRegistrationNotice registration={registration} />
        {view === 'anonymous' && (
          <form method="post" action="/api/v1/auth/login" onSubmit={(event) => void login(event)}>
            <label htmlFor="access-password">访问口令</label>
            <input
              id="access-password"
              name="password"
              type="password"
              autoComplete="current-password"
              value={password}
              maxLength={1024}
              required
              disabled={submitting}
              onChange={(event) => setPassword(event.target.value)}
            />
            <Button type="submit" disabled={submitting || !password}>
              {submitting ? (
                <>
                  <LoaderCircle className="access-spinner" size={17} />
                  正在验证
                </>
              ) : (
                <>
                  进入观察台
                  <ArrowRight size={17} />
                </>
              )}
            </Button>
          </form>
        )}
        {!busy && (
          <div className="access-secondary-actions">
            <Button
              variant="ghost"
              disabled={submitting}
              onClick={() => void check(view === 'logout_unknown' || view === 'logout_present')}
            >
              重新核验会话
            </Button>
            {(view === 'logout_unknown' || view === 'logout_present') && logoutToken.current && (
              <Button variant="outline" onClick={() => void logout()}>
                再次退出
              </Button>
            )}
          </div>
        )}
        <p className="access-caution">
          已提交的操作不会因退出或会话失效而撤回。登录后请先核对结果，不要重复提交。
        </p>
      </section>
      <p className="access-footnote">
        <ShieldCheck size={15} />
        口令与会话令牌不会写入页面存储。访问验证不授予交易或数据使用许可。
      </p>
    </main>
  );
}
