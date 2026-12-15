/**
 * OAuth consent screen (/oauth/authorize) for an outside AI assistant connecting to our MCP server.
 *
 * Not signed in: we ask the user to sign in to ForYou in another tab and then reload this page (the
 * assistant's request stays in this tab's URL, so nothing has to be remembered).
 */
import { Bot, ShieldAlert, ShieldCheck } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { ApiError } from '../../shared/api/client';
import { Alert } from '../../shared/ui/Alert';
import { CenteredLayout } from '../../app/layouts/CenteredLayout';
import { errorText } from '../../shared/lib/format';
import { authParams, mcpApi, safeRedirect, type AuthorizeInfo } from './api';
import './mcp.css';

type State =
  | { kind: 'loading' }
  | { kind: 'signin' }
  | { kind: 'error'; message: string }
  | { kind: 'ready'; info: AuthorizeInfo }
  | { kind: 'leaving' };

export default function ConsentPage() {
  const params = useMemo(() => authParams(location.search), []);
  const [state, setState] = useState<State>({ kind: 'loading' });
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    document.title = 'Connect an app · ForYou';
    mcpApi.authorizeInfo(params).then((info) => {
      setChosen(new Set(info.scopes.filter((s) => s.checked).map((s) => s.scope)));
      setState({ kind: 'ready', info });
    }).catch((e) => {
      if (e instanceof ApiError && e.status === 401) setState({ kind: 'signin' });
      else setState({ kind: 'error', message: errorText(e, 'This connection request is not valid.') });
    });
  }, [params]);

  const leave = (url: string) => {
    const target = safeRedirect(url);
    if (!target) { setState({ kind: 'error', message: 'The app gave an invalid return address.' }); return; }
    setState({ kind: 'leaving' });
    location.assign(target);
  };

  const decide = async (approve: boolean) => {
    setBusy(true);
    setError('');
    try {
      const { redirect_to } = approve ? await mcpApi.approve(params, [...chosen]) : await mcpApi.deny(params);
      leave(redirect_to);
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  };

  const toggle = (scope: string, on: boolean) => {
    const next = new Set(chosen);
    if (on) next.add(scope); else next.delete(scope);
    setChosen(next);
  };

  return (
    <CenteredLayout>
      <div className="card mcp-consent">
        {state.kind === 'loading' && <div className="card-body"><div className="spinner" role="status" aria-label="Loading" /></div>}

        {state.kind === 'leaving' && <div className="card-body"><p className="text-2">Returning you to the app…</p></div>}

        {state.kind === 'signin' && (
          <>
            <div className="card-header"><span className="card-icon"><Bot size={18} /></span><h2>Sign in to continue</h2></div>
            <div className="card-body">
              <p className="text-2">An app wants to connect to your ForYou account. Sign in to ForYou first, then come back to this tab and reload it.</p>
              <div className="row-wrap">
                <a className="btn btn-primary" href="/" target="_blank" rel="noopener">Sign in (opens a new tab)</a>
                <button className="btn" onClick={() => location.reload()}>I've signed in — continue</button>
              </div>
            </div>
          </>
        )}

        {state.kind === 'error' && (
          <>
            <div className="card-header"><span className="card-icon danger"><ShieldAlert size={18} /></span><h2>Can't connect this app</h2></div>
            <div className="card-body">
              <Alert kind="error">{state.message}</Alert>
              <p className="small text-3">You can close this tab. Nothing was shared.</p>
            </div>
          </>
        )}

        {state.kind === 'ready' && (
          <>
            <div className="card-header">
              <span className="card-icon"><Bot size={18} /></span>
              <div>
                <h2>Allow “{state.info.client_name}” to use ForYou?</h2>
                <p className="small text-3">Signed in as {state.info.username}</p>
              </div>
            </div>
            <div className="card-body">
              <p className="small text-2">
                The app named itself “{state.info.client_name}” (not verified by ForYou). After you decide you'll be sent back to{' '}
                <strong>{state.info.redirect_host}</strong>. Only continue if you started this from an assistant you trust.
              </p>
              {state.info.already_connected && <Alert kind="info">This app is already connected. Approving again replaces its permissions.</Alert>}
              <fieldset className="mcp-scopes">
                <legend className="small text-2">It will be able to:</legend>
                {state.info.scopes.map((s) => (
                  <label key={s.scope} className="mcp-scope">
                    <input type="checkbox" checked={chosen.has(s.scope)} onChange={(e) => toggle(s.scope, e.target.checked)} />
                    <span className="grow">
                      <span className="small">{s.label}</span>
                      {s.sensitive && <span className="badge badge-warning mcp-badge">Sensitive</span>}
                    </span>
                  </label>
                ))}
              </fieldset>
              <p className="hint">
                <ShieldCheck size={13} /> It can never read your messages or contacts, put a device in lost mode or erase it.
                You can disconnect it any time in Settings → Connected apps.
              </p>
              {error && <Alert kind="error">{error}</Alert>}
              <div className="row-wrap mcp-actions">
                <button className="btn" disabled={busy} onClick={() => void decide(false)}>Deny</button>
                <button className="btn btn-primary" disabled={busy || chosen.size === 0} onClick={() => void decide(true)}>Allow</button>
              </div>
            </div>
          </>
        )}
      </div>
    </CenteredLayout>
  );
}
