import { Download, RefreshCw } from 'lucide-react';
import { useState } from 'react';
import { Area, AreaChart, Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { friendlyError, weatherApi } from '../api';
import { dash, ErrorBox, Page, Panel, tooltipProps } from '../components/ui';
import { useLoad, useWx } from '../context';
import type { ReportPeriod } from '../types';

const hhmm = (value?: string | null) => (value ? value.slice(11, 16) : '—');

export function WeatherPage() {
  const { coords, placeName } = useWx();
  const { data, error } = useLoad(() => weatherApi.forecast(coords.lat, coords.lon), [coords.lat, coords.lon]);
  const d = data?.data?.daily;
  const rows = (d?.time ?? []).map((date, i) => ({
    date,
    high: d?.temperature_2m_max?.[i], low: d?.temperature_2m_min?.[i], rain: d?.precipitation_sum?.[i],
    wind: d?.wind_speed_10m_max?.[i], gust: d?.wind_gusts_10m_max?.[i], sunrise: d?.sunrise?.[i], sunset: d?.sunset?.[i],
  }));
  return (
    <Page title="Weather forecast" subtitle="Current conditions and seven-day forecast">
      <ErrorBox error={error} />
      <Panel title="Seven-day outlook" subtitle={`Forecast values for ${placeName}`}>
        <div className="chart">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={rows}>
              <CartesianGrid strokeDasharray="3 3" vertical={false} />
              <XAxis dataKey="date" /><YAxis width={36} /><Tooltip {...tooltipProps} />
              <Area dataKey="high" name="High °C" stroke="#f2b550" fill="#f2b550" fillOpacity={0.18} />
              <Area dataKey="low" name="Low °C" stroke="#73a7dc" fill="#73a7dc" fillOpacity={0.08} />
            </AreaChart>
          </ResponsiveContainer>
        </div>
        <div className="table-wrap">
          <table>
            <thead><tr><th>Date</th><th>Rain mm</th><th>Wind km/h</th><th>Gust km/h</th><th>Sunrise</th><th>Sunset</th></tr></thead>
            <tbody>{rows.map((r) => <tr key={r.date}><td>{r.date}</td><td>{dash(r.rain)}</td><td>{dash(r.wind)}</td><td>{dash(r.gust)}</td><td>{hhmm(r.sunrise)}</td><td>{hhmm(r.sunset)}</td></tr>)}</tbody>
          </table>
        </div>
      </Panel>
    </Page>
  );
}

export function SolarPage() {
  const { coords, config } = useWx();
  const watts = config.panel_watts;
  const { data, error } = useLoad(() => weatherApi.solarForecast(coords.lat, coords.lon, watts), [coords.lat, coords.lon, watts]);
  const daily = data?.daily ?? [];
  return (
    <Page title="Solar analytics" subtitle="Seven-day solar generation forecast · estimates, not measured output">
      <ErrorBox error={error} />
      <Panel title="Estimated daily generation" subtitle={`Based on forecast sunlight and a ${watts} W system`}>
        <div className="chart">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={daily}>
              <CartesianGrid strokeDasharray="3 3" vertical={false} />
              <XAxis dataKey="date" /><YAxis width={36} /><Tooltip {...tooltipProps} />
              <Bar dataKey="estimated_energy_kwh" name="Forecast kWh" fill="#e8ad45" radius={[5, 5, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
        <div className="table-wrap">
          <table>
            <thead><tr><th>Date</th><th>Peak sun hours</th><th>Estimated Wh</th><th>Estimated kWh</th></tr></thead>
            <tbody>{daily.map((r) => <tr key={r.date}><td>{r.date}</td><td>{r.peak_sun_hours}</td><td>{r.estimated_energy_wh}</td><td>{r.estimated_energy_kwh}</td></tr>)}</tbody>
          </table>
        </div>
        <p className="notice">{data?.method || 'Forecast estimate. Not actual measured generation.'}</p>
      </Panel>
      <Panel title="Hourly solar radiation and output" subtitle="Forecast irradiance (W/m²) and estimated output (W)">
        <div className="chart">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={(data?.hourly ?? []).slice(0, 48)}>
              <CartesianGrid strokeDasharray="3 3" vertical={false} />
              <XAxis dataKey="time" tickFormatter={(v: string) => v.slice(11, 16)} /><YAxis width={40} /><Tooltip {...tooltipProps} />
              <Area dataKey="irradiance_w_m2" name="Radiation W/m²" stroke="#83b8e5" fill="#83b8e5" fillOpacity={0.14} />
              <Area dataKey="estimated_power_w" name="Estimated output W" stroke="#e8ad45" fill="#e8ad45" fillOpacity={0.15} />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      </Panel>
    </Page>
  );
}

function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.rel = 'noopener';
  document.body.appendChild(a);
  a.click();
  a.remove();
  // Give the browser a moment to start the download before releasing the blob.
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export function ReportsPage() {
  const { coords, config } = useWx();
  const watts = config.panel_watts;
  const [period, setPeriod] = useState<ReportPeriod>('weekly');
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState('');
  const { data: report, error } = useLoad(() => weatherApi.report(period, coords.lat, coords.lon, watts), [period, coords.lat, coords.lon, watts]);
  const days = report?.days ?? [];

  async function download() {
    setDownloading(true); setDownloadError('');
    try {
      const { blob, filename } = await weatherApi.exportReport(coords.lat, coords.lon, watts, 7);
      saveBlob(blob, filename);
    } catch (e) {
      setDownloadError(friendlyError(e, 'Could not download the report'));
    } finally {
      setDownloading(false);
    }
  }

  return (
    <Page title="Reports & analytics" subtitle="Weather, rainfall, wind, and estimated solar summaries">
      <ErrorBox error={error || downloadError} />
      <div className="report-controls">
        <label>Report period
          <select value={period} onChange={(e) => setPeriod(e.target.value as ReportPeriod)}>
            <option value="daily">Daily</option>
            <option value="weekly">Weekly</option>
            <option value="monthly">Monthly solar estimate</option>
          </select>
        </label>
        <button type="button" className="refresh" onClick={() => void download()} disabled={downloading}>
          {downloading ? <RefreshCw size={16} className="spin" /> : <Download size={16} />}Download CSV
        </button>
      </div>
      {period === 'monthly' && report && <p className="notice notice-top">Estimated monthly generation: <strong>{dash(report.monthly_estimate_kwh)} kWh</strong>. {report.method}</p>}
      <Panel title={`${period[0].toUpperCase() + period.slice(1)} report`} subtitle="Weather metrics for the selected location">
        <div className="chart">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={days}>
              <CartesianGrid strokeDasharray="3 3" vertical={false} />
              <XAxis dataKey="date" /><YAxis width={36} /><Tooltip {...tooltipProps} />
              <Bar dataKey="rainfall_mm" name="Rain mm" fill="#5a9bd6" />
              <Bar dataKey="solar_estimate_kwh" name="Solar kWh estimate" fill="#e8ad45" />
            </BarChart>
          </ResponsiveContainer>
        </div>
        <div className="table-wrap">
          <table>
            <thead><tr><th>Date</th><th>High °C</th><th>Low °C</th><th>Rain mm</th><th>Wind km/h</th><th>Solar estimate kWh</th></tr></thead>
            <tbody>{days.map((r) => <tr key={r.date}><td>{r.date}</td><td>{dash(r.temperature_max_c)}</td><td>{dash(r.temperature_min_c)}</td><td>{dash(r.rainfall_mm)}</td><td>{dash(r.wind_max_kmh)}</td><td>{dash(r.solar_estimate_kwh)}</td></tr>)}</tbody>
          </table>
        </div>
      </Panel>
    </Page>
  );
}
