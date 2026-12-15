/**
 * Settings section: AI assistants this user connected to our MCP server, and "ring my device" requests
 * from them waiting for the user's decision. Hidden when the MCP server is off and nothing is connected.
 */
import { BellRing, Bot } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import { ApiError } from '../../shared/api/client';
import { Alert } from '../../shared/ui/Alert';
import { Modal } from '../../shared/ui/Modal';
import { errorText, formatTime } from '../../shared/lib/format';
import { mcpApi, type Connection, type Connections, type RingRequest } from './api';
import './mcp.css';

const REFRESH_MS = 20_000; // ring requests expire after 10 minutes; check now and then while Settings is open
const ago = (iso: string | null) => (iso ? formatTime(Date.parse(iso)) : 'Never');

export function ConnectedApps() {
  const [data, setData] = useState<Connections | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [revoking, setRevoking] = useState<Connection | null>(null);

  const load = useCallback(() => {
    mcpApi.connections().then(setData).catch(() => undefined);  // optional section: stay quiet if it can't load
  }, []);

  useEffect(() => {
    load();
    const timer = window.setInterval(() => { if (document.visibilityState === 'visible') load(); }, REFRESH_MS);
    window.addEventListener('focus', load);
    return () => { window.clearInterval(timer); window.removeEventListener('focus', load); };
  }, [load]);

  const run = async (key: string, fn: () => Promise<unknown>, done: string) => {
    setBusy(key); setError(''); setNotice('');
    try { await fn(); setNotice(done); } catch (e) {
      setError(e instanceof ApiError && e.code === 'ring_request_closed' ? 'That request was already handled or has expired.' : errorText(e));
    } finally { setBusy(null); load(); }
  };

  const decideRing = (r: RingRequest, approve: boolean) => void run(r.id,
    () => (approve ? mcpApi.approveRing(r.id) : mcpApi.denyRing(r.id)),
    approve ? `Ringing “${r.device_name}”.` : 'Request declined. Nothing rang.');

  const revoke = (c: Connection) => {
    setRevoking(null);
    void run(c.id, () => mcpApi.revoke(c.id), `“${c.client_name}” was disconnected.`);
  };

  if (!data || (!data.enabled && data.connections.length === 0 && data.ring_requests.length === 0)) return null;

  return (
    <section className="card">
      <div className="card-header">
        <span className="card-icon"><Bot size={18} /></span>
        <div><h2>Connected apps</h2><p className="small text-3">AI assistants you allowed to use your ForYou account</p></div>
      </div>
      <div className="card-body">
        {!data.enabled && <Alert kind="info">The administrator has turned connected apps off for now. They can't use your account until it's back on.</Alert>}
        {error && <Alert kind="error">{error}</Alert>}
        {notice && <Alert kind="success">{notice}</Alert>}

        {data.ring_requests.map((r) => (
          <div key={r.id} className="mcp-ring" role="group" aria-label="Ring request">
            <span className="card-icon"><BellRing size={18} /></span>
            <div className="grow">
              <div className="small"><strong className="mcp-break">{r.client_name}</strong> wants to ring <strong className="mcp-break">{r.device_name}</strong> for {r.seconds} seconds.</div>
              <div className="xs text-3">Asked {ago(r.created_at)} · expires {new Date(r.expires_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</div>
            </div>
            <div className="row-wrap mcp-ring-actions">
              <button className="btn btn-sm btn-ghost" disabled={busy === r.id} onClick={() => decideRing(r, false)}>Decline</button>
              <button className="btn btn-sm btn-primary" disabled={busy === r.id} onClick={() => decideRing(r, true)}>Approve</button>
            </div>
          </div>
        ))}

        {data.connections.length === 0 ? (
          <p className="hint">No apps connected. When an AI assistant asks to use ForYou, you choose what it may see, and it appears here.</p>
        ) : (
          <div>
            {data.connections.map((c) => (
              <div key={c.id} className="session-row mcp-connection">
                <span className="session-icon"><Bot size={18} /></span>
                <div className="grow">
                  <strong className="small mcp-break">{c.client_name}</strong>
                  <div className="xs text-3">Connected {ago(c.created_at)} · Last used {ago(c.last_used_at)}</div>
                  <ul className="mcp-perms">
                    {c.scopes.map((s) => (
                      <li key={s.scope} className="xs text-2">{s.label}{s.sensitive && <span className="badge badge-warning mcp-badge">Sensitive</span>}</li>
                    ))}
                  </ul>
                </div>
                <button className="btn btn-sm btn-danger-ghost" disabled={busy === c.id} onClick={() => setRevoking(c)}>Revoke</button>
              </div>
            ))}
          </div>
        )}
        <p className="hint">App names are chosen by the apps themselves. Connected apps can never read your messages or contacts, or lock or erase a device.</p>
      </div>

      {revoking && (
        <Modal title={`Disconnect “${revoking.client_name}”?`} icon={<Bot size={18} />} onClose={() => setRevoking(null)} footer={<>
          <button className="btn btn-ghost" onClick={() => setRevoking(null)}>Cancel</button>
          <button className="btn btn-danger" onClick={() => revoke(revoking)}>Revoke</button>
        </>}>
          <p className="text-2">It loses access right away. You can connect it again from the assistant later.</p>
        </Modal>
      )}
    </section>
  );
}
