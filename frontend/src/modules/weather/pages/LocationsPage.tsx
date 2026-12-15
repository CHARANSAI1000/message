import { MapPin } from 'lucide-react';
import { useEffect, useState, type FormEvent } from 'react';
import { friendlyError, weatherApi } from '../api';
import { ErrorBox, Page, Panel } from '../components/ui';
import { DEFAULT_COORDS, useWx } from '../context';
import type { GeocodingResult, Location, LocationInput } from '../types';

type Source = 'geocoded' | 'manual' | 'existing' | null;
const EMPTY_FORM: LocationInput = { name: '', latitude: DEFAULT_COORDS.lat, longitude: DEFAULT_COORDS.lon, is_default: false };

export default function LocationsPage() {
  const { locations, location: selected, selectLocation, reloadLocations } = useWx();
  const [form, setForm] = useState<LocationInput>(EMPTY_FORM);
  const [matches, setMatches] = useState<GeocodingResult[]>([]);
  const [source, setSource] = useState<Source>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [searching, setSearching] = useState(false);
  const [locating, setLocating] = useState(false);
  const [busy, setBusy] = useState(false);
  const [locationStatus, setLocationStatus] = useState('');
  const [error, setError] = useState('');

  // Debounced place search while the user types a name (not after picking a match or editing coordinates).
  useEffect(() => {
    const query = form.name.trim();
    if (query.length < 2 || source !== null) { setMatches([]); return; }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      setSearching(true);
      weatherApi.searchLocations(query)
        .then((result) => { if (!cancelled) setMatches(result.results ?? []); })
        .catch((e: unknown) => { if (!cancelled) setError(friendlyError(e)); })
        .finally(() => { if (!cancelled) setSearching(false); });
    }, 350);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [form.name, source]);

  const resetForm = () => { setEditingId(null); setForm(EMPTY_FORM); setSource(null); setMatches([]); };

  function chooseSuggestion(result: GeocodingResult) {
    const name = [result.name, result.admin1, result.country].filter((v, i, all) => v && all.indexOf(v) === i).join(', ');
    setForm((current) => ({ ...current, name, latitude: result.latitude, longitude: result.longitude }));
    setSource('geocoded'); setMatches([]);
  }

  /** Saves, selects, and refreshes the shared list; returns false on failure. */
  async function persist(run: () => Promise<Location>, fallback: string): Promise<boolean> {
    setBusy(true);
    try {
      const saved = await run();
      selectLocation(saved);
      await reloadLocations();
      return true;
    } catch (e) {
      setError(friendlyError(e, fallback));
      return false;
    } finally {
      setBusy(false);
    }
  }

  function useCurrentLocation() {
    setError(''); setLocationStatus('');
    if (!navigator.geolocation) { setError('This browser does not support location access. Enter latitude and longitude manually.'); return; }
    if (!window.isSecureContext) { setError('Browser location permission requires HTTPS (or localhost). Open this app using its HTTPS address.'); return; }
    setLocating(true); setLocationStatus('Checking for a quick nearby location…');
    const requestPosition = (options: PositionOptions) =>
      new Promise<GeolocationPosition>((resolve, reject) => navigator.geolocation.getCurrentPosition(resolve, reject, options));
    requestPosition({ enableHighAccuracy: false, timeout: 8000, maximumAge: 60000 })
      .catch((err: GeolocationPositionError) => {
        if (err.code === 1) throw err;
        setLocationStatus('Quick fix unavailable. Trying device GPS…');
        return requestPosition({ enableHighAccuracy: true, timeout: 15000, maximumAge: 0 });
      })
      .then(async (position) => {
        const { latitude, longitude } = position.coords;
        setLocationStatus('Position found. Looking up place name…');
        let placeName = 'Current location';
        try {
          const result = await weatherApi.reverseLocation(latitude, longitude);
          if (result.name) placeName = `Current location — ${result.name}`;
        } catch {
          placeName = `Current location (${latitude.toFixed(5)}, ${longitude.toFixed(5)})`;
        }
        const previous = locations.find((row) => row.name.startsWith('Current location'));
        const payload: LocationInput = { name: placeName, latitude, longitude, is_default: true };
        const ok = await persist(() => (previous ? weatherApi.updateLocation(previous.id, payload) : weatherApi.createLocation(payload)), 'Could not save your current location');
        setLocationStatus(ok ? `Location selected · accuracy about ${Math.round(position.coords.accuracy)} m` : '');
      })
      .catch((err: GeolocationPositionError) => {
        setLocationStatus('');
        setError(err.code === 1 ? 'Location access is blocked. Allow it for this site in browser settings and retry.'
          : err.code === 2 ? 'Location is unavailable. Turn on device Location Services and retry, or enter coordinates below.'
            : 'Could not get a location quickly. Check site permission and device Location Services, or enter coordinates below.');
      })
      .finally(() => setLocating(false));
  }

  async function submit(e: FormEvent) {
    e.preventDefault(); setError('');
    if (!source) { setError('Choose a geocoded match or edit the coordinates manually before saving.'); return; }
    const payload = { ...form, name: form.name.trim() };
    const ok = await persist(() => (editingId ? weatherApi.updateLocation(editingId, payload) : weatherApi.createLocation(payload)), 'Unable to save location');
    if (ok) resetForm();
  }

  function edit(row: Location) {
    setEditingId(row.id);
    setForm({ name: row.name, latitude: row.latitude, longitude: row.longitude, is_default: row.is_default });
    setSource('existing'); setMatches([]);
  }

  async function remove(row: Location) {
    if (!window.confirm(`Delete “${row.name}”?`)) return;
    setError(''); setBusy(true);
    try { await weatherApi.deleteLocation(row.id); await reloadLocations(); if (editingId === row.id) resetForm(); }
    catch (e) { setError(friendlyError(e, 'Unable to delete location')); }
    finally { setBusy(false); }
  }

  const makeDefault = (id: number) => { setError(''); void persist(() => weatherApi.setDefaultLocation(id), 'Unable to set default'); };
  const coordChange = (field: 'latitude' | 'longitude', value: number) => {
    setForm((current) => ({ ...current, [field]: value })); setSource('manual'); setMatches([]);
  };

  return (
    <Page title="Locations" subtitle="Search for a place or use this device's permission-based current location">
      <ErrorBox error={error} />
      <Panel title="Use this device's current location" subtitle="Request a one-time GPS fix, look up its place name, and select it as the active location">
        <button className="primary current-location-button" type="button" onClick={useCurrentLocation} disabled={locating || busy}>{locating ? 'Finding location…' : 'Use my current location'}</button>
        {locationStatus && <p className="location-success" role="status">{locationStatus}</p>}
        <p className="notice">Your browser asks permission when you click. If allowed, this one-time position and its nearby place name are saved to your account as the selected location; the app does not track you in the background. Place-name lookup uses OpenStreetMap Nominatim · © OpenStreetMap contributors.</p>
      </Panel>
      <Panel title={editingId ? 'Edit location' : 'Add a location'} subtitle="Coordinates come from the selected geocoding result or values you enter manually">
        <form className="config-form location-form" onSubmit={submit}>
          <label className="location-search-field">Location name
            <input required maxLength={200} autoComplete="off" value={form.name} onChange={(e) => { setForm((c) => ({ ...c, name: e.target.value })); setSource(null); }} placeholder="Search a village, town or address" />
            {searching && <small>Searching place names…</small>}
            {matches.length > 0 && (
              <div className="geocode-results">
                {matches.map((result, index) => (
                  <button type="button" key={`${result.name}-${result.latitude}-${index}`} onClick={() => chooseSuggestion(result)}>
                    <strong>{result.name}</strong>
                    <span>{[result.admin2, result.admin1, result.country].filter(Boolean).join(', ')}</span>
                    <small>{result.latitude.toFixed(5)}, {result.longitude.toFixed(5)}</small>
                  </button>
                ))}
              </div>
            )}
          </label>
          <label>Latitude<input type="number" step="any" min="-90" max="90" required value={form.latitude} onChange={(e) => coordChange('latitude', Number(e.target.value))} /></label>
          <label>Longitude<input type="number" step="any" min="-180" max="180" required value={form.longitude} onChange={(e) => coordChange('longitude', Number(e.target.value))} /></label>
          <label className="check-label"><input type="checkbox" checked={form.is_default} onChange={(e) => setForm((c) => ({ ...c, is_default: e.target.checked }))} />Set as default</label>
          <button className="primary" type="submit" disabled={!source || busy}><MapPin size={16} />{editingId ? 'Save changes' : 'Add and select location'}</button>
          {editingId && <button className="refresh" type="button" onClick={resetForm}>Cancel</button>}
        </form>
        <p className="notice">If a village is missing from search, enter its name and latitude/longitude manually above. The browser location button can capture your current coordinates. Geocoded points and GPS readings have different accuracy; review the displayed coordinates before use.</p>
      </Panel>
      <Panel title="Saved locations" subtitle="Your locations are saved to your account. “Use” switches every section to that place.">
        <div className="table-wrap">
          <table>
            <thead><tr><th>Name</th><th>Latitude</th><th>Longitude</th><th>Default</th><th>Actions</th></tr></thead>
            <tbody>
              {locations.map((row) => (
                <tr key={row.id} className={selected?.id === row.id ? 'selected-row' : ''}>
                  <td>{row.name}{selected?.id === row.id && <span className="muted"> · in use</span>}</td>
                  <td>{row.latitude.toFixed(5)}</td><td>{row.longitude.toFixed(5)}</td><td>{row.is_default ? 'Yes' : '—'}</td>
                  <td>
                    <div className="row-actions">
                      <button type="button" onClick={() => selectLocation(row)} disabled={selected?.id === row.id}>Use</button>
                      {!row.is_default && <button type="button" onClick={() => makeDefault(row.id)} disabled={busy}>Set default</button>}
                      <button type="button" onClick={() => edit(row)}>Edit</button>
                      <button type="button" className="danger-button" onClick={() => void remove(row)} disabled={busy}>Delete</button>
                    </div>
                  </td>
                </tr>
              ))}
              {!locations.length && <tr><td colSpan={5}>No saved locations yet.</td></tr>}
            </tbody>
          </table>
        </div>
      </Panel>
    </Page>
  );
}
