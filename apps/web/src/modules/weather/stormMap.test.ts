import { describe, expect, it } from 'vitest';
import {
  fitView, formatDistance, formatLatLon, MAX_ZOOM, MIN_ZOOM, outerRings, PLACE_ZOOM, splitTrack, stormCoordinates, stormsToShow,
  worldPixel, worldPosition,
} from './stormMap';
import type { Storm } from './types';

const square = { type: 'Polygon' as const, coordinates: [[[80, 15], [81, 15], [81, 16], [80, 16], [80, 15]]] };

function storm(overrides: Partial<Storm> = {}): Storm {
  return {
    id: 'gdacs-1', name: 'Murasu', alert_level: 'red', current: true,
    track: [
      { lat: 15.8, lon: 80.2, time: '2026-11-03T06:00:00+00:00', forecast: false },
      { lat: 16.8, lon: 79.7, time: '2026-11-04T06:00:00+00:00', forecast: true },
      { lat: 11.6, lon: 86.6, time: '2026-11-01T00:00:00+00:00', forecast: false },
      { lat: 16.3, lon: 80.0, time: '2026-11-03T18:00:00+00:00', forecast: true },
    ],
    wind_zones: [{ level: 'red', geometry: square }],
    cone: null,
    ...overrides,
  };
}

describe('projection', () => {
  it('round-trips world pixels', () => {
    const p = worldPixel(17.385, 78.486, 5);
    const back = worldPosition(p.x, p.y, 5);
    expect(back.latitude).toBeCloseTo(17.385, 6);
    expect(back.longitude).toBeCloseTo(78.486, 6);
  });
});

describe('fitView', () => {
  it('centres on the place with a regional zoom when there is nothing else', () => {
    const view = fitView([[78.486, 17.385]], 360, 360, { latitude: 0, longitude: 0 });
    expect(view.zoom).toBe(PLACE_ZOOM);
    expect(view.center.latitude).toBeCloseTo(17.385, 6);
    expect(fitView([], 360, 360, { latitude: 17, longitude: 78 })).toEqual({ center: { latitude: 17, longitude: 78 }, zoom: PLACE_ZOOM });
  });

  it('fits a storm and the place inside the bounds', () => {
    const view = fitView([[86.6, 11.6], [79.7, 16.8], [78.486, 17.385]], 360, 420, { latitude: 0, longitude: 0 });
    expect(view.zoom).toBeGreaterThanOrEqual(MIN_ZOOM);
    expect(view.zoom).toBeLessThanOrEqual(MAX_ZOOM);
    expect(view.center.longitude).toBeGreaterThan(78);
    expect(view.center.longitude).toBeLessThan(87);
    expect(fitView([[0, -80], [179, 80]], 900, 520, { latitude: 0, longitude: 0 }).zoom).toBe(MIN_ZOOM);
  });
});

describe('storms', () => {
  it('splits and orders the track; latest is the newest observed point', () => {
    const { observed, forecast, latest } = splitTrack(storm());
    expect(observed.map((p) => p.lat)).toEqual([11.6, 15.8]);
    expect(forecast.map((p) => p.lat)).toEqual([16.3, 16.8]);
    expect(latest?.lat).toBe(15.8);
    expect(splitTrack(storm({ latest: { lat: 1, lon: 2, forecast: false } })).latest?.lat).toBe(1);
    expect(splitTrack(storm({ track: [] })).latest).toBeNull();
  });

  it('shows current storms, or ended ones when nothing is current', () => {
    const ended = storm({ id: 'old', current: false });
    expect(stormsToShow([ended, storm()])).toEqual({ storms: [storm()], endedOnly: false });
    expect(stormsToShow([ended])).toEqual({ storms: [ended], endedOnly: true });
    expect(stormsToShow(undefined)).toEqual({ storms: [], endedOnly: false });
  });

  it('collects every drawn coordinate', () => {
    const coords = stormCoordinates(storm({ cone: square }));
    expect(coords).toHaveLength(4 + 5 + 5);
    expect(coords[0]).toEqual([80.2, 15.8]);
    expect(outerRings(square)).toHaveLength(1);
    expect(outerRings({ type: 'MultiPolygon', coordinates: [square.coordinates, [[[1, 1]]]] })).toHaveLength(1);
  });
});

describe('formatting', () => {
  it('formats positions and distances', () => {
    expect(formatLatLon(15.8, 80.2)).toBe('15.80° N, 80.20° E');
    expect(formatLatLon(-4.5, 55.25, 1)).toBe('4.5° S, 55.3° E');
    expect(formatDistance(253.8)).toBe('254 km from you');
    expect(formatDistance(null)).toBe('Distance not available');
  });
});
