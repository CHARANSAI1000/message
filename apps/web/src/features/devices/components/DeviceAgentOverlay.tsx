import { BellRing, Lock, Phone } from 'lucide-react';
import { useEffect, useState, type FormEvent } from 'react';
import { ApiError } from '../../../shared/api/client';
import type { AgentState, DeviceAgent } from '../services/deviceAgent';
import { errorText } from '../../../shared/lib/format';

/**
 * What a lost device shows:
 * - Lost mode: a full-screen lock over the whole app with the owner's message and contact.
 *   Only the account password (or turning lost mode off from another device) removes it.
 * - "Play sound": a banner with a big Stop button while the alarm plays.
 */
export function DeviceAgentOverlay({ agent }: { agent: DeviceAgent }) {
  const [state, setState] = useState<AgentState>(agent.state);
  useEffect(() => agent.on(setState), [agent]);

  return (
    <>
      {state.lost && <LostScreen agent={agent} message={state.lost.message} contact={state.lost.contact} />}
      {state.ringing && (
        <div className="fmd-ringing" role="alertdialog" aria-label="Find My Device is ringing this device">
          <BellRing size={28} className="fmd-ring-icon" />
          <div className="grow"><strong>Find My Device</strong><span>Your account is ringing this device.</span></div>
          <button className="btn btn-primary btn-lg" onClick={() => agent.stopRinging()} autoFocus>Stop</button>
        </div>
      )}
    </>
  );
}

function LostScreen({ agent, message, contact }: { agent: DeviceAgent; message: string; contact: string }) {
  const [password, setPassword] = useState('');
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const dial = /^\+?[0-9 ()-]{6,}$/.test(contact) ? contact.replace(/[^0-9+]/g, '') : '';

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true); setError('');
    try {
      await agent.unlock(password);
    } catch (err) {
      setError(err instanceof ApiError && err.status === 403 ? 'That password is incorrect.' : errorText(err));
    } finally { setBusy(false); setPassword(''); }
  };

  return (
    <div className="fmd-lost" role="dialog" aria-modal="true" aria-label="This device is lost">
      <div className="fmd-lost-card">
        <span className="fmd-lost-icon"><Lock size={30} /></span>
        <h1>This device is lost</h1>
        <p className="fmd-lost-message">{message}</p>
        {contact && (dial
          ? <a className="btn btn-primary btn-lg" href={`tel:${dial}`}><Phone size={18} /> Call {contact}</a>
          : <p className="fmd-lost-contact">Contact: {contact}</p>)}
        {open ? (
          <form className="fmd-unlock" onSubmit={(e) => void submit(e)}>
            <label className="field">Owner's account password
              <input className="input" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} autoFocus />
            </label>
            {error && <p className="fmd-lost-error" role="alert">{error}</p>}
            <button className="btn btn-primary" disabled={busy || !password}>{busy ? 'Checking…' : 'Unlock'}</button>
          </form>
        ) : (
          <button className="link" onClick={() => setOpen(true)}>I'm the owner</button>
        )}
      </div>
    </div>
  );
}
