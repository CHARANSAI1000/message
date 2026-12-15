/** Pure helpers for the cyclone map: projection, view fitting and storm summaries (no React, unit-tested). */
import type { Geometry, Storm, StormLevel, StormPoint } from './types';

export const TILE = 256;
export const MIN_ZOOM = 2;
export const MAX_ZOOM = 9;
/** Zoom used when there is nothing to fit but the selected place (about a subcontinent-wide view). */
export const PLACE_ZOOM = 5;

export type LonLat = [number, number];
export type View = { center: { latitude: number; longitude: number }; zoom: number };

export function worldPixel(latitude: number, longitude: number, zoom: number) {
  const size = TILE * 2 ** zoom;
  const lat = (Math.max(-85.0511, Math.min(85.0511, latitude)) * Math.PI) / 180;
  return { x: ((longitude + 180) / 360) * size, y: ((1 - Math.asinh(Math.tan(lat)) / Math.PI) / 2) * size };
}

export function worldPosition(x: number, y: number, zoom: number) {
  const size = TILE * 2 ** zoom;
  const longitude = (x / size) * 360 - 180;
  const n = Math.PI - (2 * Math.PI * y) / size;
  return { latitude: (180 / Math.PI) * Math.atan(Math.sinh(n)), longitude };
}

export function coordinatesIn(geometry?: Geometry | null): LonLat[] {
  if (!geometry) return [];
  const result: LonLat[] = [];
  const visit = (value: unknown) => {
    if (!Array.isArray(value)) return;
    if (value.length >= 2 && typeof value[0] === 'number' && typeof value[1] === 'number') result.push([value[0], value[1]]);
    else value.forEach(visit);
  };
  visit(geometry.coordinates);
  return result;
}

/** Outer rings of a Polygon / MultiPolygon. */
export function outerRings(geometry?: Geometry | null): number[][][] {
  if (!geometry) return [];
  const polygons = geometry.type === 'Polygon' ? [geometry.coordinates] : geometry.type === 'MultiPolygon' ? geometry.coordinates : [];
  return polygons.flatMap((polygon) => (Array.isArray(polygon?.[0]) ? [polygon[0]] : [])).filter((ring) => ring.length >= 3);
}

/** Centre + zoom that fit every point in a width x height box; one (or no) point centres on `fallback`. */
export function fitView(points: LonLat[], width: number, height: number, fallback: { latitude: number; longitude: number }): View {
  const valid = points.filter(([lon, lat]) => Number.isFinite(lon) && Number.isFinite(lat));
  if (valid.length === 0) return { center: fallback, zoom: PLACE_ZOOM };
  const projected = valid.map(([lon, lat]) => worldPixel(lat, lon, 0));
  const xs = projected.map((p) => p.x), ys = projected.map((p) => p.y);
  const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
  const center = worldPosition((minX + maxX) / 2, (minY + maxY) / 2, 0);
  if (maxX - minX < 1e-9 && maxY - minY < 1e-9) return { center, zoom: PLACE_ZOOM };
  const padding = Math.min(112, width / 5);
  const scaleX = (width - padding * 2) / Math.max(1e-9, maxX - minX);
  const scaleY = (height - padding * 2) / Math.max(1e-9, maxY - minY);
  const zoom = Math.floor(Math.log2(Math.max(1e-9, Math.min(scaleX, scaleY))));
  return { center, zoom: Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, zoom)) };
}

const timeOf = (point: StormPoint) => {
  const value = Date.parse(point.time || '');
  return Number.isNaN(value) ? Number.POSITIVE_INFINITY : value;
};
const byTime = (a: StormPoint, b: StormPoint) => timeOf(a) - timeOf(b);

/** Observed and forecast points in time order, and the latest observed position. */
export function splitTrack(storm: Storm): { observed: StormPoint[]; forecast: StormPoint[]; latest: StormPoint | null } {
  const track = Array.isArray(storm.track) ? storm.track : [];
  const observed = track.filter((p) => !p.forecast).sort(byTime);
  const forecast = track.filter((p) => p.forecast).sort(byTime);
  const latest = storm.latest ?? observed[observed.length - 1] ?? forecast[0] ?? null;
  return { observed, forecast, latest };
}

/** Everything a storm draws, for fitting the map to it. */
export function stormCoordinates(storm: Storm): LonLat[] {
  return [
    ...(storm.track ?? []).map((p) => [p.lon, p.lat] as LonLat),
    ...(storm.wind_zones ?? []).flatMap((zone) => coordinatesIn(zone.geometry)),
    ...coordinatesIn(storm.cone),
  ];
}

/** Current storms; when none is current, the recent ended ones (drawn greyed) so the map is not empty. */
export function stormsToShow(storms: Storm[] | undefined): { storms: Storm[]; endedOnly: boolean } {
  const list = Array.isArray(storms) ? storms : [];
  const current = list.filter((s) => s.current);
  if (current.length) return { storms: current, endedOnly: false };
  return { storms: list, endedOnly: list.length > 0 };
}

export const ALERT_LABEL: Record<StormLevel, string> = { green: 'Green alert', orange: 'Orange alert', red: 'Red alert' };

export function formatLatLon(lat: number, lon: number, digits = 2): string {
  return `${Math.abs(lat).toFixed(digits)}° ${lat >= 0 ? 'N' : 'S'}, ${Math.abs(lon).toFixed(digits)}° ${lon >= 0 ? 'E' : 'W'}`;
}

export function formatDistance(km?: number | null): string {
  return km == null || !Number.isFinite(km) ? 'Distance not available' : `${Math.round(km).toLocaleString('en-IN')} km from you`;
}

export function formatTime(iso?: string | null): string {
  const value = Date.parse(iso || '');
  if (Number.isNaN(value)) return 'time not reported';
  return new Date(value).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
}
