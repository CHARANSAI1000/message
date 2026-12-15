import { Mountain } from 'lucide-react';
import { weatherApi } from '../api';
import { dash, ErrorBox, ExtLink, Page, Panel } from '../components/ui';
import { useLoad, useWx } from '../context';
import type { FeedStatus } from '../types';

const statusLabel = (value?: string) =>
  value === 'available' ? 'Feed available' : value === 'not_configured' ? 'Not configured' : value === 'unavailable' ? 'Unavailable' : value || 'Checking';

function FeedCard({ title, item }: { title: string; item?: FeedStatus }) {
  return (
    <div className="hazard-feed">
      <div><strong>{title}</strong><span className={`feed-badge ${item?.status || 'unavailable'}`}>{statusLabel(item?.status)}</span></div>
      <p>{item?.message || 'Loading provider status…'}</p>
      <small>{item?.source || 'Provider status'}</small>
    </div>
  );
}

export default function HazardsPage() {
  const { coords } = useWx();
  const { data, error } = useLoad(() => weatherApi.hazards(coords.lat, coords.lon), [coords.lat, coords.lon]);
  const daily = data?.weather_forecast?.daily;
  const floods = data?.flood?.daily;
  const days = (daily?.time ?? []).map((date, i) => ({
    date, rain: daily?.precipitation_sum?.[i], rainChance: daily?.precipitation_probability_max?.[i], snow: daily?.snowfall_sum?.[i],
    minTemp: daily?.temperature_2m_min?.[i], gust: daily?.wind_gusts_10m_max?.[i],
  }));
  const quakes = data?.earthquakes?.events ?? [];

  return (
    <Page title="Environmental hazards" subtitle="Observed events, official feed status, and forecast indicators for the selected location">
      <ErrorBox error={error} />
      <div className="hazard-grid">
        <FeedCard title="Earthquakes · last 30 days" item={data?.earthquakes} />
        <FeedCard title="Rain, snow, cold and wind forecast" item={data?.weather_forecast} />
        <FeedCard title="River discharge model" item={data?.flood} />
        <FeedCard title="Landslide warnings" item={data?.landslides} />
        <FeedCard title="Official weather and cyclone warnings" item={data?.official_weather_warnings} />
      </div>
      <Panel title="Recent earthquake catalog events" subtitle={`USGS catalog within ${data?.radius_km || 300} km of ${data?.latitude ?? '—'}, ${data?.longitude ?? '—'}`}>
        <div className="table-wrap">
          <table>
            <thead><tr><th>Time (UTC)</th><th>Magnitude</th><th>Place</th><th>Depth km</th><th>Source</th></tr></thead>
            <tbody>
              {quakes.map((e) => (
                <tr key={e.id}>
                  <td>{e.time ? new Date(e.time).toLocaleString() : '—'}</td><td>{dash(e.magnitude)}</td><td>{e.place || '—'}</td><td>{dash(e.depth_km)}</td>
                  <td>{e.url && /^https:\/\//.test(e.url) ? <ExtLink href={e.url}>USGS event</ExtLink> : 'USGS'}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {data?.earthquakes?.status === 'available' && !quakes.length && <p className="muted empty-note">No matching catalog events in this query window. This is not an all-clear.</p>}
        </div>
      </Panel>
      <Panel title="Weather hazard indicators" subtitle="Raw model forecasts; no locally invented risk score">
        <div className="table-wrap">
          <table>
            <thead><tr><th>Date</th><th>Rain mm</th><th>Rain probability %</th><th>Snow cm</th><th>Minimum °C</th><th>Wind gust km/h</th></tr></thead>
            <tbody>{days.map((d) => <tr key={d.date}><td>{d.date}</td><td>{dash(d.rain)}</td><td>{dash(d.rainChance)}</td><td>{dash(d.snow)}</td><td>{dash(d.minTemp)}</td><td>{dash(d.gust)}</td></tr>)}</tbody>
          </table>
          {!days.length && <p className="muted empty-note">Forecast indicators are loading or unavailable.</p>}
        </div>
      </Panel>
      <Panel title="River discharge forecast" subtitle="GloFAS model output for the nearest selected river grid cell">
        <div className="table-wrap">
          <table>
            <thead><tr><th>Date</th><th>Discharge m³/s</th><th>Mean m³/s</th><th>Maximum m³/s</th></tr></thead>
            <tbody>{(floods?.time ?? []).map((date, i) => <tr key={date}><td>{date}</td><td>{dash(floods?.river_discharge?.[i])}</td><td>{dash(floods?.river_discharge_mean?.[i])}</td><td>{dash(floods?.river_discharge_max?.[i])}</td></tr>)}</tbody>
          </table>
          {!floods?.time?.length && <p className="muted empty-note">River model data is loading or unavailable.</p>}
        </div>
        <p className="notice">River discharge values are model output and are not an official flood warning. Local terrain, drainage, exposure, and river selection affect interpretation.</p>
      </Panel>
      <Panel title="Landslide and official warning coverage" subtitle="Warnings must come from verified authorities">
        <div className="alert-state caution">
          <Mountain />
          <div>
            <strong>Some hazard feeds are not connected</strong>
            <p>GSI landslide warning data is not available as a verified structured feed in this app configuration. IMD and NDMA SACHET warning feeds also require an authorized integration. Missing data is unknown, not a confirmation of safety.</p>
          </div>
        </div>
        <p className="notice">
          For active incidents, check <ExtLink href="https://gsi.gov.in/landslide-hazard/">GSI</ExtLink>, <ExtLink href="https://api.imd.gov.in/public/api_reference.html">IMD warnings</ExtLink>, <ExtLink href="https://sachet.ndma.gov.in/">NDMA SACHET</ExtLink>, and local disaster management authorities.
        </p>
      </Panel>
    </Page>
  );
}
