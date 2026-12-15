import { BatteryMedium, Clock, Lock, MapPin, RefreshCw, Smartphone } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import { ApiError } from '../../shared/api/client';
import { Alert } from '../../shared/ui/Alert';
import { DeviceMap } from '../devices/components/DeviceMap';
import { Logo } from '../../shared/ui/Logo';
import { errorText } from '../../shared/lib/format';
import { supportApi, takeFragment, type OwnerLocation } from './support.api';
import './support.css';

/** Read once at load and removed from the address bar, so the link token isn't left in history or shared by copy-paste. */
const TOKEN = takeFragment('t');
const REFRESH_MS = 30_000;

const ago = (iso: string | null) => {
  if (!iso) return 'never';
  const s = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000));
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(iso).toLocaleString();
};

/** Owner's private, time-limited live location for the device of a verified support case. No sign-in. */
export default function OwnerLocationPage() {
  const [data, setData] = useState<OwnerLocation | null>(null);
  const [dead, setDead] = useState(TOKEN ? '' : 'This link is incomplete. Open it again from the email, without changing it.');
  const [error, setError] = useState('');
  const [updated, setUpdated] = useState<Date | null>(null);

  const load = useCallback(async () => {
    if (!TOKEN) return;
    try {
      setData(await supportApi.location(TOKEN));
      setUpdated(new Date());
      setError('');
    } catch (e) {
      if (e instanceof ApiError && (e.status === 404 || e.status === 422)) {
        setDead('This location link has expired or is no longer valid. Links work for 24 hours and stop when the support case is closed.');
        setData(null);
      } else {
        setError(errorText(e));
      }
    }
  }, []);

  useEffect(() => {
    if (dead) return;
    void load();
    const id = window.setInterval(() => { if (!document.hidden) void load(); }, REFRESH_MS);
    return () => window.clearInterval(id);
  }, [load, dead]);

  return (
    <div className="support-page">
      <main className="support-wrap">
        <div className="support-top">
          <a href="/" aria-label="ForYou home"><Logo size={30} /></a>
          {updated && !dead && <span className="xs text-3 row"><RefreshCw size={12} /> Updated {updated.toLocaleTimeString()}</span>}
        </div>
        <header>
          <p className="eyebrow">Lost-phone support</p>
          <h1>{data ? data.device_name : 'Live location'}</h1>
          <p className="text-2">This private link updates by itself every 30 seconds. Don't forward it: anyone with it can see the location.</p>
        </header>

        {dead && <Alert kind="error">{dead}</Alert>}
        {error && <Alert kind="warning">{error} Retrying automatically.</Alert>}
        {!dead && !data && !error && <div className="module-loading"><div className="spinner" role="status" aria-label="Loading" /></div>}

        {data && (
          <>
            <div className="support-stats">
              <span><Smartphone size={15} /> {data.erased ? 'Erase requested' : data.online ? 'Online' : 'Offline'}</span>
              <span><Clock size={15} /> Last seen {ago(data.last_seen_at)}</span>
              {data.battery_pct !== null && <span><BatteryMedium size={15} /> {data.battery_pct}%{data.charging ? ' (charging)' : ''}</span>}
              {data.lost_mode && <span><Lock size={15} /> Lost mode on</span>}
            </div>
            {data.location ? (
              <>
                <div className="support-map">
                  <DeviceMap location={data.location} trail={data.trail} label={data.device_name} />
                </div>
                <p className="hint row"><MapPin size={13} /> Position from {ago(data.location.recorded_at)}, accurate to about {Math.round(data.location.accuracy_m)} m.</p>
              </>
            ) : (
              <Alert kind="info">
                No location yet. The phone reports when it is switched on, connected and has Find My Device turned on. This page keeps checking.
              </Alert>
            )}
            <Alert kind="warning">
              If the phone was stolen, don't try to get it back yourself. Share its location with the police handling your FIR.
            </Alert>
            <p className="hint">Link valid until {new Date(data.link_expires_at).toLocaleString()}.</p>
          </>
        )}
      </main>
    </div>
  );
}
