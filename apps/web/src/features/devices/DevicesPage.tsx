import {
  ArrowLeft, BatteryCharging, Battery, BellRing, Eraser, ExternalLink, Laptop, Lock, LockOpen, MapPin, Navigation,
  Pencil, RefreshCw, ShieldCheck, Smartphone, Trash, VolumeX,
} from 'lucide-react';
import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react';
import { ApiError } from '../../shared/api/client';
import { devicesApi, type Device, type DeviceCommand, type DeviceDetail } from './api';
import { Alert } from '../../shared/ui/Alert';
import { DeviceMap } from './components/DeviceMap';
import { EmptyState } from '../../shared/ui/EmptyState';
import { Modal } from '../../shared/ui/Modal';
import { Toggle } from '../../shared/ui/Toggle';
import { defaultDeviceName, type AgentState, type DeviceAgent } from './services/deviceAgent';
import type { Realtime } from '../../shared/lib/realtime';
import type { Me } from '../../shared/types';
import { errorText } from '../../shared/lib/format';

function ago(iso: string | null): string {
  if (!iso) return 'never';
  const s = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
}

function statusText(d: Device): string {
  if (d.wipe_completed_at) return `Erased ${ago(d.wipe_completed_at)}`;
  if (d.wipe_requested_at) return 'Erase pending — waiting for the device to connect';
  if (!d.signed_in) return `Signed out · last seen ${ago(d.last_seen_at)}`;
  if (!d.find_enabled) return 'Find My Device is off on this device';
  return d.online ? 'Online now' : `Last seen ${ago(d.last_seen_at)}`;
}

const COMMAND_LABEL: Record<DeviceCommand['kind'], string> = {
  locate: 'Locate', ring: 'Play sound', stop_ring: 'Stop sound', lost_mode: 'Lost mode', wipe: 'Erase',
};

function DeviceIcon({ d, size = 20 }: { d: Pick<Device, 'platform' | 'model'>; size?: number }) {
  const phone = d.platform !== 'web' || /Android|iOS|iPhone/.test(d.model);
  return phone ? <Smartphone size={size} /> : <Laptop size={size} />;
}

type Props = { me: Me; agent: DeviceAgent | null; rt: Realtime | null };

export function DevicesPage({ me, agent, rt }: Props) {
  const [devices, setDevices] = useState<Device[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<DeviceDetail | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState<string>('');
  const [agentState, setAgentState] = useState<AgentState | null>(agent?.state ?? null);
  const [modal, setModal] = useState<'lost' | 'erase' | 'rename' | 'remove' | null>(null);

  useEffect(() => agent?.on(setAgentState), [agent]);

  const load = useCallback(async () => {
    try {
      const list = await devicesApi.list();
      setDevices(list);
      setError('');
      setSelected((cur) => cur && list.some((d) => d.id === cur) ? cur
        : (list.find((d) => !d.current && d.signed_in) ?? list[0])?.id ?? null);
    } catch (e) { setError(errorText(e, 'Could not load your devices')); }
  }, []);

  const loadDetail = useCallback(async (id: string) => {
    try { setDetail(await devicesApi.detail(id)); } catch (e) { setError(errorText(e)); }
  }, []);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => { setDetail(null); if (selected) void loadDetail(selected); }, [selected, loadDetail]);

  // Live updates (location arrived, command finished) + a slow fallback poll while visible.
  useEffect(() => {
    let timer: number | undefined;
    const refresh = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => { void load(); if (selected) void loadDetail(selected); }, 250);
    };
    const off = rt?.on('device_update', refresh);
    const poll = window.setInterval(() => { if (!document.hidden) refresh(); }, 30_000);
    return () => { off?.(); window.clearInterval(poll); window.clearTimeout(timer); };
  }, [rt, selected, load, loadDetail]);

  const act = async (label: string, fn: () => Promise<unknown>, done?: string) => {
    setBusy(label); setError(''); setNotice('');
    try {
      await fn();
      if (done) setNotice(done);
      await load();
      if (selected) await loadDetail(selected);
    } catch (e) {
      setError(errorText(e));
    } finally { setBusy(''); }
  };

  const current = useMemo(() => devices?.find((d) => d.current) ?? null, [devices]);
  const d = detail && detail.id === selected ? detail : null;
  const actionable = !!d && !d.current && d.signed_in && d.find_enabled && !d.wipe_requested_at;
  const pendingLocate = d?.commands.find((c) => c.kind === 'locate' && (c.status === 'pending' || c.status === 'delivered'));

  return (
    <div className="devices">
      <header className="devices-head">
        <div>
          <p className="eyebrow">Find My Device</p>
          <h1>Your devices</h1>
          <p className="text-2">Locate, ring, lock or erase any phone or computer signed in as <strong>{me.username}</strong>.</p>
        </div>
        <button className="btn btn-ghost" onClick={() => void act('refresh', load)} disabled={busy === 'refresh'}>
          <RefreshCw size={16} className={busy === 'refresh' ? 'spin' : ''} /> Refresh
        </button>
      </header>

      {error && <Alert kind="error">{error}</Alert>}
      {notice && <Alert kind="success">{notice}</Alert>}

      <ThisDevice agent={agent} state={agentState} current={current} onChanged={load} />

      {devices === null ? <div className="spinner" role="status" aria-label="Loading" /> : devices.length === 0 ? (
        <EmptyState icon={<MapPin size={28} />} title="No devices yet">
          Turn on Find My Device above, then sign in on your phone and do the same there.
        </EmptyState>
      ) : (
        <div className="devices-body" data-has-selection={selected ? 'yes' : 'no'}>
          <ul className="device-list" aria-label="Devices">
            {devices.map((dev) => (
              <li key={dev.id}>
                <button className={`device-item ${dev.id === selected ? 'active' : ''}`} onClick={() => setSelected(dev.id)}>
                  <span className={`device-icon ${dev.online ? 'online' : ''}`}><DeviceIcon d={dev} /></span>
                  <span className="grow">
                    <span className="device-name">{dev.name}{dev.current && <span className="badge">This device</span>}
                      {dev.lost_mode && <span className="badge danger">Lost</span>}</span>
                    <span className="hint">{statusText(dev)}</span>
                  </span>
                  {dev.battery_pct !== null && (
                    <span className="device-battery" title={`Battery ${dev.battery_pct}%`}>
                      {dev.charging ? <BatteryCharging size={16} /> : <Battery size={16} />}{dev.battery_pct}%
                    </span>
                  )}
                </button>
              </li>
            ))}
          </ul>

          <section className="device-detail" aria-label="Device details">
            {!d ? <div className="spinner" role="status" aria-label="Loading" /> : (
              <>
                <div className="device-detail-head">
                  <button className="icon-btn device-back" onClick={() => setSelected(null)} aria-label="Back to devices"><ArrowLeft size={18} /></button>
                  <span className="device-icon"><DeviceIcon d={d} size={22} /></span>
                  <div className="grow">
                    <h2>{d.name}</h2>
                    <p className="hint">{d.model || d.platform} · {statusText(d)}</p>
                  </div>
                  <button className="icon-btn" onClick={() => setModal('rename')} aria-label="Rename device"><Pencil size={16} /></button>
                </div>

                {d.location ? (
                  <>
                    <DeviceMap location={d.location} trail={d.history} label={d.name} />
                    <p className="hint device-loc-meta">
                      Located {ago(d.location.recorded_at)} · within about {Math.round(d.location.accuracy_m)} m
                      {' · '}<a href={`https://www.openstreetmap.org/?mlat=${d.location.latitude}&mlon=${d.location.longitude}#map=17/${d.location.latitude}/${d.location.longitude}`}
                        target="_blank" rel="noopener noreferrer">Open in map <ExternalLink size={12} /></a>
                    </p>
                  </>
                ) : (
                  <div className="device-map empty"><MapPin size={28} /><p>No location yet.{actionable ? ' Tap Locate.' : ''}</p></div>
                )}

                {d.current ? (
                  <Alert kind="info">This is the device you're using. Use another signed-in device to locate or erase it.</Alert>
                ) : !d.signed_in && !d.wipe_requested_at ? (
                  <Alert kind="info">This device is signed out, so it can't be reached. The last known location is shown.</Alert>
                ) : !d.find_enabled ? (
                  <Alert kind="warning">Find My Device is turned off on this device. It can only be turned on from the device itself.</Alert>
                ) : !d.can_wake && !d.online ? (
                  <Alert kind="info">This device is offline. Commands run as soon as the app is opened on it (the installed app can be reached even when closed).</Alert>
                ) : null}

                <div className="device-actions">
                  <button className="btn btn-primary" disabled={!actionable || !!busy || !!pendingLocate}
                    onClick={() => void act('locate', () => devicesApi.locate(d.id), 'Locating… the map updates when the device answers.')}>
                    <Navigation size={16} /> {pendingLocate ? 'Locating…' : 'Locate'}
                  </button>
                  <button className="btn btn-secondary" disabled={!actionable || !!busy}
                    onClick={() => void act('ring', () => devicesApi.ring(d.id, 30), 'Playing sound for 30 seconds.')}>
                    <BellRing size={16} /> Play sound
                  </button>
                  <button className="btn btn-ghost" disabled={!actionable || !!busy}
                    onClick={() => void act('stop', () => devicesApi.stopRing(d.id))}>
                    <VolumeX size={16} /> Stop sound
                  </button>
                  {d.lost_mode ? (
                    <button className="btn btn-secondary" disabled={!!busy}
                      onClick={() => void act('lost', () => devicesApi.lostMode(d.id, false), 'Lost mode is off.')}>
                      <LockOpen size={16} /> Turn off lost mode
                    </button>
                  ) : (
                    <button className="btn btn-secondary" disabled={!actionable || !!busy} onClick={() => setModal('lost')}>
                      <Lock size={16} /> Lost mode
                    </button>
                  )}
                  <button className="btn btn-danger" disabled={d.current || !!d.wipe_requested_at && !d.wipe_completed_at || !!busy}
                    onClick={() => setModal('erase')}>
                    <Eraser size={16} /> Erase
                  </button>
                  {!d.current && (
                    <button className="btn btn-ghost" disabled={!!busy} onClick={() => setModal('remove')}>
                      <Trash size={16} /> Remove
                    </button>
                  )}
                </div>

                {d.commands.length > 0 && (
                  <div className="device-history">
                    <h3>Recent activity</h3>
                    <ul>
                      {d.commands.slice(0, 8).map((c) => (
                        <li key={c.id}>
                          <span className={`dot status-${c.status}`} />
                          <span className="grow">{COMMAND_LABEL[c.kind]} <span className="hint">from {c.requested_from || 'another device'}</span>
                            {c.detail && <span className="hint"> — {c.detail}</span>}</span>
                          <span className="hint">{c.status} · {ago(c.created_at)}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </>
            )}
          </section>
        </div>
      )}

      {modal === 'lost' && d && <LostModal device={d} onClose={() => setModal(null)}
        onSubmit={(message, contact) => act('lost', () => devicesApi.lostMode(d.id, true, message, contact), 'Lost mode is on. The device shows your message and is locked.').then(() => setModal(null))} />}
      {modal === 'erase' && d && <EraseModal device={d} hasPassword={me.has_password} onClose={() => setModal(null)}
        onDone={() => { setModal(null); setNotice(`${d.name} was signed out and will erase ForYou the next time it connects.`); void load(); void loadDetail(d.id); }} />}
      {modal === 'rename' && d && <RenameModal device={d} onClose={() => setModal(null)}
        onSubmit={(name) => act('rename', () => devicesApi.rename(d.id, name)).then(() => setModal(null))} />}
      {modal === 'remove' && d && (
        <Modal title={`Remove ${d.name}?`} icon={<Trash size={18} />} onClose={() => setModal(null)} footer={<>
          <button className="btn btn-ghost" onClick={() => setModal(null)}>Cancel</button>
          <button className="btn btn-danger" disabled={!!busy}
            onClick={() => void act('remove', () => devicesApi.remove(d.id), 'Device removed.').then(() => { setModal(null); setSelected(null); })}>Remove</button>
        </>}>
          <p className="text-2">It disappears from this list and, if it's still signed in, it is signed out. Its location history is deleted.</p>
        </Modal>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- this device: consent + switch
function ThisDevice({ agent, state, current, onChanged }: { agent: DeviceAgent | null; state: AgentState | null; current: Device | null; onChanged: () => Promise<void> }) {
  const [name, setName] = useState(defaultDeviceName());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  if (!agent || !state) return null;

  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setError('');
    try { await fn(); await onChanged(); } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };

  if (state.status === 'not_setup') {
    return (
      <div className="card device-setup">
        <div className="card-header"><span className="card-icon"><ShieldCheck size={18} /></span><h2>Make this device findable</h2></div>
        <div className="card-body">
          <p className="text-2">If you lose it, you'll be able to see it on a map, make it ring, lock it with a message, or erase ForYou from it — from any other device where you're signed in.
            Its location is sent only to your account, is encrypted on our servers, and is never shared. Turn it off any time.</p>
          <form className="row" onSubmit={(e: FormEvent) => { e.preventDefault(); void run(() => agent.enable(name)); }}>
            <input className="input grow" value={name} maxLength={60} onChange={(e) => setName(e.target.value)} aria-label="Device name" />
            <button className="btn btn-primary" disabled={busy}>{busy ? 'Turning on…' : 'Turn on'}</button>
          </form>
          {error && <Alert kind="error">{error}</Alert>}
          <p className="hint">Your browser will ask for location permission. In the installed app, choose "Allow all the time" so the phone can be found while the app is closed.</p>
        </div>
      </div>
    );
  }
  return (
    <div className="card device-setup compact">
      <Toggle label={`Find My Device on this device${current ? ` (${current.name})` : ''}`}
        hint={state.findEnabled ? 'This device can be located, rung and locked from your other devices.' : 'Off: this device does not share its location and cannot be located.'}
        checked={state.findEnabled} disabled={busy} onChange={(v) => void run(() => agent.setFindEnabled(v))} />
      {(error || state.error) && <Alert kind="error">{error || state.error}</Alert>}
    </div>
  );
}

// ---------------------------------------------------------------- modals
function LostModal({ device, onClose, onSubmit }: { device: Device; onClose: () => void; onSubmit: (m: string, c: string) => Promise<void> }) {
  const [message, setMessage] = useState('This phone is lost. Please call me so I can get it back.');
  const [contact, setContact] = useState('');
  const [busy, setBusy] = useState(false);
  return (
    <Modal title={`Lost mode for ${device.name}`} icon={<Lock size={18} />} onClose={onClose} footer={<>
      <button className="btn btn-ghost" onClick={onClose}>Cancel</button>
      <button className="btn btn-primary" disabled={busy} onClick={() => { setBusy(true); void onSubmit(message, contact).finally(() => setBusy(false)); }}>Turn on</button>
    </>}>
      <p className="text-2">The app on that device is locked behind a screen with your message. It keeps reporting its location, and you're notified when it does. Only your password unlocks it.</p>
      <label className="field">Message on the screen
        <textarea className="input" rows={3} maxLength={200} value={message} onChange={(e) => setMessage(e.target.value)} />
      </label>
      <label className="field">Contact number or email (optional)
        <input className="input" maxLength={40} value={contact} placeholder="+91 98765 43210" onChange={(e) => setContact(e.target.value.replace(/[^0-9A-Za-z+().@ _-]/g, ''))} />
      </label>
    </Modal>
  );
}

function EraseModal({ device, hasPassword, onClose, onDone }: { device: Device; hasPassword: boolean; onClose: () => void; onDone: () => void }) {
  const [password, setPassword] = useState('');
  const [code, setCode] = useState('');
  const [useCode, setUseCode] = useState(!hasPassword);
  const [codeSent, setCodeSent] = useState(false);
  const [typed, setTyped] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const submit = async () => {
    setBusy(true); setError('');
    try {
      await devicesApi.wipe(device.id, useCode ? { code } : { password });
      onDone();
    } catch (e) {
      setError(e instanceof ApiError && e.code === 'bad_password' ? 'That password is incorrect.' : errorText(e));
    } finally { setBusy(false); }
  };
  const sendCode = async () => {
    setError('');
    try { await devicesApi.wipeCode(); setCodeSent(true); } catch (e) { setError(errorText(e)); }
  };
  const ready = typed === 'ERASE' && (useCode ? /^\d{6}$/.test(code) : password.length > 0);

  return (
    <Modal title={`Erase ${device.name}?`} icon={<Eraser size={18} />} onClose={onClose} footer={<>
      <button className="btn btn-ghost" onClick={onClose}>Cancel</button>
      <button className="btn btn-danger" disabled={!ready || busy} onClick={() => void submit()}>{busy ? 'Erasing…' : 'Erase device'}</button>
    </>}>
      <Alert kind="warning">The device is signed out immediately. The next time it connects, ForYou deletes its encryption keys and all its data there — messages on it can't be read anymore. This can't be undone, and the device can no longer be located.</Alert>
      {useCode ? (
        <>
          <button className="btn btn-secondary" onClick={() => void sendCode()} disabled={codeSent}>{codeSent ? 'Code sent — check your email' : 'Email me a code'}</button>
          <label className="field">6-digit code
            <input className="input" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))} />
          </label>
          {hasPassword && <button className="link" onClick={() => setUseCode(false)}>Use my password instead</button>}
        </>
      ) : (
        <>
          <label className="field">Your password
            <input className="input" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
          </label>
          <button className="link" onClick={() => setUseCode(true)}>Email me a code instead</button>
        </>
      )}
      <label className="field">Type ERASE to confirm
        <input className="input" value={typed} autoCapitalize="characters" onChange={(e) => setTyped(e.target.value.toUpperCase())} />
      </label>
      {error && <Alert kind="error">{error}</Alert>}
    </Modal>
  );
}

function RenameModal({ device, onClose, onSubmit }: { device: Device; onClose: () => void; onSubmit: (name: string) => Promise<void> }) {
  const [name, setName] = useState(device.name);
  return (
    <Modal title="Rename device" icon={<Pencil size={18} />} onClose={onClose} footer={<>
      <button className="btn btn-ghost" onClick={onClose}>Cancel</button>
      <button className="btn btn-primary" disabled={!name.trim()} onClick={() => void onSubmit(name.trim())}>Save</button>
    </>}>
      <label className="field">Name<input className="input" maxLength={60} value={name} onChange={(e) => setName(e.target.value)} /></label>
    </Modal>
  );
}
