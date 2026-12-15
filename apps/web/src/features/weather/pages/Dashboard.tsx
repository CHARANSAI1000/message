import { Activity, BatteryCharging, CloudRain, CloudSun, Compass, Droplets, Gauge, RefreshCw, Sun, TriangleExclamationPoint, Wind } from 'lucide-react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Area, AreaChart, Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { friendlyError, weatherApi } from '../api';
import { ErrorBox, Metric, Page, Panel, tooltipProps } from '../components/ui';
import { useWx } from '../context';
import type { CycloneResponse, ForecastResponse, IotResponse, SolarResponse, WeatherResponse } from '../types';

type Snapshot = { weather: WeatherResponse; forecast: ForecastResponse; solar: SolarResponse; alerts: CycloneResponse; iot: IotResponse };

const weekday = (value: string) => new Date(value).toLocaleDateString(undefined, { weekday: 'short' });
const withUnit = (value: unknown, unit: string) => (value != null ? `${String(value)}${unit}` : '—');

export default function Dashboard() {
  const { coords, placeName, config } = useWx();
  const [lat, setLat] = useState(coords.lat);
  const [lon, setLon] = useState(coords.lon);
  const [watts, setWatts] = useState(config.panel_watts);
  const [data, setData] = useState<Snapshot | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);

  // The five requests go out together; the shell remounts this page when the location changes.
  const load = useCallback(async (q: { lat: number; lon: number; watts: number; battery: number }, isLive: () => boolean = () => true) => {
    setLoading(true); setError('');
    try {
      const [weather, forecast, solar, alerts, iot] = await Promise.all([
        weatherApi.current(q.lat, q.lon), weatherApi.forecast(q.lat, q.lon), weatherApi.solarForecast(q.lat, q.lon, q.watts),
        weatherApi.cyclone(q.lat, q.lon), weatherApi.iot(q.watts, q.battery),
      ]);
      if (isLive()) setData({ weather, forecast, solar, alerts, iot });
    } catch (e) {
      if (isLive()) setError(friendlyError(e, 'Unable to load dashboard'));
    } finally {
      if (isLive()) setLoading(false);
    }
  }, []);

  useEffect(() => {
    let live = true;
    void load({ lat: coords.lat, lon: coords.lon, watts: config.panel_watts, battery: config.battery_capacity_wh }, () => live);
    return () => { live = false; };
  }, [load, coords.lat, coords.lon, config.panel_watts, config.battery_capacity_wh]);

  const reload = () => void load({ lat, lon, watts, battery: config.battery_capacity_wh });
  const current = data?.weather.current ?? {};
  const daily = useMemo(() => {
    const d = data?.forecast.data?.daily;
    return (d?.time ?? []).map((date, i) => ({ day: weekday(date), temp: d?.temperature_2m_max?.[i] ?? 0, rain: d?.precipitation_sum?.[i] ?? 0 }));
  }, [data]);
  const solarDaily = data?.solar.daily ?? [];
  const todaySolar = solarDaily[0]?.estimated_energy_kwh ?? 0;
  const iot = data?.iot;
  const active = data?.alerts.status === 'active';
  const refreshed = current.time ? new Date(String(current.time)).toLocaleString() : '—';

  return (
    <Page
      title="Weather & Solar Overview"
      subtitle={`Forecast-driven monitoring · ${placeName} · ${lat.toFixed(4)}, ${lon.toFixed(4)}`}
      actions={<button type="button" className="refresh" onClick={reload} disabled={loading}><RefreshCw size={16} className={loading ? 'spin' : ''} />{loading ? 'Updating' : 'Refresh data'}</button>}
    >
      <form className="controls" onSubmit={(e) => { e.preventDefault(); reload(); }}>
        <label>Latitude<input type="number" step="0.001" min="-90" max="90" value={lat} onChange={(e) => setLat(Number(e.target.value))} /></label>
        <label>Longitude<input type="number" step="0.001" min="-180" max="180" value={lon} onChange={(e) => setLon(Number(e.target.value))} /></label>
        <label>Solar panel (W)<input type="number" min="1" value={watts} onChange={(e) => setWatts(Math.max(1, Number(e.target.value)))} /></label>
        <button type="submit" disabled={loading}>Apply location</button>
      </form>
      <ErrorBox error={error} />
      <div className="metric-grid">
        <Metric label="Temperature" value={withUnit(current.temperature_2m, '°C')} detail="Current air temperature" icon={<CloudSun />} />
        <Metric label="Feels like" value={withUnit(current.apparent_temperature, '°C')} detail="Apparent temperature" icon={<CloudSun />} />
        <Metric label="Wind speed" value={withUnit(current.wind_speed_10m, ' km/h')} detail={`Gust ${current.wind_gusts_10m ?? '—'} km/h`} icon={<Wind />} />
        <Metric label="Humidity" value={withUnit(current.relative_humidity_2m, '%')} detail={`Cloud cover ${current.cloud_cover ?? '—'}%`} icon={<Droplets />} />
        <Metric label="Pressure" value={withUnit(current.pressure_msl, ' hPa')} detail="Mean sea-level pressure" icon={<Gauge />} />
        <Metric label="Wind direction" value={withUnit(current.wind_direction_10m, '°')} detail="Direction from north" icon={<Compass />} />
        <Metric label="Rainfall" value={withUnit(current.precipitation, ' mm')} detail="Current precipitation" icon={<CloudRain />} />
        <Metric label="Solar estimate today" value={`${todaySolar.toFixed(2)} kWh`} detail={`${watts} W panel · model estimate`} icon={<Sun />} />
      </div>
      <div className="two-col">
        <Panel title="7-day weather outlook" subtitle="Daily maximum temperature and precipitation">
          <div className="chart">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={daily}>
                <defs>
                  <linearGradient id="wxTempFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#f6a94b" stopOpacity={0.3} />
                    <stop offset="95%" stopColor="#f6a94b" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="day" /><YAxis width={36} /><Tooltip {...tooltipProps} />
                <Area type="monotone" dataKey="temp" name="Max temp °C" stroke="#f6a94b" fill="url(#wxTempFill)" />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </Panel>
        <Panel title="Estimated solar generation" subtitle="Daily energy based on forecast solar irradiation">
          <div className="chart">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={solarDaily}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="date" tickFormatter={(v: string) => weekday(v)} /><YAxis width={36} /><Tooltip {...tooltipProps} />
                <Bar dataKey="estimated_energy_kwh" name="Estimated kWh" fill="#e8ad45" radius={[5, 5, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Panel>
      </div>
      <div className="two-col">
        <Panel title="Virtual solar & battery" subtitle="Synthetic telemetry for development and testing">
          {iot && (
            <div className="iot-grid">
              <div className="iot-stat"><Sun /><span>Estimated panel output</span><strong>{iot.panel.estimated_power_w} W</strong></div>
              <div className="iot-stat"><BatteryCharging /><span>Battery state of charge</span><strong>{iot.battery.state_of_charge_pct}%</strong><div className="progress"><i style={{ width: `${Math.max(0, Math.min(100, iot.battery.state_of_charge_pct))}%` }} /></div></div>
              <div className="iot-stat"><Gauge /><span>Simulated battery voltage</span><strong>{iot.battery.voltage_v} V</strong></div>
              <div className="iot-stat"><Activity /><span>Stored energy estimate</span><strong>{iot.battery.estimated_energy_wh} Wh</strong></div>
            </div>
          )}
          <p className="notice">Demo only: these values are generated by software. No physical IoT equipment is connected.</p>
        </Panel>
        <Panel title="Cyclone & severe weather alerts" subtitle="Official alert integration status">
          <div className={`alert-state ${active ? 'danger' : 'caution'}`}>
            <TriangleExclamationPoint />
            <div>
              <strong>{active ? 'Cyclone update available' : 'Live cyclone update unavailable'}</strong>
              <p>Open the cyclone tracker for the latest reported position. Missing information does not mean conditions are safe.</p>
            </div>
          </div>
          <p className="notice">Do not use this demo as an emergency warning service. Verify alerts through IMD and local authorities.</p>
        </Panel>
      </div>
      <p className="page-foot">Solar generation is an estimate · Last refreshed {refreshed}</p>
    </Page>
  );
}
