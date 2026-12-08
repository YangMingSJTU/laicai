import { AlertCircle, Database, LoaderCircle, RefreshCw } from 'lucide-react';
import type { ReactNode } from 'react';
import { Button } from '../components/ui/button';

export function WorkspaceNotice({
  title,
  children,
  error = false,
  pending = false,
  retry,
}: {
  title: string;
  children: ReactNode;
  error?: boolean;
  pending?: boolean;
  retry?: () => void;
}) {
  const Icon = pending ? LoaderCircle : error ? AlertCircle : Database;
  return (
    <div
      className={`sw-notice ${error ? 'sw-notice-error' : ''}`}
      role={error ? 'alert' : 'status'}
    >
      <Icon size={19} className={pending ? 'spin' : undefined} />
      <div>
        <h3>{title}</h3>
        <p>{children}</p>
        {retry && (
          <Button variant="link" size="small" onClick={retry} disabled={pending}>
            <RefreshCw size={13} /> 重试此区块
          </Button>
        )}
      </div>
    </div>
  );
}

export function WorkspaceSection({
  number,
  title,
  description,
  children,
  actions,
}: {
  number?: string;
  title: string;
  description: string;
  children: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <section className="panel sw-panel" aria-label={title}>
      <div className="sw-section-heading">
        <div>
          <h2>
            {number && <span className="sw-section-number">{number}</span>}
            {title}
          </h2>
          <p>{description}</p>
        </div>
        {actions}
      </div>
      {children}
    </section>
  );
}

export function ReadonlyFields({ fields }: { fields: [string, ReactNode][] }) {
  return (
    <dl className="sw-readonly-grid">
      {fields.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}
