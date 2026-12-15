import { Bell, BellRing, ShieldExclamationPoint } from 'lucide-react';
import { useState } from 'react';
import ThreatMap from '../components/ThreatMap';
import { Page, Panel } from '../components/ui';
import { useWx } from '../context';
import { ALERT_LABEL, formatDistance, formatLatLon, formatTime, splitTrack, stormsToShow } from '../stormMap';
import type { CyclonePoint } from '../types';

type System = { key: string; name: string; observed: CyclonePoint[]; forecast: CyclonePoint[] };
type Permission = NotificationPermission | 'unsupported';

const systemKey = (point: CyclonePoint) => {
  const name = String(point.cyclone_name || '').trim();
  return { key: name ? `name:${name.toLowerCase()}` : 'unnamed-system', name: name || 'System not named yet' };
};
const latLon = (p: CyclonePoint, digits: number) => formatLatLon(p.latitude, p.longitude, digits);
const GDACS_CREDIT = 'Data: GDACS (EC JRC / UN OCHA)';

export default function CyclonePage() {
  const { cyclone, coords, placeName, location, nextName, notifications } = useWx();
  const [permission, setPermission] = useState<Permission>(() => (typeof Notification === 'undefined' ? 'unsupported' : Notification.permission));
  const [focusId, setFocusId] = useState<string | null>(null);
  const active = cyclone.result;
  const error = cyclone.error;
  const status = active?.status;
  const fromGdacs = active?.primary === 'gdacs';

  const observed = active?.track?.observed ?? [];
  const forecast = active?.track?.forecast ?? [];
  const orderedObserved = [...observed].sort((a, b) => Date.parse(a.time || '') - Date.parse(b.time || ''));
  const latestObserved = orderedObserved[orderedObserved.length - 1];
  const nearest = active?.nearest_track_point;

  const { storms, endedOnly } = stormsToShow(active?.storms);
  const focused = storms.find((s) => s.id === focusId) ?? null;
  const featured = focused ?? storms[0] ?? null;
  const featuredLatest = featured ? splitTrack(featured).latest : null;

  const systems = new Map<string, System>();
  const add = (point: CyclonePoint, kind: 'observed' | 'forecast') => {
    const { key, name } = systemKey(point);
    const system = systems.get(key) ?? { key, name, observed: [], forecast: [] };
    system[kind].push(point);
    systems.set(key, system);
  };
  observed.forEach((p) => add(p, 'observed'));
  forecast.forEach((p) => add(p, 'forecast'));
  const cycloneRows = [...systems.values()].map((s) => ({
    ...s,
    current: [...s.observed].sort((a, b) => Date.parse(b.time || '') - Date.parse(a.time || ''))[0],
    next: [...s.forecast].sort((a, b) => Date.parse(a.time || '') - Date.parse(b.time || ''))[0],
  }));

  const checking = !active && !error;
  const noLiveData = !checking && status !== 'active' && status !== 'no_active_system_reported';
  const feedStatus = checking ? 'Checking for cyclone updates…'
    : status === 'active' ? (fromGdacs ? 'Cyclone activity in the region' : 'Cyclone track available')
      : status === 'no_active_system_reported' ? (fromGdacs ? 'No current cyclone reported in the region' : 'No cyclone position in the latest IMD update')
        : 'Live cyclone data unavailable';
  const feedMessage = checking ? 'Checking for the latest report.'
    : error ? `The app’s cyclone feed could not be reached (${error}). The map shows your location only. Missing data is not an all-clear.`
      : status === 'active' ? (fromGdacs
        ? 'The map shows the current storm track, forecast path and wind-impact areas reported by GDACS. Paths can change; follow IMD bulletins and local authorities.'
        : 'The map shows the latest position and forecast points received from IMD.')
        : status === 'no_active_system_reported' ? (fromGdacs
          ? `GDACS reports no current tropical cyclone near India.${endedOnly ? ' Recent storms are shown greyed.' : ''} No storm on the map is not an all-clear.`
          : 'This feed has no track right now. A missing track is not an all-clear.')
          : 'The cyclone data sources could not be reached right now. The map shows your location only. Missing data is not an all-clear.';

  const stormInside = storms.some((s) => s.affected_location);
  const insideWarning = stormInside || !!(active?.location_inside_wind_area?.length || active?.location_inside_forecast_cone);
  const currentStorms = storms.filter((s) => s.current);
  const nearestStorm = [...currentStorms].sort((a, b) => (a.distance_km ?? Infinity) - (b.distance_km ?? Infinity))[0];
  const distanceKm = !fromGdacs && nearest?.distance_km != null ? nearest.distance_km : nearestStorm?.distance_km ?? null;
  const impact = insideWarning ? 'Your selected area is inside a cyclone warning zone.'
    : currentStorms.length || nearest ? 'No warning zone covers your location in this data. This does not prove it is safe.'
      : 'No current storm affects your location in this data. This does not prove it is safe.';
  const impactDetail = active?.location_inside_wind_area?.length ? `Wind warning areas: ${active.location_inside_wind_area.join(', ')}`
    : active?.location_inside_forecast_cone ? 'Your area is inside the forecast area.'
      : 'Distance and warnings appear here when a storm is reported.';

  const enableNotifications = async () => {
    if (typeof Notification === 'undefined') return;
    setPermission(await Notification.requestPermission());
  };

  const showImdLayers = !fromGdacs;
  const mapTitle = focused ? `${focused.name}${focused.current ? '' : ' (ended)'}`
    : showImdLayers && latestObserved ? 'Cyclone position and forecast path'
      : currentStorms.length ? 'Current storms in the region'
        : storms.length ? 'Recent storms (ended)' : 'Cyclone map';
  const mapSubtitle = focused && featuredLatest
    ? `${ALERT_LABEL[focused.alert_level]} · last position ${formatTime(featuredLatest.time)} · ${formatLatLon(featuredLatest.lat, featuredLatest.lon)}`
    : showImdLayers && latestObserved
      ? `${latestObserved.cyclone_name || 'Cyclone'} · Reported ${latestObserved.time || 'time not provided'} · ${latLon(latestObserved, 4)}`
      : storms.length ? `${storms.length} storm${storms.length === 1 ? '' : 's'} · tap a storm in the list to zoom to it`
        : `No storm to show · centred on ${location?.name || placeName || 'your location'}`;
  const mapNote = (
    <>
      {showImdLayers && latestObserved ? 'The red swirl marks the last position reported by IMD; it may not be the cyclone’s exact position right now. ' : ''}
      {storms.length ? 'Storm positions are reported every few hours; forecast points (hollow) are estimates, not exact future locations. ' : ''}
      {GDACS_CREDIT}{showImdLayers && active?.source ? ` · ${active.source}` : ''}.
    </>
  );

  return (
    <Page title="Cyclone tracker" subtitle="See the latest reported cyclone position, forecast path, and information for your area.">
      <div className={`alert-state cyclone-feed-status ${status === 'active' ? 'danger' : 'caution'}`}>
        <ShieldExclamationPoint />
        <div><strong>{feedStatus}</strong><p>{feedMessage}</p></div>
        <span className="cyclone-updated">Last checked {active?.last_checked_at ? new Date(active.last_checked_at).toLocaleTimeString() : cyclone.checkedAt ? new Date(cyclone.checkedAt).toLocaleTimeString() : '—'} · checks every minute</span>
      </div>
      {!checking && (
        <div className="cyclone-summary-grid">
          <section className="cyclone-summary-card">
            <span>{featured && !featured.current ? 'LAST POSITION OF A RECENT STORM' : 'LAST REPORTED CYCLONE POSITION'}</span>
            {showImdLayers && latestObserved && !focused ? (
              <>
                <strong>{latestObserved.cyclone_name || 'Cyclone'}</strong>
                <b>{latLon(latestObserved, 4)}</b>
                <small>Reported {latestObserved.time || 'time not provided'} · Wind {latestObserved.wind_kmph != null ? `${latestObserved.wind_kmph} km/h` : 'not reported'} {latestObserved.category ? `· ${latestObserved.category}` : ''}</small>
              </>
            ) : featured && featuredLatest ? (
              <>
                <strong>{featured.name}{featured.current ? '' : ' · ended'}</strong>
                <b>{formatLatLon(featuredLatest.lat, featuredLatest.lon, 2)}</b>
                <small>
                  {ALERT_LABEL[featured.alert_level]} · reported {formatTime(featuredLatest.time)}
                  {featuredLatest.category ? ` · ${featuredLatest.category}` : ''}
                  {featured.max_wind_kmph != null ? ` · peak wind about ${featured.max_wind_kmph} km/h` : ''}
                </small>
              </>
            ) : (
              <><strong className="cyclone-empty-value">No position reported</strong><small>The map will show a swirl when a cyclone position is available.</small></>
            )}
          </section>
          <section className="cyclone-summary-card">
            <span>YOUR AREA · {location?.name || 'SELECTED LOCATION'}</span>
            <strong className={insideWarning ? 'cyclone-impact-warning' : ''}>{impact}</strong>
            <b>{distanceKm != null ? `${Math.round(distanceKm).toLocaleString('en-IN')} km from the nearest current storm position` : currentStorms.length || nearest ? 'Distance not available' : 'No current storm in the region'}</b>
            <small>{stormInside ? `Inside the ${storms.filter((s) => s.affected_location).map((s) => s.name).join(', ')} orange/red wind-impact area.` : impactDetail}</small>
          </section>
        </div>
      )}
      <Panel title="Cyclone map" subtitle={fromGdacs ? 'Swirl = latest storm position · hollow dots = forecast · shaded = wind-impact areas · blue = your location' : 'Red swirl = last reported cyclone position · Yellow = forecast position · Blue = your location'}>
        <ThreatMap
          latitude={coords.lat}
          longitude={coords.lon}
          locationName={location?.name || placeName || 'Your location'}
          observed={showImdLayers ? observed : undefined}
          forecast={showImdLayers ? forecast : undefined}
          windZones={showImdLayers ? active?.wind_zones : undefined}
          cone={showImdLayers ? active?.forecast_cone_geometry ?? null : null}
          storms={storms}
          focusId={focused?.id ?? null}
          title={mapTitle}
          subtitle={mapSubtitle}
          note={mapNote}
        />
        {storms.length > 0 && (
          <div className="storm-list">
            <div className="storm-list-head">
              <strong>{endedOnly ? 'Recent storms (ended)' : 'Current storms'}</strong>
              {focused && <button type="button" className="storm-show-all" onClick={() => setFocusId(null)}>Show all</button>}
            </div>
            <ul>
              {storms.map((storm) => {
                const latest = splitTrack(storm).latest;
                return (
                  <li key={storm.id}>
                    <button type="button" className={`storm-row ${storm.current ? '' : 'ended'} ${focused?.id === storm.id ? 'selected' : ''}`}
                      aria-pressed={focused?.id === storm.id} onClick={() => setFocusId(focused?.id === storm.id ? null : storm.id)}>
                      <span className="storm-row-main">
                        <strong>{storm.name}</strong>
                        <span className={`storm-badge storm-badge-${storm.alert_level}`}>{ALERT_LABEL[storm.alert_level]}</span>
                        {!storm.current && <span className="storm-badge storm-badge-ended">Ended</span>}
                        {storm.affected_location && <span className="storm-badge storm-badge-inside">Inside a warning zone</span>}
                      </span>
                      <small>
                        {formatDistance(storm.distance_km)} · updated {formatTime(storm.updated || latest?.time)}
                        {latest?.category ? ` · ${latest.category}` : ''}
                      </small>
                    </button>
                  </li>
                );
              })}
            </ul>
          </div>
        )}
      </Panel>
      <Panel title="Cyclone watch list" subtitle="Names and positions appear here when the tracker reports a current system.">
        <div className="cyclone-watch-heading">
          <div>
            <strong>{cycloneRows.length ? `${cycloneRows.length} reported system${cycloneRows.length === 1 ? '' : 's'}` : 'No current cyclone positions'}</strong>
            <small>“Next position” is a forecast point, not the cyclone’s exact future location.</small>
          </div>
        </div>
        <div className="cyclone-next-name">
          <span>NEXT ASSIGNED CYCLONE NAME</span>
          <strong>{nextName?.name || 'No names left'}</strong>
          <small>{nextName ? `Contributed by ${nextName.country}. Follows ${nextName.after}. A name is assigned only after a storm reaches cyclone strength; this does not predict that one will form.` : 'The published name sequence is complete.'}</small>
        </div>
        <div className="table-wrap">
          <table>
            <thead><tr><th>Cyclone / system</th><th>Last reported location</th><th>Wind / category</th><th>Next forecast point</th><th>Reported time</th></tr></thead>
            <tbody>
              {cycloneRows.length ? cycloneRows.map((row) => (
                <tr key={row.key}>
                  <td><strong>{row.name}</strong></td>
                  <td>{row.current ? latLon(row.current, 2) : 'Not reported'}</td>
                  <td>{row.current?.wind_kmph || '—'}{row.current?.wind_kmph ? ' km/h' : ''}{row.current?.category ? ` · ${row.current.category}` : ''}</td>
                  <td>{row.next ? `${latLon(row.next, 2)}${row.next.time ? ` · ${formatTime(row.next.time)}` : ''}` : 'No forecast point'}</td>
                  <td>{row.current?.time ? formatTime(row.current.time) : 'Not provided'}</td>
                </tr>
              )) : (
                <tr><td colSpan={5}>{noLiveData ? 'Live cyclone data could not be loaded. This does not mean there is no danger.' : 'No current cyclone position was returned in the latest check. This does not mean there is no danger.'}</td></tr>
              )}
            </tbody>
          </table>
        </div>
        <p className="notice">A future cyclone’s name or formation date cannot be known in advance. A name appears here after a system is reported and named. For safety instructions, follow IMD and your local authorities.</p>
      </Panel>
      <Panel title="Cyclone notifications" subtitle="Get an in-app record and optional browser alert when a new system appears in the track.">
        <div className="cyclone-notification-controls">
          <button type="button" className="viewer-link" onClick={() => void enableNotifications()} disabled={permission === 'granted' || permission === 'unsupported'}>
            {permission === 'granted' ? <><BellRing size={15} /> Browser alerts enabled</>
              : permission === 'unsupported' ? <><Bell size={15} /> Browser alerts unavailable</>
                : <><Bell size={15} /> {permission === 'denied' ? 'Allow alerts in browser settings' : 'Enable browser alerts'}</>}
          </button>
          <small>Checks run every minute while this module is open and the tab is visible. Browser alerts need permission; the in-app list is saved on this device.</small>
        </div>
        {notifications.length ? (
          <div className="cyclone-notification-list">
            {notifications.map((item) => (
              <div key={item.id}>
                <span className="notification-dot" />
                <div><strong>{item.title}</strong><small>{item.message}</small></div>
                <time>{new Date(item.time).toLocaleString()}</time>
              </div>
            ))}
          </div>
        ) : <p className="notice">No new systems have been detected since this tracker was opened.</p>}
      </Panel>
    </Page>
  );
}
