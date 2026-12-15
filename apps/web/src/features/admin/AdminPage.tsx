import { KeyRound, LogOut, Search, ShieldCheck, ToggleLeft, UserX, Users, ScrollText, LifeBuoy, Plug, SlidersHorizontal } from 'lucide-react';
import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { ApiError } from '../../shared/api/client';
import { adminApi, type AdminSecurityStatus, type AdminUser, type AuditPage, type FeatureRow, type UsersPage } from './api';
import { IntegrationsSection } from './IntegrationsSection';
import { Alert } from '../../shared/ui/Alert';
import { Modal } from '../../shared/ui/Modal';
import { Toggle } from '../../shared/ui/Toggle';
import { McpPanel } from '../mcp/admin/McpPanel';
import { SupportCasesPanel } from '../support/admin/SupportCasesPanel';
import { errorText } from '../../shared/lib/format';

type Section = 'features' | 'integrations' | 'users' | 'support' | 'mcp' | 'audit' | 'security';
const SECTIONS: { id: Section; label: string; Icon: typeof Users }[] = [
  { id: 'features', label: 'Features', Icon: ToggleLeft },
  { id: 'integrations', label: 'Integrations', Icon: SlidersHorizontal },
  { id: 'users', label: 'Users', Icon: Users },
  { id: 'support', label: 'Support cases', Icon: LifeBuoy },
  { id: 'mcp', label: 'MCP server', Icon: Plug },
  { id: 'audit', label: 'Audit log', Icon: ScrollText },
  { id: 'security', label: 'Security', Icon: ShieldCheck },
];

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : '—');

/** Admin console. Each session needs an authenticator code, or the password when two-step is off. */
export function AdminPage() {
  const [gate, setGate] = useState<AdminSecurityStatus | null>(null);
  const [error, setError] = useState('');
  const [section, setSection] = useState<Section>('features');

  const refreshGate = useCallback(() => {
    adminApi.twoStepStatus().then(setGate).catch((e) => setError(errorText(e)));
  }, []);
  useEffect(refreshGate, [refreshGate]);

  if (error) return <div className="admin"><Alert kind="error">{error}</Alert></div>;
  if (!gate) return <div className="module-loading"><div className="spinner" role="status" aria-label="Loading" /></div>;
  if (!gate.verified) return <div className="admin">{gate.password_unlock
    ? <PasswordUnlockGate onDone={refreshGate} />
    : <TwoStepGate enabled={gate.enabled} canSetup={gate.can_setup} onDone={refreshGate} />}</div>;

  return (
    <div className="admin">
      <header className="admin-head">
        <div>
          <p className="eyebrow">Platform admin</p>
          <h1>Admin console</h1>
          <p className="text-2">Every change here is recorded in the audit log. Message content and device locations are never shown.</p>
        </div>
      </header>
      <nav className="admin-tabs" aria-label="Admin sections">
        {SECTIONS.map(({ id, label, Icon }) => (
          <button key={id} className={`admin-tab ${section === id ? 'active' : ''}`} aria-current={section === id ? 'page' : undefined}
            onClick={() => setSection(id)}><Icon size={16} /> {label}</button>
        ))}
      </nav>
      <section className="admin-body">
        {section === 'features' && <FeaturesSection />}
        {section === 'integrations' && <IntegrationsSection />}
        {section === 'users' && <UsersSection />}
        {section === 'support' && <SupportCasesPanel />}
        {section === 'mcp' && <McpPanel />}
        {section === 'audit' && <AuditSection />}
        {section === 'security' && <SecuritySection status={gate} onChanged={refreshGate} />}
      </section>
    </div>
  );
}

// ---------------------------------------------------------------- authenticator gate
function TwoStepGate({ enabled, canSetup, onDone }: { enabled: boolean; canSetup: boolean; onDone: () => void }) {
  const [setup, setSetup] = useState<{ secret: string; uri: string; qr: string } | null>(null);
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const start = async () => {
    setError('');
    try { setSetup(await adminApi.twoStepSetup()); } catch (e) { setError(errorText(e)); }
  };
  const verify = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true); setError('');
    try { await adminApi.twoStepVerify(code); onDone(); } catch (err) {
      setError(err instanceof ApiError && err.code === 'bad_totp' ? 'That code is incorrect or already used. Wait for the next code and try again.' : errorText(err));
      setCode('');
    } finally { setBusy(false); }
  };

  const grouped = setup?.secret.replace(/(.{4})/g, '$1 ').trim();
  return (
    <div className="card admin-gate">
      <div className="card-header">
        <span className="card-icon"><ShieldCheck size={18} /></span>
        <div><h2>{enabled ? 'Confirm it’s you' : 'Set up two-step sign-in'}</h2>
          <p className="small text-3">The admin console needs a code from an authenticator app</p></div>
      </div>
      <div className="card-body">
        {!enabled && canSetup && !setup && (
          <>
            <p className="text-2">Install an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password…). Then add this account to it. This protects the platform even if your password leaks.</p>
            <div><button className="btn btn-primary" onClick={() => void start()}><KeyRound size={16} /> Start setup</button></div>
          </>
        )}
        {setup && (
          <>
            <p className="text-2">Scan this QR code with your authenticator app, then enter the 6-digit code it shows.</p>
            <img className="admin-qr" src={setup.qr} alt="Authenticator setup QR code" />
            <p className="text-2">If you can’t scan it, enter this setup key manually:</p>
            <code className="admin-secret" aria-label="Setup key">{grouped}</code>
            <p className="hint">This key is shown only during setup. Keep it private.</p>
          </>
        )}
        {(enabled || setup) && (
          <form className="row admin-code" onSubmit={(e) => void verify(e)}>
            <input className="input" inputMode="numeric" autoComplete="one-time-code" maxLength={6} placeholder="6-digit code"
              value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))} aria-label="Authenticator code" autoFocus />
            <button className="btn btn-primary" disabled={busy || code.length !== 6}>{busy ? 'Checking…' : 'Confirm'}</button>
          </form>
        )}
        {error && <Alert kind="error">{error}</Alert>}
      </div>
    </div>
  );
}

function PasswordUnlockGate({ onDone }: { onDone: () => void }) {
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setError('');
    try { await adminApi.unlockPassword(password); onDone(); }
    catch (err) { setError(errorText(err)); setPassword(''); }
    finally { setBusy(false); }
  };
  return <div className="card admin-gate"><div className="card-header"><span className="card-icon"><KeyRound size={18} /></span>
    <div><h2>Unlock admin console</h2><p className="small text-3">Two-step sign-in is off. Confirm with your account password.</p></div></div>
    <div className="card-body"><form className="stack" onSubmit={(e) => void submit(e)}>
      <input className="input" type="password" autoComplete="current-password" value={password}
        onChange={(e) => setPassword(e.target.value)} aria-label="Account password" required />
      <button className="btn btn-primary" disabled={busy || !password}>{busy ? 'Checking…' : 'Unlock'}</button>
    </form>{error && <Alert kind="error">{error}</Alert>}</div></div>;
}

function SecuritySection({ status, onChanged }: { status: AdminSecurityStatus; onChanged: () => void }) {
  const [setup, setSetup] = useState<{ secret: string; uri: string; qr: string } | null>(null);
  const [code, setCode] = useState('');
  const [disableOpen, setDisableOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const beginSetup = async () => {
    setError(''); setNotice('');
    try { setSetup(await adminApi.twoStepSetup()); } catch (e) { setError(errorText(e)); }
  };
  const enable = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setError('');
    try { await adminApi.twoStepVerify(code); setSetup(null); setCode(''); setNotice('Two-step sign-in is on.'); onChanged(); }
    catch (e) { setError(errorText(e)); setCode(''); }
    finally { setBusy(false); }
  };
  const disable = async () => {
    setBusy(true); setError('');
    try { await adminApi.twoStepDisable(code); setDisableOpen(false); setCode(''); setSetup(null); setNotice('Two-step sign-in is off.'); onChanged(); }
    catch (e) { setError(errorText(e)); setCode(''); }
    finally { setBusy(false); }
  };

  const grouped = setup?.secret.replace(/(.{4})/g, '$1 ').trim();
  return <div className="card"><div className="card-body">
    <h2>Admin sign-in</h2>
    <p className="text-2">Two-step sign-in is {status.enabled ? 'on' : 'off'}. {status.two_step_required
      ? 'The server requires it, so it can’t be turned off here.'
      : 'When it is off, the admin console unlocks with your account password.'}</p>
    <p className="hint">The console locks after {status.idle_minutes} minutes of inactivity. Unlocks and security changes are audited and emailed to the admin.</p>
    {error && <Alert kind="error">{error}</Alert>}{notice && <Alert kind="success">{notice}</Alert>}
    {status.enabled ? <Toggle label="Two-step sign-in" hint="Require a current authenticator code to unlock the console."
      checked={status.enabled} disabled={status.two_step_required} onChange={() => setDisableOpen(true)} />
      : <Toggle label="Two-step sign-in" hint={status.two_step_required ? 'Required by server configuration.' : 'Use an authenticator app in addition to your password.'}
        checked={false} disabled={status.two_step_required || !status.can_setup || !!setup} onChange={(v) => { if (v) void beginSetup(); }} />}
    {setup && <div className="admin-security-setup">
      <p className="text-2">Scan this QR code with Google Authenticator or another authenticator app. Enter the 6-digit code to turn two-step sign-in on.</p>
      <img className="admin-qr" src={setup.qr} alt="Authenticator setup QR code" />
      <p className="text-2">Manual setup key:</p><code className="admin-secret">{grouped}</code>
      <form className="row admin-code" onSubmit={(e) => void enable(e)}>
        <input className="input" inputMode="numeric" autoComplete="one-time-code" maxLength={6} placeholder="6-digit code"
          value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))} aria-label="Authenticator code" />
        <button className="btn btn-primary" disabled={busy || code.length !== 6}>{busy ? 'Checking…' : 'Turn on'}</button>
        <button type="button" className="btn btn-ghost" onClick={() => { setSetup(null); setCode(''); }}>Cancel</button>
      </form>
    </div>}
  </div>
  {disableOpen && <Modal title="Turn off two-step sign-in?" icon={<ShieldCheck size={18} />} onClose={() => { setDisableOpen(false); setCode(''); }} footer={<>
    <button className="btn btn-ghost" onClick={() => { setDisableOpen(false); setCode(''); }}>Cancel</button>
    <button className="btn btn-danger" disabled={busy || code.length !== 6} onClick={() => void disable()}>{busy ? 'Checking…' : 'Turn off'}</button>
  </>}><p className="text-2">Enter the current 6-digit authenticator code to turn it off. The console will use your account password next time it locks.</p>
    <input className="input" inputMode="numeric" autoComplete="one-time-code" maxLength={6} placeholder="6-digit code"
      value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))} aria-label="Current authenticator code" />
    {error && <Alert kind="error">{error}</Alert>}</Modal>}
  </div>;
}

// ---------------------------------------------------------------- features
function FeaturesSection() {
  const [rows, setRows] = useState<FeatureRow[] | null>(null);
  const [error, setError] = useState('');
  const [confirmOff, setConfirmOff] = useState<FeatureRow | null>(null);
  useEffect(() => { adminApi.features().then(setRows).catch((e) => setError(errorText(e))); }, []);

  const set = async (row: FeatureRow, enabled: boolean) => {
    setError('');
    try { setRows(await adminApi.setFeature(row.key, enabled)); } catch (e) { setError(errorText(e)); }
  };

  return (
    <div className="card">
      <div className="card-body">
        <p className="text-2">Turning a service off hides it for every user right away and blocks its API. Data is kept; turning it back on restores everything.</p>
        {error && <Alert kind="error">{error}</Alert>}
        {!rows ? <div className="spinner" role="status" aria-label="Loading" /> : rows.map((row) => (
          <Toggle key={row.key} label={row.label} hint={row.description} checked={row.enabled}
            onChange={(v) => (v ? void set(row, true) : setConfirmOff(row))} />
        ))}
      </div>
      {confirmOff && (
        <Modal title={`Turn off ${confirmOff.label}?`} icon={<ToggleLeft size={18} />} onClose={() => setConfirmOff(null)} footer={<>
          <button className="btn btn-ghost" onClick={() => setConfirmOff(null)}>Cancel</button>
          <button className="btn btn-danger" onClick={() => { void set(confirmOff, false); setConfirmOff(null); }}>Turn off</button>
        </>}>
          <p className="text-2">All users lose access to {confirmOff.label} immediately (within a few seconds on every server). Their data stays and comes back when you turn it on again.</p>
        </Modal>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- users
function UsersSection() {
  const [q, setQ] = useState('');
  const [page, setPage] = useState(0);
  const [data, setData] = useState<UsersPage | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [suspending, setSuspending] = useState<AdminUser | null>(null);

  const load = useCallback(async (query: string, p: number) => {
    try { setData(await adminApi.users(query, p)); setError(''); } catch (e) { setError(errorText(e)); }
  }, []);
  useEffect(() => { const t = window.setTimeout(() => void load(q, page), 250); return () => window.clearTimeout(t); }, [q, page, load]);

  const act = async (fn: () => Promise<unknown>, done: string) => {
    setError(''); setNotice('');
    try { await fn(); setNotice(done); await load(q, page); } catch (e) { setError(errorText(e)); }
  };
  const pages = data ? Math.max(1, Math.ceil(data.total / data.size)) : 1;

  return (
    <div className="card">
      <div className="card-body">
        <label className="admin-search"><Search size={16} />
          <input className="input" placeholder="Search username or email" value={q} maxLength={100}
            onChange={(e) => { setQ(e.target.value); setPage(0); }} aria-label="Search users" />
        </label>
        {error && <Alert kind="error">{error}</Alert>}
        {notice && <Alert kind="success">{notice}</Alert>}
        {!data ? <div className="spinner" role="status" aria-label="Loading" /> : (
          <>
            <p className="hint">{data.total} account{data.total === 1 ? '' : 's'}</p>
            <div className="admin-table-wrap">
              <table className="admin-table">
                <thead><tr><th>User</th><th>Joined</th><th>Last active</th><th>Usage</th><th>Status</th><th aria-label="Actions" /></tr></thead>
                <tbody>
                  {data.users.map((u) => (
                    <tr key={u.id}>
                      <td data-label="User"><strong>{u.username}</strong>{u.role === 'admin' && <span className="badge badge-brand">admin</span>}
                        <div className="hint">{u.email ?? 'no email'}{u.email && !u.email_verified ? ' · unverified' : ''}</div></td>
                      <td data-label="Joined">{new Date(u.created_at).toLocaleDateString()}</td>
                      <td data-label="Last active">{when(u.last_active_at)}</td>
                      <td data-label="Usage" className="hint">{u.sessions} sign-in{u.sessions === 1 ? '' : 's'} · {u.devices} device{u.devices === 1 ? '' : 's'} · {u.messages_30d} msgs/30d</td>
                      <td data-label="Status">{u.suspended_at ? <span className="badge badge-danger" title={u.suspend_reason}>suspended</span> : <span className="badge badge-success">active</span>}</td>
                      <td className="admin-actions">
                        {u.role !== 'admin' && (u.suspended_at
                          ? <button className="btn btn-sm btn-ghost" onClick={() => void act(() => adminApi.unsuspend(u.id), `${u.username} can sign in again.`)}>Unsuspend</button>
                          : <>
                            <button className="btn btn-sm btn-ghost" onClick={() => void act(() => adminApi.signOut(u.id), `${u.username} was signed out everywhere.`)}><LogOut size={14} /> Sign out</button>
                            <button className="btn btn-sm btn-danger" onClick={() => setSuspending(u)}><UserX size={14} /> Suspend</button>
                          </>)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {pages > 1 && (
              <div className="admin-pager">
                <button className="btn btn-sm btn-ghost" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
                <span className="hint">Page {page + 1} of {pages}</span>
                <button className="btn btn-sm btn-ghost" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>Next</button>
              </div>
            )}
          </>
        )}
      </div>
      {suspending && <SuspendModal user={suspending} onClose={() => setSuspending(null)}
        onConfirm={(reason) => { setSuspending(null); void act(() => adminApi.suspend(suspending.id, reason), `${suspending.username} is suspended and was signed out.`); }} />}
    </div>
  );
}

function SuspendModal({ user, onClose, onConfirm }: { user: AdminUser; onClose: () => void; onConfirm: (reason: string) => void }) {
  const [reason, setReason] = useState('');
  return (
    <Modal title={`Suspend ${user.username}?`} icon={<UserX size={18} />} onClose={onClose} footer={<>
      <button className="btn btn-ghost" onClick={onClose}>Cancel</button>
      <button className="btn btn-danger" onClick={() => onConfirm(reason.trim())}>Suspend</button>
    </>}>
      <p className="text-2">They're signed out on every device now and can't sign in until you unsuspend them. Their data is kept.</p>
      <label className="field">Reason (kept in the audit log)
        <input className="input" maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} />
      </label>
    </Modal>
  );
}

// ---------------------------------------------------------------- audit log
const ACTION_LABEL: Record<string, string> = {
  'admin.created': 'Admin account created', 'admin.granted': 'Admin rights granted', 'admin.revoked': 'Admin rights removed',
  'admin.two_step_enabled': 'Admin two-step sign-in set up', 'admin.signed_in': 'Admin opened the console',
  'admin.two_step_disabled': 'Admin two-step sign-in turned off',
  'feature.on': 'Feature turned on', 'feature.off': 'Feature turned off',
  'user.suspended': 'User suspended', 'user.unsuspended': 'User unsuspended', 'user.signed_out': 'User signed out everywhere',
};

function AuditSection() {
  const [page, setPage] = useState(0);
  const [data, setData] = useState<AuditPage | null>(null);
  const [error, setError] = useState('');
  useEffect(() => { adminApi.audit(page).then(setData).catch((e) => setError(errorText(e))); }, [page]);
  const pages = data ? Math.max(1, Math.ceil(data.total / data.size)) : 1;
  return (
    <div className="card">
      <div className="card-body">
        <p className="text-2">An append-only record of admin and support actions. Entries can't be edited or deleted — not even directly in the database.</p>
        {error && <Alert kind="error">{error}</Alert>}
        {!data ? <div className="spinner" role="status" aria-label="Loading" /> : (
          <>
            <div className="admin-table-wrap">
              <table className="admin-table">
                <thead><tr><th>When</th><th>Who</th><th>What</th><th>Target</th><th>From</th></tr></thead>
                <tbody>
                  {data.entries.map((e) => (
                    <tr key={e.id}>
                      <td data-label="When">{when(e.at)}</td>
                      <td data-label="Who">{e.actor}</td>
                      <td data-label="What">{ACTION_LABEL[e.action] ?? e.action}
                        {Object.keys(e.details).length > 0 && <div className="hint">{Object.entries(e.details).map(([k, v]) => `${k}: ${String(v)}`).join(' · ')}</div>}</td>
                      <td data-label="Target" className="hint">{e.target_type ? `${e.target_type} ${e.target_id}` : '—'}</td>
                      <td data-label="From" className="hint">{e.ip || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {data.entries.length === 0 && <p className="hint">No entries yet.</p>}
            {pages > 1 && (
              <div className="admin-pager">
                <button className="btn btn-sm btn-ghost" disabled={page === 0} onClick={() => setPage(page - 1)}>Newer</button>
                <span className="hint">Page {page + 1} of {pages}</span>
                <button className="btn btn-sm btn-ghost" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>Older</button>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
