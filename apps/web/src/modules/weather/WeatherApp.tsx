import {
  Activity, Bell, CloudSun, FileText, LayoutDashboard, MapPin, Mountain, Radar, RefreshCw, Settings, ShieldExclamationPoint, Sun,
  type LucideIcon,
} from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { friendlyError, weatherApi } from './api';
import { ExtLink } from './components/ui';
import {
  DEFAULT_CONFIG, DEFAULT_COORDS, DEFAULT_PLACE, WxContext, type CycloneState, type SectionId, type WxContextValue,
} from './context';
import { getNextCycloneName, type NextCycloneName } from './cycloneNames';
import CyclonePage from './pages/CyclonePage';
import Dashboard from './pages/Dashboard';
import { ReportsPage, SolarPage, WeatherPage } from './pages/ForecastPages';
import HazardsPage from './pages/HazardsPage';
import ImdDataPage from './pages/ImdDataPage';
import IoTPage from './pages/IoTPage';
import LocationsPage from './pages/LocationsPage';
import SettingsPage from './pages/SettingsPage';
import { readJson, readString, writeJson, writeString } from './storage';
import type { CycloneNotification, CycloneResponse, Location, SimulationConfig } from './types';
import './weather.css';

const SECTIONS: { id: SectionId; label: string; icon: LucideIcon }[] = [
  { id: 'overview', label: 'Overview', icon: LayoutDashboard },
  { id: 'weather', label: 'Weather', icon: CloudSun },
  { id: 'solar', label: 'Solar', icon: Sun },
  { id: 'alerts', label: 'Cyclones', icon: ShieldExclamationPoint },
  { id: 'hazards', label: 'Hazards', icon: Mountain },
  { id: 'imd', label: 'IMD data', icon: Radar },
  { id: 'iot', label: 'Virtual IoT', icon: Activity },
  { id: 'locations', label: 'Locations', icon: MapPin },
  { id: 'reports', label: 'Reports', icon: FileText },
  { id: 'settings', label: 'Settings', icon: Settings },
];

const POLL_MS = 60_000;
const KEY = {
  section: 'section',
  selected: 'selected-location',
  explicit: 'selected-location-explicit',
  notifications: 'cyclone-notifications',
  seen: 'cyclone-seen-systems',
} as const;

const sortLocations = (rows: Location[]) =>
  [...rows].sort((a, b) => Number(b.is_default) - Number(a.is_default) || a.name.localeCompare(b.name));

const isSection = (value: unknown): value is SectionId => SECTIONS.some((s) => s.id === value);

function validConfig(value: unknown): SimulationConfig | null {
  const c = value as Partial<SimulationConfig> | null;
  return c && [c.panel_watts, c.battery_capacity_wh, c.system_efficiency, c.daily_consumption_wh].every((n) => typeof n === 'number' && Number.isFinite(n))
    ? (c as SimulationConfig) : null;
}

/** Distinct storm systems in a cyclone response, keyed by name. */
function systemsIn(result: CycloneResponse): Map<string, string> {
  const systems = new Map<string, string>();
  for (const point of result.track?.observed ?? []) {
    const name = String(point.cyclone_name || '').trim();
    systems.set(name ? `name:${name.toLowerCase()}` : 'unnamed-system', name || 'System not named yet');
  }
  return systems;
}

export default function WeatherApp() {
  const [section, setSection] = useState<SectionId>(() => {
    const saved = readString(KEY.section);
    return isSection(saved) ? saved : 'overview';
  });
  const [booted, setBooted] = useState(false);
  const [bootError, setBootError] = useState('');
  const [locations, setLocations] = useState<Location[]>([]);
  const [locationId, setLocationId] = useState<number | null>(null);
  const [config, setConfig] = useState<SimulationConfig>(DEFAULT_CONFIG);
  const [cyclone, setCyclone] = useState<CycloneState>({ result: null, error: '', checkedAt: null });
  const [nextName, setNextName] = useState<NextCycloneName>(() => getNextCycloneName());
  const [notifications, setNotifications] = useState<CycloneNotification[]>(() => {
    const saved = readJson<unknown>(KEY.notifications, []);
    return Array.isArray(saved) ? (saved as CycloneNotification[]) : [];
  });
  const [menuOpen, setMenuOpen] = useState(false);
  const [pollTick, setPollTick] = useState(0);
  const scrollRef = useRef<HTMLDivElement>(null);
  const bellRef = useRef<HTMLDivElement>(null);

  /** Picks the explicit choice if it still exists, else the default, else the first row. */
  const applyLocations = useCallback((rows: Location[]) => {
    const sorted = sortLocations(rows);
    setLocations(sorted);
    const saved = readJson<Partial<Location> | null>(KEY.selected, null);
    const explicit = readString(KEY.explicit) === 'true';
    const chosen = (explicit && sorted.find((r) => r.id === saved?.id)) || sorted.find((r) => r.is_default) || sorted[0];
    setLocationId(chosen ? chosen.id : null);
    if (chosen) writeJson(KEY.selected, chosen);
  }, []);

  const reloadLocations = useCallback(async () => {
    applyLocations(await weatherApi.locations());
  }, [applyLocations]);

  const selectLocation = useCallback((row: Location) => {
    setLocations((current) => sortLocations([...current.filter((r) => r.id !== row.id), row]));
    setLocationId(row.id);
    writeJson(KEY.selected, row);
    writeString(KEY.explicit, 'true');
  }, []);

  // Bootstrap: locations + saved simulation config in parallel, before any section fetches data.
  const boot = useCallback(() => {
    let live = true;
    setBootError('');
    void Promise.allSettled([weatherApi.locations(), weatherApi.simulationConfig()]).then(([locs, cfg]) => {
      if (!live) return;
      if (locs.status === 'fulfilled') applyLocations(locs.value);
      else setBootError(friendlyError(locs.reason, 'Could not load your saved locations.'));
      if (cfg.status === 'fulfilled') setConfig(validConfig(cfg.value) ?? DEFAULT_CONFIG);
      setBooted(true);
    });
    return () => { live = false; };
  }, [applyLocations]);
  useEffect(() => boot(), [boot]);

  const location = locations.find((l) => l.id === locationId) ?? null;
  const lat = location?.latitude ?? DEFAULT_COORDS.lat;
  const lon = location?.longitude ?? DEFAULT_COORDS.lon;
  const coords = useMemo(() => ({ lat, lon }), [lat, lon]);

  // Background cyclone monitor: runs only while mounted, once a minute, skipping hidden tabs.
  const monitorReady = useRef(false);
  useEffect(() => {
    if (!booted) return;
    let live = true;
    let inFlight = false;
    let lastRun = 0;
    setCyclone({ result: null, error: '', checkedAt: null });

    const poll = async () => {
      if (inFlight || document.hidden) return;
      inFlight = true;
      lastRun = Date.now();
      try {
        const result = await weatherApi.cyclone(lat, lon);
        if (!live) return;
        setCyclone({ result, error: '', checkedAt: Date.now() });
        setNextName(getNextCycloneName(result.track?.observed ?? []));
        const systems = systemsIn(result);
        const seenRaw = readJson<unknown>(KEY.seen, []);
        const seen = Array.isArray(seenRaw) ? (seenRaw as string[]) : [];
        if (monitorReady.current) {
          const fresh: CycloneNotification[] = [];
          for (const [key, name] of systems) {
            if (seen.includes(key)) continue;
            fresh.push({ id: `${key}:${Date.now()}`, title: `${name} reported`, message: 'A new system has appeared in the latest observed cyclone position.', time: new Date().toISOString(), read: false });
          }
          if (fresh.length) {
            setNotifications((current) => {
              const next = [...fresh, ...current].slice(0, 30);
              writeJson(KEY.notifications, next);
              return next;
            });
            if (typeof Notification !== 'undefined' && Notification.permission === 'granted') {
              for (const item of fresh) {
                try { new Notification(item.title, { body: 'A new system is in the latest track. Open the cyclone tracker for its position and forecast.' }); } catch { /* not allowed here */ }
              }
            }
          }
        }
        monitorReady.current = true;
        writeJson(KEY.seen, [...new Set([...seen, ...systems.keys()])].slice(-100));
      } catch (e) {
        // Stay quiet in the background; the tracker page shows the error.
        if (live) setCyclone((c) => ({ ...c, error: friendlyError(e, 'Cyclone feed unavailable'), checkedAt: Date.now() }));
      } finally {
        inFlight = false;
      }
    };

    void poll();
    const timer = window.setInterval(() => void poll(), POLL_MS);
    const onVisible = () => { if (!document.hidden && Date.now() - lastRun >= POLL_MS) void poll(); };
    document.addEventListener('visibilitychange', onVisible);
    return () => { live = false; window.clearInterval(timer); document.removeEventListener('visibilitychange', onVisible); };
  }, [booted, lat, lon, pollTick]);

  const goTo = useCallback((next: SectionId) => {
    setSection(next);
    writeString(KEY.section, next);
    setMenuOpen(false);
    scrollRef.current?.scrollTo({ top: 0 });
  }, []);

  // Close the notification menu on outside click / Escape.
  useEffect(() => {
    if (!menuOpen) return;
    const onDown = (e: PointerEvent) => { if (!bellRef.current?.contains(e.target as Node)) setMenuOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setMenuOpen(false); };
    document.addEventListener('pointerdown', onDown);
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('pointerdown', onDown); document.removeEventListener('keydown', onKey); };
  }, [menuOpen]);

  const unread = notifications.filter((n) => !n.read).length;
  const toggleMenu = () => {
    const opening = !menuOpen;
    setMenuOpen(opening);
    if (opening && unread) {
      const read = notifications.map((n) => ({ ...n, read: true }));
      setNotifications(read);
      writeJson(KEY.notifications, read);
    }
  };

  const ctx: WxContextValue = useMemo(() => ({
    locations, location, coords, placeName: location?.name || DEFAULT_PLACE,
    selectLocation, reloadLocations, config, setConfig,
    cyclone, refreshCyclone: () => setPollTick((t) => t + 1),
    nextName, notifications, goTo,
  }), [locations, location, coords, selectLocation, reloadLocations, config, cyclone, nextName, notifications, goTo]);

  const coordsKey = `${location?.id ?? 'default'}:${lat}:${lon}`;
  const page = section === 'overview' ? <Dashboard key={coordsKey} />
    : section === 'weather' ? <WeatherPage />
      : section === 'solar' ? <SolarPage />
        : section === 'alerts' ? <CyclonePage />
          : section === 'hazards' ? <HazardsPage />
            : section === 'imd' ? <ImdDataPage />
              : section === 'iot' ? <IoTPage />
                : section === 'locations' ? <LocationsPage />
                  : section === 'reports' ? <ReportsPage />
                    : <SettingsPage />;

  return (
    <WxContext value={ctx}>
      <div className="wx" ref={scrollRef}>
        <header className="wx-header">
          <div className="wx-brand">
            <div className="brand-mark"><Sun size={20} /></div>
            <div className="wx-brand-text"><strong>RenewableIQ</strong><small>WEATHER &amp; SOLAR</small></div>
          </div>
          <div className="wx-header-actions">
            <label className="location-picker">
              <MapPin size={15} />
              <select
                value={locationId ?? ''}
                onChange={(e) => { const next = locations.find((r) => r.id === Number(e.target.value)); if (next) selectLocation(next); }}
                aria-label="Select location"
                disabled={!locations.length}
              >
                {!locations.length && <option value="">{DEFAULT_PLACE}</option>}
                {locations.map((l) => <option key={l.id} value={l.id}>{l.name}{l.is_default ? ' · default' : ''}</option>)}
              </select>
            </label>
            <div className="header-notification-wrap" ref={bellRef}>
              <button
                type="button"
                className={`header-notification-button ${menuOpen ? 'selected' : ''}`}
                aria-label={`Cyclone notifications${unread ? `, ${unread} unread` : ''}`}
                aria-expanded={menuOpen}
                onClick={toggleMenu}
              >
                <Bell size={18} />
                {unread > 0 && <span className="header-notification-badge">{unread > 9 ? '9+' : unread}</span>}
              </button>
              {menuOpen && (
                <div className="header-notification-menu">
                  <div className="header-notification-title"><strong>Cyclone notifications</strong><small>{unread ? `${unread} new` : 'Up to date'}</small></div>
                  {notifications.length ? notifications.slice(0, 5).map((item) => (
                    <div className="header-notification-item" key={item.id}>
                      <i />
                      <div><strong>{item.title}</strong><small>{item.message}</small><time>{new Date(item.time).toLocaleString()}</time></div>
                    </div>
                  )) : <p className="header-notification-empty">No cyclone notifications yet.</p>}
                  <button type="button" className="header-notification-link" onClick={() => goTo('alerts')}>Open cyclone tracker</button>
                </div>
              )}
            </div>
          </div>
        </header>

        <nav className="wx-tabs" aria-label="Weather sections">
          {SECTIONS.map(({ id, label, icon: Icon }) => (
            <button key={id} type="button" className={`wx-tab ${section === id ? 'active' : ''}`} aria-current={section === id ? 'page' : undefined} onClick={() => goTo(id)}>
              <Icon size={16} />{label}
            </button>
          ))}
        </nav>

        {bootError && (
          <div className="wx-banner error" role="alert">
            <span>{bootError} Showing {DEFAULT_PLACE} for now.</span>
            <button type="button" className="refresh" onClick={() => { setBooted(false); boot(); }}><RefreshCw size={14} />Retry</button>
          </div>
        )}

        {booted ? page : <div className="wx-loading"><RefreshCw size={18} className="spin" />Loading your weather workspace…</div>}

        <footer className="app-attribution">
          Weather forecast data: <ExtLink href="https://open-meteo.com/">Open-Meteo</ExtLink> · licensed under <ExtLink href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</ExtLink>. Map tiles © OpenStreetMap contributors.
        </footer>
      </div>
    </WxContext>
  );
}
