import type { AccessRegistration } from './access-api';
import './access-audit-registration.css';

export function AccessRegistrationNotice({
  registration,
  authenticated = false,
  compact = false,
}: {
  registration: AccessRegistration | null;
  authenticated?: boolean;
  compact?: boolean;
}) {
  if (!registration || (authenticated && registration.status === 'recorded')) return null;
  const action = registration.action === 'login' ? '登录' : '退出';
  const result =
    registration.status === 'recorded'
      ? '已确认登记'
      : registration.status === 'read_only'
        ? '因只读模式未登记'
        : '登记未确认';
  return (
    <p
      className={`access-registration-notice${authenticated ? ' access-registration-resident' : ''}`}
      role={compact ? undefined : 'status'}
    >
      {authenticated
        ? `访问已验证；本次${action}记录${result}，工作区仍可使用。`
        : `本次${action}记录：${result}。`}
    </p>
  );
}
