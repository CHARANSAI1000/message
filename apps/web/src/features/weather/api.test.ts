import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../../shared/api/client';
import { buildPath, filenameFrom, friendlyError, weatherApi } from './api';

function mockFetch(body: unknown = {}, init: ResponseInit = { status: 200 }) {
  const fn = vi.fn(async (_url: string, _init?: RequestInit) =>
    new Response(typeof body === 'string' ? body : JSON.stringify(body), init));
  vi.stubGlobal('fetch', fn);
  return fn;
}

afterEach(() => { vi.unstubAllGlobals(); });

describe('weather api URL building', () => {
  it('prefixes the module base and drops empty params', () => {
    expect(buildPath('/current', { lat: 17.385, lon: 78.486 })).toBe('/api/v1/weather/current?lat=17.385&lon=78.486');
    expect(buildPath('/imd/feeds', { identifier: '', station_id: undefined, x: null })).toBe('/api/v1/weather/imd/feeds');
  });

  it('encodes search queries', async () => {
    const fetch = mockFetch({ results: [] });
    await weatherApi.searchLocations('São Paulo & co/1?');
    const url = fetch.mock.calls[0][0];
    expect(url.startsWith('/api/v1/weather/locations/search?q=')).toBe(true);
    expect(new URL(url, 'http://x').searchParams.get('q')).toBe('São Paulo & co/1?');
    expect(url).not.toContain('&co');
  });

  it('encodes path segments and trims optional IMD params', async () => {
    const fetch = mockFetch({ status: 'available' });
    await weatherApi.imdFeed('a/b c', { identifier: '  42 ', stationId: '   ', lat: 1, lon: 2 });
    expect(fetch.mock.calls[0][0]).toBe('/api/v1/weather/imd/feeds/a%2Fb%20c?identifier=42&lat=1&lon=2');
  });

  it('builds solar, report and IoT query strings', async () => {
    const fetch = mockFetch({});
    await weatherApi.solarForecast(10, 20, 250);
    await weatherApi.report('monthly', 10, 20, 250);
    await weatherApi.iot(100, 420);
    await weatherApi.forecast(1.5, -2.25);
    expect(fetch.mock.calls.map((c) => c[0])).toEqual([
      '/api/v1/weather/solar/forecast?lat=10&lon=20&panel_watts=250',
      '/api/v1/weather/reports/monthly?lat=10&lon=20&panel_watts=250',
      '/api/v1/weather/iot/simulated?panel_watts=100&battery_wh=420',
      '/api/v1/weather/forecast?lat=1.5&lon=-2.25&days=7',
    ]);
  });

  it('sends location writes with the CSRF header and JSON body', async () => {
    const fetch = mockFetch({ id: 7, name: 'Home', latitude: 1, longitude: 2, is_default: true });
    await weatherApi.updateLocation(7, { name: 'Home', latitude: 1, longitude: 2, is_default: true });
    const [url, init] = fetch.mock.calls[0];
    expect(url).toBe('/api/v1/weather/locations/7');
    expect(init?.method).toBe('PUT');
    expect(init?.credentials).toBe('same-origin');
    expect((init?.headers as Record<string, string>)['X-Requested-With']).toBe('fetch');
    expect(JSON.parse(String(init?.body))).toEqual({ name: 'Home', latitude: 1, longitude: 2, is_default: true });
  });

  it('downloads the CSV export same-origin and reads the filename', async () => {
    const fetch = mockFetch('date,rain\n', { status: 200, headers: { 'Content-Type': 'text/csv', 'Content-Disposition': 'attachment; filename="report.csv"' } });
    const { blob, filename } = await weatherApi.exportReport(1, 2, 100, 7);
    const [url, init] = fetch.mock.calls[0];
    expect(url).toBe('/api/v1/weather/reports/export?lat=1&lon=2&panel_watts=100&days=7');
    expect(init?.credentials).toBe('same-origin');
    expect(filename).toBe('report.csv');
    expect(await blob.text()).toBe('date,rain\n');
  });

  it('turns export failures into ApiError', async () => {
    mockFetch({ detail: 'Slow down' }, { status: 429 });
    await expect(weatherApi.exportReport(1, 2, 100)).rejects.toMatchObject({ status: 429 });
  });
});

describe('helpers', () => {
  it('parses Content-Disposition safely', () => {
    expect(filenameFrom(null)).toBeNull();
    expect(filenameFrom("attachment; filename*=UTF-8''r%C3%A9port.csv")).toBe('réport.csv');
    expect(filenameFrom('attachment; filename="../../etc/x.csv"')).toBe('.._.._etc_x.csv');
  });

  it('maps rate-limit and busy errors to friendly text', () => {
    expect(friendlyError(new ApiError(429, 'x'))).toMatch(/too many requests/i);
    expect(friendlyError(new ApiError(503, 'x'))).toMatch(/busy/i);
    expect(friendlyError(new ApiError(400, 'Bad latitude'))).toBe('Bad latitude');
    expect(friendlyError('nope', 'fallback')).toBe('fallback');
  });
});
