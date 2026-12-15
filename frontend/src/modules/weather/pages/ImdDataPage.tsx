import { Download, ExternalLink, Radar, RefreshCw, ShieldExclamationPoint, TriangleExclamationPoint } from 'lucide-react';
import { useState } from 'react';
import { friendlyError, weatherApi } from '../api';
import { ErrorBox, ExtLink, Page, Panel } from '../components/ui';
import { useLoad, useWx } from '../context';
import type { ImdFeedResult } from '../types';

const statusText = (status?: string) =>
  status === 'available' ? 'Feed data received'
    : status === 'credentials_required' ? 'IMD API credential required'
      : status === 'unauthorized' ? 'IMD rejected the credential'
        : status === 'unavailable' ? 'IMD feed unavailable' : status || 'Ready';

export default function ImdDataPage() {
  const { coords, placeName } = useWx();
  const catalog = useLoad(() => weatherApi.imdFeeds(), []);
  const feeds = catalog.data?.feeds ?? [];
  const [feedId, setFeedId] = useState('district-warning');
  const [identifier, setIdentifier] = useState('');
  const [stationId, setStationId] = useState('');
  const [result, setResult] = useState<ImdFeedResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const selected = feeds.find((feed) => feed.id === feedId);

  const pick = (id: string) => { setFeedId(id); setResult(null); };
  const load = async () => {
    if (!selected?.supported) return;
    setLoading(true); setError(''); setResult(null);
    try {
      setResult(await weatherApi.imdFeed(feedId, { identifier, stationId: feedId === 'aws-arg-observations' ? stationId : '', lat: coords.lat, lon: coords.lon }));
    } catch (e) {
      setError(friendlyError(e, 'Unable to load IMD data'));
    } finally {
      setLoading(false);
    }
  };

  return (
    <Page title="India Meteorological Department" subtitle="Official weather, rainfall, warnings, marine and cyclone data for India">
      <Panel title="Live weather radar" subtitle="View rain echoes and their movement">
        <div className="imd-radar-card">
          <Radar size={38} />
          <div>
            <strong>The radar viewer opens in a separate tab</strong>
            <p>IMD’s radar animation cannot be embedded here. Open it directly; it may take a few seconds to load.</p>
            <ExtLink className="viewer-link" href="https://mausam.imd.gov.in/responsive/radar_animation.php"><ExternalLink size={15} />Open live radar</ExtLink>
          </div>
        </div>
        <p className="notice">Radar shows precipitation echoes. It is not a cyclone track or a guarantee of conditions at every village.</p>
      </Panel>
      <Panel title="IMD API feed browser" subtitle="Choose a documented feed and enter its IMD station, district, state or subdivision ID where needed">
        <ErrorBox error={catalog.error} />
        <div className="imd-feed-controls">
          <label>Official product
            <select value={feedId} onChange={(e) => pick(e.target.value)}>
              {feeds.map((feed) => <option key={feed.id} value={feed.id}>{feed.category} · {feed.name}{feed.supported ? '' : ' · schema unavailable'}</option>)}
            </select>
          </label>
          <label>Station / administrative ID <span>(optional; required for some products)</span>
            <input value={identifier} onChange={(e) => setIdentifier(e.target.value)} placeholder="IMD station / district / state ID" />
          </label>
          {feedId === 'aws-arg-observations' && (
            <label>Station ID <input value={stationId} onChange={(e) => setStationId(e.target.value)} placeholder="Station ID (sid)" /></label>
          )}
          <button type="button" className="primary" onClick={() => void load()} disabled={!selected?.supported || loading}>
            {loading ? <RefreshCw className="spin" size={15} /> : <Download size={15} />}Fetch official data
          </button>
        </div>
        {selected && !selected.supported && (
          <div className="alert-state caution">
            <TriangleExclamationPoint />
            <div>
              <strong>Request details are not published in IMD’s public reference</strong>
              <p>This product appears in IMD’s API index, but the public documentation does not provide a request URL and parameters. The app will not guess the endpoint. Check the <ExtLink href="https://api.imd.gov.in/public/api_reference.html">IMD API reference</ExtLink> or request its authorized integration details.</p>
            </div>
          </div>
        )}
        <ErrorBox error={error} />
        {result && (
          <>
            <div className={`alert-state ${result.status === 'available' ? 'ok' : 'caution'}`}>
              <ShieldExclamationPoint />
              <div><strong>{statusText(result.status)}</strong><p>{result.message || `Source: ${result.source || 'India Meteorological Department'}`}</p></div>
            </div>
            {result.status === 'credentials_required' && (
              <p className="notice">An API authorization issued by IMD has to be configured on the server by an administrator. Portal login credentials are not API tokens. The browser never receives the secret.</p>
            )}
            {result.data !== undefined && (
              <div className="imd-response">
                <div className="imd-response-head"><strong>Raw response from IMD</strong><span>{result.requested_at ? new Date(result.requested_at).toLocaleString() : ''}</span></div>
                <pre>{JSON.stringify(result.data, null, 2)}</pre>
              </div>
            )}
          </>
        )}
        <p className="notice">Selected location: {placeName} · {coords.lat.toFixed(4)}, {coords.lon.toFixed(4)}. IMD uses product-specific station or administrative IDs for many feeds; coordinates only apply to products whose documented request accepts latitude and longitude.</p>
      </Panel>
      <Panel title="Products in the IMD reference" subtitle={`${feeds.length} listed products · documented feeds can be queried above`}>
        <div className="imd-products">
          {feeds.map((feed) => (
            <button type="button" key={feed.id} className={`imd-product ${feedId === feed.id ? 'selected' : ''}`} onClick={() => pick(feed.id)}>
              <span>{feed.category}</span><strong>{feed.name}</strong>
              <small>{feed.supported ? `API path: ${feed.path ?? '—'}` : 'Listed by IMD; request schema not published'}</small>
            </button>
          ))}
        </div>
        <p className="notice">The IMD reference lists forecasts, nowcasts, observations, warnings, rainfall, marine, cyclone, astronomy, highway, radar, lightning, agromet and seasonal products. The publicly documented endpoints are available through this browser once API authorization is configured. Cyclone track, wind warning and cone data also appear in the Cyclone tracker.</p>
      </Panel>
      <Panel title="Official source links" subtitle="Open the original IMD products directly">
        <div className="imd-links">
          <ExtLink href="https://api.imd.gov.in/public/api_reference.html"><ExternalLink size={15} /> IMD API reference</ExtLink>
          <ExtLink href="https://mausam.imd.gov.in/responsive/radar_animation.php"><Radar size={15} /> Radar animation</ExtLink>
          <ExtLink href="https://mausam.imd.gov.in/responsive/satellite.php"><ExternalLink size={15} /> Satellite imagery</ExtLink>
          <ExtLink href="https://mausam.imd.gov.in/responsive/cycloneinformation.php"><ExternalLink size={15} /> Cyclone bulletins</ExtLink>
        </div>
      </Panel>
    </Page>
  );
}
