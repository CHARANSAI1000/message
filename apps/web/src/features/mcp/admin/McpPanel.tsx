/**
 * Admin console section "MCP server": our MCP server (address, on/off state, tool switches, connected AI
 * apps) and the outside MCP servers the platform may use later.
 *
 * Text that came from outside servers (tool names and descriptions) is untrusted: it is only ever rendered
 * as plain React text — never as HTML, links or markdown.
 */
import { Bot, Check, Copy, Pencil, Plug, PlugZap, Plus, Server, ShieldAlert, Trash2, Wrench } from 'lucide-react';
import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Alert } from '../../../shared/ui/Alert';
import { Modal } from '../../../shared/ui/Modal';
import { Toggle } from '../../../shared/ui/Toggle';
import { errorText } from '../../../shared/lib/format';
import {
  describeAuth, mcpApi, mcpServerUrl, outsideUrlProblem,
  type McpClient, type McpOverview, type OutsideAuth, type OutsideList, type OutsideServer,
} from '../api';
import '../mcp.css';

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : 'Never');

/** `onOpenFeatures` switches the admin console to its Features tab (where the "MCP server" switch lives). */
export function McpPanel({ onOpenFeatures }: { onOpenFeatures?: () => void } = {}) {
  const [data, setData] = useState<McpOverview | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [revoking, setRevoking] = useState<McpClient | null>(null);

  const load = useCallback(() => {
    mcpApi.adminOverview().then((d) => { setData(d); setError(''); }).catch((e) => setError(errorText(e)));
  }, []);
  useEffect(load, [load]);

  const openFeatures = () => {
    if (onOpenFeatures) { onOpenFeatures(); return; }
    // Not wired by the console: press its "Features" tab button.
    const tab = [...document.querySelectorAll<HTMLButtonElement>('.admin-tabs .admin-tab')]
      .find((b) => b.textContent?.trim() === 'Features');
    tab?.click();
  };

  const setTool = async (name: string, enabled: boolean) => {
    setError(''); setNotice('');
    try {
      const tools = await mcpApi.setTool(name, enabled);
      setData((d) => (d ? { ...d, tools } : d));
    } catch (e) { setError(errorText(e)); }
  };

  const revoke = async (client: McpClient) => {
    setRevoking(null); setError(''); setNotice('');
    try {
      const { grants_revoked } = await mcpApi.revokeClient(client.client_id);
      setNotice(`“${client.name}” lost access for ${grants_revoked} ${grants_revoked === 1 ? 'person' : 'people'}.`);
      load();
    } catch (e) { setError(errorText(e)); }
  };

  return (
    <div className="stack mcp-admin">
      {error && <Alert kind="error">{error}</Alert>}
      {notice && <Alert kind="success">{notice}</Alert>}
      {!data ? (!error && <div className="spinner" role="status" aria-label="Loading" />) : (
        <>
          <ServerCard enabled={data.enabled} onOpenFeatures={openFeatures} />

          <div className="card">
            <div className="card-header">
              <span className="card-icon"><Wrench size={18} /></span>
              <div><h2>Tools assistants can use</h2>
                <p className="small text-3">An assistant also needs the person's permission for each kind of data</p></div>
            </div>
            <div className="card-body settings-list">
              {data.tools.map((t) => (
                <Toggle key={t.name} checked={t.enabled} onChange={(v) => void setTool(t.name, v)}
                  label={t.sensitive ? `${t.title} (sensitive)` : t.title} hint={t.description} />
              ))}
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <span className="card-icon"><Bot size={18} /></span>
              <div><h2>Connected AI apps</h2>
                <p className="small text-3">Apps that at least one person allowed. App names are chosen by the apps and not verified.</p></div>
            </div>
            <div className="card-body">
              {data.clients.length === 0 ? <p className="hint">No AI app is connected yet.</p> : (
                <div className="admin-table-wrap">
                  <table className="admin-table">
                    <thead><tr><th>App</th><th>People</th><th>Added</th><th>Last used</th><th aria-label="Actions" /></tr></thead>
                    <tbody>
                      {data.clients.map((c) => (
                        <tr key={c.client_id}>
                          <td data-label="App"><strong className="mcp-break">{c.name}</strong>
                            {c.redirect_hosts.length > 0 && <div className="hint mcp-break">Returns to {c.redirect_hosts.join(', ')}</div>}</td>
                          <td data-label="People">{c.users}</td>
                          <td data-label="Added">{new Date(c.created_at).toLocaleDateString()}</td>
                          <td data-label="Last used">{when(c.last_used_at)}</td>
                          <td className="admin-actions">
                            <button className="btn btn-sm btn-danger" onClick={() => setRevoking(c)}>Revoke all access</button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
        </>
      )}

      <OutsideServers />

      {revoking && (
        <Modal title={`Revoke “${revoking.name}”?`} icon={<ShieldAlert size={18} />} onClose={() => setRevoking(null)} footer={<>
          <button className="btn btn-ghost" onClick={() => setRevoking(null)}>Cancel</button>
          <button className="btn btn-danger" onClick={() => void revoke(revoking)}>Revoke all access</button>
        </>}>
          <p className="text-2">The app is disconnected for all {revoking.users} {revoking.users === 1 ? 'person' : 'people'} right away and its tokens stop working.
            People can connect it again later if they choose to.</p>
        </Modal>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- our server: address + switch state
function ServerCard({ enabled, onOpenFeatures }: { enabled: boolean; onOpenFeatures: () => void }) {
  const url = mcpServerUrl(location.origin);
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try { await navigator.clipboard.writeText(url); setCopied(true); window.setTimeout(() => setCopied(false), 2000); } catch { /* select manually */ }
  };
  return (
    <div className="card">
      <div className="card-header">
        <span className="card-icon"><Plug size={18} /></span>
        <div><h2>Our MCP server</h2>
          <p className="small text-3">Lets AI assistants use ForYou for people who sign in and allow it</p></div>
      </div>
      <div className="card-body">
        <div className="mcp-status">
          {enabled
            ? <><span className="badge badge-success">On</span><span className="small text-2">AI assistants can connect.</span></>
            : <><span className="badge badge-danger">Off</span><span className="small text-2">AI assistants can't connect right now.</span></>}
          <button className="btn btn-sm btn-ghost" onClick={onOpenFeatures}>{enabled ? 'Turn off in Features' : 'Turn on in Features'}</button>
        </div>
        <label className="field"><span>Server address to give AI assistants</span>
          <div className="mcp-url">
            <input className="input mono" readOnly value={url} onFocus={(e) => e.currentTarget.select()} aria-label="MCP server address" />
            <button className="btn" onClick={() => void copy()}>{copied ? <><Check size={16} /> Copied</> : <><Copy size={16} /> Copy</>}</button>
          </div>
        </label>
        <p className="hint">Add it in the assistant as a custom connector or MCP server. People then sign in with their ForYou account and choose what the assistant may see.</p>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- outside servers
function OutsideServers() {
  const [data, setData] = useState<OutsideList | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [editing, setEditing] = useState<OutsideServer | 'new' | null>(null);
  const [removing, setRemoving] = useState<OutsideServer | null>(null);
  const [testing, setTesting] = useState<string | null>(null);

  const load = useCallback(() => {
    mcpApi.outsideList().then((d) => { setData(d); setError(''); }).catch((e) => setError(errorText(e)));
  }, []);
  useEffect(load, [load]);

  const replace = (server: OutsideServer) =>
    setData((d) => (d ? { ...d, servers: d.servers.map((s) => (s.id === server.id ? server : s)) } : d));

  const act = async (fn: () => Promise<OutsideServer>) => {
    setError(''); setNotice('');
    try { replace(await fn()); } catch (e) { setError(errorText(e)); }
  };

  const test = async (s: OutsideServer) => {
    setTesting(s.id); setError(''); setNotice('');
    try {
      const result = await mcpApi.outsideTest(s.id);
      replace(result);
      if (result.last_test_ok) {
        const n = result.tools.length;
        setNotice(`Connected to “${s.name}”. Found ${n} tool${n === 1 ? '' : 's'}.`);
      }
    } catch (e) { setError(errorText(e)); } finally { setTesting(null); }
  };

  const remove = async (s: OutsideServer) => {
    setRemoving(null); setError(''); setNotice('');
    try { await mcpApi.outsideDelete(s.id); setNotice(`“${s.name}” was removed.`); load(); } catch (e) { setError(errorText(e)); }
  };

  const full = !!data && data.servers.length >= data.max_servers;
  return (
    <div className="card">
      <div className="card-header">
        <span className="card-icon"><Server size={18} /></span>
        <div className="grow"><h2>Outside MCP servers</h2>
          <p className="small text-3">Other MCP servers whose tools future ForYou features (like a voice assistant) may use</p></div>
      </div>
      <div className="card-body">
        <p className="text-2 small">Nothing uses these servers yet except <strong>Test connection</strong>. A server is used only when it's turned on,
          and only the tools you allow. Only public https:// addresses are accepted.</p>
        <div><button className="btn btn-primary" disabled={!data || full} onClick={() => setEditing('new')}><Plus size={16} /> Add server</button>
          {full && <span className="hint mcp-inline-hint">You can add up to {data?.max_servers} servers.</span>}</div>
        {error && <Alert kind="error">{error}</Alert>}
        {notice && <Alert kind="success">{notice}</Alert>}
        {!data ? (!error && <div className="spinner" role="status" aria-label="Loading" />)
          : data.servers.length === 0 ? <p className="hint">No outside servers yet.</p>
            : data.servers.map((s) => (
              <OutsideServerItem key={s.id} server={s} testing={testing === s.id}
                onTest={() => void test(s)} onEdit={() => setEditing(s)} onRemove={() => setRemoving(s)}
                onEnable={(v) => void act(() => mcpApi.outsideSetEnabled(s.id, v))}
                onTool={(name, v) => void act(() => mcpApi.outsideSetTool(s.id, name, v))} />
            ))}
      </div>

      {editing && (
        <OutsideServerForm server={editing === 'new' ? null : editing} onClose={() => setEditing(null)}
          onSaved={(saved, created) => {
            setEditing(null);
            setNotice(created ? `“${saved.name}” was added. Test the connection to find its tools.` : `“${saved.name}” was saved.`);
            if (created) load(); else replace(saved);
          }} />
      )}
      {removing && (
        <Modal title={`Remove “${removing.name}”?`} icon={<Trash2 size={18} />} onClose={() => setRemoving(null)} footer={<>
          <button className="btn btn-ghost" onClick={() => setRemoving(null)}>Cancel</button>
          <button className="btn btn-danger" onClick={() => void remove(removing)}>Remove</button>
        </>}>
          <p className="text-2">Its saved address, credential and tool choices are deleted. You can add it again later.</p>
        </Modal>
      )}
    </div>
  );
}

function TestStatus({ server }: { server: OutsideServer }) {
  if (server.last_test_ok === null) return <span className="badge">Not tested</span>;
  return server.last_test_ok
    ? <span className="badge badge-success" title={when(server.last_test_at)}>Connection OK</span>
    : <span className="badge badge-danger" title={when(server.last_test_at)}>Connection failed</span>;
}

type ItemProps = {
  server: OutsideServer; testing: boolean;
  onTest: () => void; onEdit: () => void; onRemove: () => void; onEnable: (v: boolean) => void; onTool: (name: string, v: boolean) => void;
};

function OutsideServerItem({ server: s, testing, onTest, onEdit, onRemove, onEnable, onTool }: ItemProps) {
  const allowed = s.tools.filter((t) => t.allowed).length;
  return (
    <div className="mcp-server">
      <div className="mcp-server-head">
        <div className="grow">
          <div className="row-wrap"><strong className="mcp-break">{s.name}</strong><TestStatus server={s} />
            {s.enabled ? <span className="badge badge-brand">In use</span> : <span className="badge">Off</span>}</div>
          <div className="hint mono mcp-break">{s.url}</div>
          <div className="hint">{describeAuth(s)} · Last test: {when(s.last_test_at)}</div>
        </div>
      </div>
      {s.last_test_ok === false && s.last_test_error && <Alert kind="warning">{s.last_test_error}</Alert>}
      <Toggle label="Available to platform features" checked={s.enabled} disabled={!s.enabled && !s.last_test_ok}
        hint={s.last_test_ok || s.enabled ? 'Only the tools you allow below can be used.' : 'Run a successful connection test first.'}
        onChange={onEnable} />
      {s.tools.length > 0 && (
        <details className="mcp-tools">
          <summary>Tools ({s.tools.length}) · {allowed} allowed</summary>
          <p className="hint">Names and descriptions come from the outside server and aren't checked by ForYou.</p>
          <div className="settings-list">
            {s.tools.map((t) => (
              <Toggle key={t.name} label={t.name} hint={t.description || 'No description'} checked={t.allowed}
                onChange={(v) => onTool(t.name, v)} />
            ))}
          </div>
        </details>
      )}
      <div className="row-wrap">
        <button className="btn btn-sm" disabled={testing} onClick={onTest}><PlugZap size={14} /> {testing ? 'Testing…' : 'Test connection'}</button>
        <button className="btn btn-sm btn-ghost" onClick={onEdit}><Pencil size={14} /> Edit</button>
        <button className="btn btn-sm btn-danger-ghost" onClick={onRemove}><Trash2 size={14} /> Remove</button>
      </div>
    </div>
  );
}

const AUTH_OPTIONS: { value: OutsideAuth; label: string }[] = [
  { value: 'none', label: 'None' },
  { value: 'bearer', label: 'Bearer token (Authorization header)' },
  { value: 'header', label: 'API key in a custom header' },
];

function OutsideServerForm({ server, onClose, onSaved }: {
  server: OutsideServer | null; onClose: () => void; onSaved: (s: OutsideServer, created: boolean) => void;
}) {
  const [name, setName] = useState(server?.name ?? '');
  const [url, setUrl] = useState(server?.url ?? '');
  const [auth, setAuth] = useState<OutsideAuth>(server?.auth_type ?? 'none');
  const [headerName, setHeaderName] = useState(server?.header_name ?? '');
  const [credential, setCredential] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const keeps = !!server?.has_credential && server.auth_type !== 'none';
  const submit = async (e?: FormEvent) => {
    e?.preventDefault();
    const problem = outsideUrlProblem(url);
    if (problem) { setError(problem); return; }
    setBusy(true); setError('');
    const input = { name: name.trim(), url: url.trim(), auth_type: auth, header_name: auth === 'header' ? headerName.trim() : null, credential };
    try {
      const saved = server ? await mcpApi.outsideUpdate(server.id, input) : await mcpApi.outsideCreate(input);
      setCredential('');
      onSaved(saved, !server);
    } catch (err) { setError(errorText(err)); setBusy(false); }
  };

  return (
    <Modal title={server ? `Edit “${server.name}”` : 'Add an outside MCP server'} icon={<Server size={18} />} onClose={onClose} footer={<>
      <button className="btn btn-ghost" onClick={onClose}>Cancel</button>
      <button className="btn btn-primary" disabled={busy || !name.trim() || !url.trim()} onClick={() => void submit()}>{busy ? 'Saving…' : 'Save'}</button>
    </>}>
      <form className="stack" onSubmit={(e) => void submit(e)}>
        <label className="field"><span>Name</span>
          <input className="input" maxLength={80} value={name} onChange={(e) => setName(e.target.value)} placeholder="For example: Company search" autoFocus />
        </label>
        <label className="field"><span>Server address</span>
          <input className="input" type="url" inputMode="url" maxLength={500} value={url} onChange={(e) => setUrl(e.target.value)}
            placeholder="https://mcp.example.com/mcp" autoComplete="off" spellCheck={false} />
          <span className="hint">Public https:// address on port 443 or 8443. Private network addresses are refused.</span>
        </label>
        <label className="field"><span>Authentication</span>
          <select className="input select" value={auth} onChange={(e) => setAuth(e.target.value as OutsideAuth)}>
            {AUTH_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        </label>
        {auth === 'header' && (
          <label className="field"><span>Header name</span>
            <input className="input" maxLength={64} value={headerName} onChange={(e) => setHeaderName(e.target.value)} placeholder="X-API-Key"
              autoComplete="off" spellCheck={false} />
          </label>
        )}
        {auth !== 'none' && (
          <label className="field"><span>{auth === 'bearer' ? 'Token' : 'Key'}</span>
            <input className="input" type="password" maxLength={4096} value={credential} onChange={(e) => setCredential(e.target.value)}
              autoComplete="new-password" spellCheck={false} placeholder={keeps ? 'Leave empty to keep the saved one' : ''} />
            <span className="hint">{keeps
              ? `Saved${server?.credential_last4 ? ` (ends in ${server.credential_last4})` : ''}. It's stored encrypted and never shown again.`
              : "It's stored encrypted and never shown again, not even to admins."}</span>
          </label>
        )}
        {server && url.trim() !== server.url && <Alert kind="info">Changing the address turns the server off and clears its tool list. Test it again afterwards.</Alert>}
        {error && <Alert kind="error">{error}</Alert>}
        <button type="submit" hidden />
      </form>
    </Modal>
  );
}
