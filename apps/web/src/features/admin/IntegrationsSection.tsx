import { KeyRound, Mail, RotateCcw, Save } from 'lucide-react';
import { useEffect, useState } from 'react';
import { Alert } from '../../shared/ui/Alert';
import { errorText } from '../../shared/lib/format';
import { adminApi, type ConfigField, type ConfigSection } from './api';

const SOURCE_LABEL: Record<ConfigField['source'], string> = {
  portal: 'Set here', env: 'From server file', default: 'Not set',
};

/**
 * Admin → Integrations: email, sign-in, notifications, call relay, weather.
 * Saved values are encrypted on the server. Secrets are write-only: once saved they are never shown again,
 * only "••••" and their last 4 characters.
 */
export function IntegrationsSection() {
  const [sections, setSections] = useState<ConfigSection[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => { adminApi.config().then(setSections).catch((e) => setError(errorText(e))); }, []);

  if (error && !sections) return <Alert kind="error">{error}</Alert>;
  if (!sections) return <div className="spinner" role="status" aria-label="Loading" />;
  return (
    <div className="admin-integrations">
      <p className="text-2">Settings saved here are encrypted on the server and take effect within seconds — no restart.
        Secret values can't be viewed again after saving, only replaced.</p>
      {sections.map((s) => <SectionCard key={s.section} section={s} onChange={setSections} />)}
    </div>
  );
}

function SectionCard({ section, onChange }: { section: ConfigSection; onChange: (s: ConfigSection[]) => void }) {
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [editingSecret, setEditingSecret] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ kind: 'success' | 'error' | 'info'; text: string } | null>(null);

  const changed = Object.keys(draft).length > 0;
  const run = async (fn: () => Promise<ConfigSection[]>, done: string) => {
    setBusy(true); setMessage(null);
    try {
      onChange(await fn());
      setDraft({}); setEditingSecret({});
      setMessage({ kind: 'success', text: done });
    } catch (e) {
      setMessage({ kind: 'error', text: errorText(e) });
    } finally { setBusy(false); }
  };
  const testEmail = async () => {
    setBusy(true); setMessage(null);
    try {
      const r = await adminApi.testEmail();
      setMessage(r.ok ? { kind: 'success', text: `Test email sent to ${r.sent_to}. Check the inbox (and spam).` }
        : { kind: 'error', text: r.error });
    } catch (e) { setMessage({ kind: 'error', text: errorText(e) }); } finally { setBusy(false); }
  };

  return (
    <section className="card admin-config-card">
      <div className="card-header">
        <span className="card-icon"><KeyRound size={18} /></span>
        <div><h2>{section.title}</h2><p className="small text-3">{section.intro}</p></div>
      </div>
      <div className="card-body">
        {section.fields.map((f) => (
          <Field key={f.key} field={f} value={draft[f.key]} editing={!!editingSecret[f.key]}
            onEdit={() => setEditingSecret({ ...editingSecret, [f.key]: true })}
            onInput={(v) => setDraft({ ...draft, [f.key]: v })}
            onClear={() => void run(() => adminApi.clearConfig(f.key), `${f.label} cleared.`)} busy={busy} />
        ))}
        {message && <Alert kind={message.kind}>{message.text}</Alert>}
        <div className="row-wrap">
          <button className="btn btn-primary" disabled={!changed || busy}
            onClick={() => void run(() => adminApi.saveConfig(draft), `${section.title} saved.`)}><Save size={16} /> Save</button>
          {section.section === 'email' && <button className="btn btn-secondary" disabled={busy || changed} onClick={() => void testEmail()}
            title={changed ? 'Save first' : undefined}><Mail size={16} /> Send test email</button>}
          {section.section === 'push' && <button className="btn btn-secondary" disabled={busy}
            onClick={() => void run(() => adminApi.generateConfig('vapid'), 'New Web Push keys created. Browsers re-subscribe automatically on their next visit.')}>
            <KeyRound size={16} /> Generate Web Push keys</button>}
          {section.section === 'calls' && <button className="btn btn-secondary" disabled={busy}
            onClick={() => void run(() => adminApi.generateConfig('turn-secret'), 'New relay secret created. Put the same value on the relay server.')}>
            <KeyRound size={16} /> Generate relay secret</button>}
        </div>
      </div>
    </section>
  );
}

function Field({ field: f, value, editing, onEdit, onInput, onClear, busy }: {
  field: ConfigField; value: string | undefined; editing: boolean; busy: boolean;
  onEdit: () => void; onInput: (v: string) => void; onClear: () => void;
}) {
  const id = `cfg-${f.key}`;
  const badge = <span className={`badge ${f.source === 'portal' ? 'badge-success' : f.source === 'env' ? 'badge-warning' : ''}`}>{SOURCE_LABEL[f.source]}</span>;
  const showSecretInput = f.secret && (editing || !f.has_value);
  return (
    <div className="admin-config-field">
      <label htmlFor={id} className="admin-config-label">{f.label} {badge}</label>
      {f.secret && !showSecretInput ? (
        <div className="row-wrap">
          <code className="admin-secret-preview" aria-label={`${f.label} is set`}>{f.preview || '••••'}</code>
          <button className="btn btn-sm btn-ghost" onClick={onEdit} disabled={busy}>Replace</button>
        </div>
      ) : f.kind === 'choice' ? (
        <select id={id} className="input" value={value ?? f.value ?? ''} onChange={(e) => onInput(e.target.value)}>
          {f.choices.map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
      ) : f.kind === 'textarea' ? (
        <textarea id={id} className="input" rows={4} spellCheck={false} autoComplete="off" value={value ?? ''}
          placeholder={f.secret ? 'Paste the new value' : ''} onChange={(e) => onInput(e.target.value)} />
      ) : (
        <input id={id} className="input" type={f.secret ? 'password' : 'text'} autoComplete={f.secret ? 'new-password' : 'off'}
          spellCheck={false} value={value ?? (f.secret ? '' : f.value ?? '')} placeholder={f.secret ? 'Enter the new value' : ''}
          onChange={(e) => onInput(e.target.value)} />
      )}
      {f.help && <p className="hint">{f.help}</p>}
      {f.source === 'portal' && <button className="link admin-config-clear" onClick={onClear} disabled={busy}>
        <RotateCcw size={12} /> Clear (use {f.secret ? 'server file / nothing' : 'server file or default'})</button>}
    </div>
  );
}
