import { TriangleExclamationPoint } from 'lucide-react';
import type { ReactNode } from 'react';

export function Page({ title, subtitle, actions, children }: { title: string; subtitle: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <div className="content">
      <div className="page-title">
        <div>
          <p className="eyebrow">RENEWABLE ENERGY INTELLIGENCE</p>
          <h1>{title}</h1>
          <p className="muted">{subtitle}</p>
        </div>
        {actions}
      </div>
      {children}
    </div>
  );
}

export function Panel({ title, subtitle, children }: { title: string; subtitle?: ReactNode; children: ReactNode }) {
  return (
    <section className="panel">
      <div className="panel-heading"><div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div></div>
      {children}
    </section>
  );
}

export function Metric({ label, value, detail, icon }: { label: string; value: string; detail?: string; icon: ReactNode }) {
  return (
    <article className="metric">
      <div className="metric-top"><span>{label}</span><span className="metric-icon">{icon}</span></div>
      <strong>{value}</strong>
      {detail && <small>{detail}</small>}
    </article>
  );
}

export function ErrorBox({ error }: { error: string }) {
  return error ? <div className="error" role="alert"><TriangleExclamationPoint size={18} />{error}</div> : null;
}

/** External link: always a new tab without referrer/opener. */
export function ExtLink({ href, className, children }: { href: string; className?: string; children: ReactNode }) {
  return <a href={href} className={className} target="_blank" rel="noopener noreferrer">{children}</a>;
}

/** Shared recharts tooltip styling that follows the platform's light/dark tokens. */
export const tooltipProps = {
  contentStyle: { background: 'var(--surface)', border: '1px solid var(--border)', borderRadius: 8, color: 'var(--text)', fontSize: 12 },
  labelStyle: { color: 'var(--text-2)' },
  cursor: { fill: 'rgba(127, 127, 127, 0.12)' },
} as const;

export const dash = (value: unknown, unit = '') => (value == null || value === '' ? '—' : `${String(value)}${unit}`);
