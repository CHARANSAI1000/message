import { createContext, useContext, useEffect, useState, type DependencyList } from 'react';
import { friendlyError } from './api';
import type { NextCycloneName } from './cycloneNames';
import type { CycloneNotification, CycloneResponse, Location, SimulationConfig } from './types';

export type SectionId =
  | 'overview' | 'weather' | 'solar' | 'alerts' | 'hazards' | 'imd' | 'iot' | 'locations' | 'reports' | 'settings';

export const DEFAULT_COORDS = { lat: 17.385, lon: 78.486 };
export const DEFAULT_PLACE = 'Hyderabad, India';
export const DEFAULT_CONFIG: SimulationConfig = { panel_watts: 100, battery_capacity_wh: 420, system_efficiency: 0.75, daily_consumption_wh: 500 };

export type CycloneState = { result: CycloneResponse | null; error: string; checkedAt: number | null };

export type WxContextValue = {
  locations: Location[];
  location: Location | null;
  coords: { lat: number; lon: number };
  placeName: string;
  selectLocation: (row: Location) => void;
  reloadLocations: () => Promise<void>;
  config: SimulationConfig;
  setConfig: (config: SimulationConfig) => void;
  cyclone: CycloneState;
  refreshCyclone: () => void;
  nextName: NextCycloneName;
  notifications: CycloneNotification[];
  goTo: (section: SectionId) => void;
};

export const WxContext = createContext<WxContextValue | null>(null);

export function useWx(): WxContextValue {
  const value = useContext(WxContext);
  if (!value) throw new Error('useWx must be used inside <WeatherApp>');
  return value;
}

/** Runs `load` once per change of `deps`; ignores results that arrive after unmount or a newer run. */
export function useLoad<T>(load: () => Promise<T>, deps: DependencyList) {
  const [state, setState] = useState<{ data: T | null; error: string; loading: boolean }>({ data: null, error: '', loading: true });
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let live = true;
    setState((s) => ({ ...s, error: '', loading: true }));
    load().then(
      (data) => { if (live) setState({ data, error: '', loading: false }); },
      (e: unknown) => { if (live) setState((s) => ({ ...s, error: friendlyError(e), loading: false })); },
    );
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  return { ...state, reload: () => setTick((t) => t + 1) };
}
