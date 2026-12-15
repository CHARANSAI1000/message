/** Thin wrapper over the shared HTTP client for the weather module's endpoints. */
import { ApiError, request } from '../../shared/api/client';
import type {
  CycloneResponse, ForecastResponse, GeocodingResult, HazardsResponse, ImdFeed, ImdFeedResult, IotResponse, Location,
  LocationInput, ReportPeriod, ReportResponse, ReverseResult, SimulationConfig, SolarResponse, SolarSummary, WeatherResponse,
} from './types';

export const WEATHER_BASE = '/api/v1/weather';

type Params = Record<string, string | number | boolean | null | undefined>;

/** Joins the module prefix, a path and query params; empty/undefined params are dropped, everything is encoded. */
export function buildPath(path: string, params?: Params): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params ?? {})) {
    if (value === undefined || value === null || value === '') continue;
    query.set(key, String(value));
  }
  const qs = query.toString();
  return `${WEATHER_BASE}${path}${qs ? `?${qs}` : ''}`;
}

const seg = (value: string | number) => encodeURIComponent(String(value));
const get = <T>(path: string, params?: Params) => request<T>('GET', buildPath(path, params));

export const weatherApi = {
  current: (lat: number, lon: number) => get<WeatherResponse>('/current', { lat, lon }),
  forecast: (lat: number, lon: number, days = 7) => get<ForecastResponse>('/forecast', { lat, lon, days }),
  solarForecast: (lat: number, lon: number, panelWatts: number) =>
    get<SolarResponse>('/solar/forecast', { lat, lon, panel_watts: panelWatts }),
  solarSummary: (lat: number, lon: number, panelWatts: number) =>
    get<SolarSummary>('/solar/summary', { lat, lon, panel_watts: panelWatts }),
  cyclone: (lat: number, lon: number) => get<CycloneResponse>('/alerts/cyclone', { lat, lon }),
  hazards: (lat: number, lon: number, radiusKm?: number) => get<HazardsResponse>('/hazards', { lat, lon, radius_km: radiusKm }),

  imdFeeds: () => get<{ feeds: ImdFeed[] }>('/imd/feeds'),
  imdFeed: (feed: string, opts: { identifier?: string; stationId?: string; lat: number; lon: number }) =>
    get<ImdFeedResult>(`/imd/feeds/${seg(feed)}`, {
      identifier: opts.identifier?.trim(), station_id: opts.stationId?.trim(), lat: opts.lat, lon: opts.lon,
    }),

  iot: (panelWatts: number, batteryWh: number) => get<IotResponse>('/iot/simulated', { panel_watts: panelWatts, battery_wh: batteryWh }),
  simulationConfig: () => get<SimulationConfig>('/iot/simulation/config'),
  saveSimulationConfig: (config: SimulationConfig) => request<SimulationConfig>('POST', buildPath('/iot/simulation/config'), config),

  locations: () => get<Location[]>('/locations'),
  createLocation: (body: LocationInput) => request<Location>('POST', buildPath('/locations'), body),
  updateLocation: (id: number, body: LocationInput) => request<Location>('PUT', buildPath(`/locations/${seg(id)}`), body),
  setDefaultLocation: (id: number) => request<Location>('POST', buildPath(`/locations/${seg(id)}/default`)),
  deleteLocation: (id: number) => request<void>('DELETE', buildPath(`/locations/${seg(id)}`)),
  searchLocations: (q: string) => get<{ results: GeocodingResult[] }>('/locations/search', { q }),
  reverseLocation: (lat: number, lon: number) => get<ReverseResult>('/locations/reverse', { lat, lon }),

  report: (period: ReportPeriod, lat: number, lon: number, panelWatts: number) =>
    get<ReportResponse>(`/reports/${seg(period)}`, { lat, lon, panel_watts: panelWatts }),

  /** CSV export: fetched same-origin with the session cookie; the caller saves the Blob. */
  async exportReport(lat: number, lon: number, panelWatts: number, days = 7): Promise<{ blob: Blob; filename: string }> {
    let res: Response;
    try {
      res = await fetch(buildPath('/reports/export', { lat, lon, panel_watts: panelWatts, days }), {
        credentials: 'same-origin',
        headers: { 'X-Requested-With': 'fetch', Accept: 'text/csv' },
      });
    } catch {
      throw new ApiError(0, 'Cannot reach the server. Check your connection.');
    }
    if (!res.ok) {
      const data = (await res.json().catch(() => ({}))) as Record<string, unknown>;
      const detail = typeof data.detail === 'string' ? data.detail : `Request failed (${res.status})`;
      throw new ApiError(res.status, detail, typeof data.code === 'string' ? data.code : undefined, data);
    }
    const filename = filenameFrom(res.headers.get('Content-Disposition')) ?? `weather-report-${days}d.csv`;
    return { blob: await res.blob(), filename };
  },
};

export function filenameFrom(disposition: string | null): string | null {
  if (!disposition) return null;
  const star = /filename\*\s*=\s*(?:UTF-8'')?([^;]+)/i.exec(disposition);
  if (star) {
    try { return decodeURIComponent(star[1].trim().replace(/^"|"$/g, '')); } catch { /* fall through */ }
  }
  const plain = /filename\s*=\s*"?([^";]+)"?/i.exec(disposition);
  const name = plain?.[1].trim();
  // Never let a header pick a path.
  return name ? name.replace(/[\\/]/g, '_') : null;
}

/** User-facing text for any error thrown by the calls above. */
export function friendlyError(error: unknown, fallback = 'Something went wrong. Please try again.'): string {
  if (error instanceof ApiError) {
    if (error.status === 429) return 'Too many requests right now. Please wait a moment and try again.';
    if (error.status === 503) return 'The weather service is busy. Please try again in a minute.';
    return error.message || fallback;
  }
  if (error instanceof Error && error.message) return error.message;
  return fallback;
}
