/** Response shapes of the /api/v1/weather endpoints (same as the original stand-alone backend). */

export type Num = number | null;

export type Location = { id: number; name: string; latitude: number; longitude: number; is_default: boolean };
export type LocationInput = Omit<Location, 'id'>;

export type GeocodingResult = {
  name: string; latitude: number; longitude: number;
  country?: string; country_code?: string; admin1?: string; admin2?: string; timezone?: string; feature_code?: string;
};
export type ReverseResult = { name: string; latitude: number; longitude: number; source?: string };

export type SimulationConfig = {
  panel_watts: number; battery_capacity_wh: number; system_efficiency: number; daily_consumption_wh: number;
};

export type WeatherResponse = {
  source: string; latitude: number; longitude: number; timezone?: string;
  current: Record<string, number | string | null>;
};

export type ForecastDaily = {
  time?: string[];
  temperature_2m_max?: Num[]; temperature_2m_min?: Num[];
  precipitation_sum?: Num[]; precipitation_probability_max?: Num[]; snowfall_sum?: Num[];
  wind_speed_10m_max?: Num[]; wind_gusts_10m_max?: Num[];
  sunrise?: (string | null)[]; sunset?: (string | null)[];
};
export type ForecastResponse = { source: string; latitude: number; longitude: number; data?: { daily?: ForecastDaily } };

export type SolarDay = { date: string; peak_sun_hours: number; estimated_energy_wh: number; estimated_energy_kwh: number };
export type SolarHour = { time: string; irradiance_w_m2: number; estimated_power_w: number; estimated_energy_wh: number };
export type SolarResponse = { panel_watts: number; system_efficiency: number; daily: SolarDay[]; hourly: SolarHour[]; method: string };
export type SolarSummary = Record<string, unknown>;

export type CyclonePoint = {
  latitude: number; longitude: number;
  cyclone_name?: string | null; time?: string | null;
  wind_kmph?: number | string | null; category?: string | null; distance_km?: number;
};
export type Position = number[];
export type Geometry =
  | { type: 'Polygon'; coordinates: Position[][] }
  | { type: 'MultiPolygon'; coordinates: Position[][][] };
export type WindZone = { band: string; geometry: Geometry };

/** One storm from GDACS, already normalised and size-capped by the backend (coordinates: 4 decimals). */
export type StormLevel = 'green' | 'orange' | 'red';
export type StormPoint = {
  lat: number; lon: number; time?: string | null; wind_kmph?: number | null; category?: string | null; forecast: boolean;
};
export type StormZone = { level: StormLevel; label?: string | null; geometry: Geometry };
export type Storm = {
  id: string; event_id?: number; episode_id?: number;
  name: string; gdacs_name?: string | null; alert_level: StormLevel; current: boolean;
  from?: string | null; to?: string | null; updated?: string | null;
  countries?: string[]; max_wind_kmph?: number | null; severity_text?: string | null;
  track: StormPoint[]; wind_zones: StormZone[]; cone?: Geometry | null; geometry_status?: string;
  /** Per-request values for the selected location. */
  latest?: StormPoint | null; distance_km?: number | null;
  inside_zones?: StormLevel[]; inside_cone?: boolean; affected_location?: boolean;
};

export type CycloneResponse = {
  source?: string;
  /** Which provider produced the top-level fields: IMD (credential configured and answering) or GDACS. */
  primary?: 'imd' | 'gdacs';
  storms?: Storm[];
  gdacs?: FeedStatus;
  imd?: { status?: string; message?: string };
  status: string;
  message?: string;
  last_checked_at?: string;
  latitude?: number; longitude?: number;
  track?: { observed?: CyclonePoint[]; forecast?: CyclonePoint[] };
  nearest_track_point?: CyclonePoint | null;
  location_inside_wind_area?: string[];
  location_inside_forecast_cone?: boolean;
  wind_zones?: WindZone[];
  forecast_cone_geometry?: Geometry | null;
};

export type IotResponse = {
  recorded_at: string; is_simulated: boolean; state?: string;
  panel: { rated_watts: number; estimated_power_w: number };
  battery: { capacity_wh: number; state_of_charge_pct: number; estimated_energy_wh: number; voltage_v: number };
  note: string;
};

export type FeedStatus = { status?: string; message?: string; source?: string };
export type Earthquake = { id: string; time?: string | number | null; magnitude?: Num; place?: string | null; depth_km?: Num; url?: string | null };
export type HazardsResponse = {
  latitude?: number; longitude?: number; radius_km?: number;
  earthquakes?: FeedStatus & { events?: Earthquake[] };
  weather_forecast?: FeedStatus & { daily?: ForecastDaily };
  flood?: FeedStatus & { daily?: { time?: string[]; river_discharge?: Num[]; river_discharge_mean?: Num[]; river_discharge_max?: Num[] } };
  landslides?: FeedStatus;
  official_weather_warnings?: FeedStatus;
};

export type ImdFeed = { id: string; name: string; category: string; path?: string; supported: boolean; message?: string };
export type ImdFeedResult = { status: string; message?: string; source?: string; data?: unknown; requested_at?: string };

export type ReportPeriod = 'daily' | 'weekly' | 'monthly';
export type ReportDay = {
  date: string; temperature_max_c?: Num; temperature_min_c?: Num; rainfall_mm?: Num; wind_max_kmh?: Num; solar_estimate_kwh?: Num;
};
export type ReportResponse = { days?: ReportDay[]; monthly_estimate_kwh?: number; method?: string };

export type CycloneNotification = { id: string; title: string; message: string; time: string; read: boolean };
