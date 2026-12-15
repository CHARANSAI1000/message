import { Minus, Plus, LocateFixed } from 'lucide-react';
import { useEffect, useMemo, useRef, useState, type PointerEvent } from 'react';
import type { DeviceLocation } from '../api/devices.api';

/**
 * Small dependency-free slippy map (OpenStreetMap tiles as plain <img>, everything else SVG),
 * so it works under the strict Content-Security-Policy. Shows the latest position, its accuracy
 * circle and the recent trail.
 */

const TILE = 256;
const MIN_ZOOM = 3;
const MAX_ZOOM = 19;

function project(lat: number, lon: number, zoom: number) {
  const size = TILE * 2 ** zoom;
  const r = (Math.max(-85.0511, Math.min(85.0511, lat)) * Math.PI) / 180;
  return { x: ((lon + 180) / 360) * size, y: ((1 - Math.asinh(Math.tan(r)) / Math.PI) / 2) * size };
}

function metersPerPixel(lat: number, zoom: number) {
  return (156543.03392 * Math.cos((lat * Math.PI) / 180)) / 2 ** zoom;
}

/** Zoom so the accuracy circle is comfortably visible. */
function zoomFor(accuracy: number, lat: number) {
  for (let z = 17; z > MIN_ZOOM; z--) if (accuracy / metersPerPixel(lat, z) < 60) return z;
  return MIN_ZOOM;
}

type Props = { location: DeviceLocation; trail: DeviceLocation[]; label: string };

export function DeviceMap({ location, trail, label }: Props) {
  const wrap = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 600, h: 380 });
  const [zoom, setZoom] = useState(() => zoomFor(location.accuracy_m, location.latitude));
  const [center, setCenter] = useState(() => project(location.latitude, location.longitude, zoom));
  const drag = useRef<{ x: number; y: number; cx: number; cy: number } | null>(null);

  // Re-centre when a new position arrives.
  const key = `${location.latitude},${location.longitude},${location.recorded_at}`;
  useEffect(() => {
    const z = zoomFor(location.accuracy_m, location.latitude);
    setZoom(z);
    setCenter(project(location.latitude, location.longitude, z));
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const node = wrap.current;
    if (!node) return;
    const ro = new ResizeObserver(([entry]) => {
      setSize({ w: Math.max(240, Math.round(entry.contentRect.width)), h: Math.max(220, Math.round(entry.contentRect.height)) });
    });
    ro.observe(node);
    return () => ro.disconnect();
  }, []);

  const changeZoom = (next: number) => {
    const z = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, next));
    const factor = 2 ** (z - zoom);
    setCenter({ x: center.x * factor, y: center.y * factor });
    setZoom(z);
  };

  const left = center.x - size.w / 2;
  const top = center.y - size.h / 2;
  const tiles = useMemo(() => {
    const out: { key: string; src: string; x: number; y: number }[] = [];
    const n = 2 ** zoom;
    for (let tx = Math.floor(left / TILE); tx <= Math.floor((left + size.w) / TILE); tx++) {
      for (let ty = Math.floor(top / TILE); ty <= Math.floor((top + size.h) / TILE); ty++) {
        if (ty < 0 || ty >= n) continue;
        const wx = ((tx % n) + n) % n;
        out.push({ key: `${zoom}/${tx}/${ty}`, src: `https://tile.openstreetmap.org/${zoom}/${wx}/${ty}.png`, x: tx * TILE - left, y: ty * TILE - top });
      }
    }
    return out;
  }, [zoom, left, top, size.w, size.h]);

  const at = (p: { latitude: number; longitude: number }) => {
    const q = project(p.latitude, p.longitude, zoom);
    return { x: q.x - left, y: q.y - top };
  };
  const here = at(location);
  const radius = location.accuracy_m / metersPerPixel(location.latitude, zoom);
  const path = trail.slice().reverse().map((p) => { const q = at(p); return `${q.x.toFixed(1)},${q.y.toFixed(1)}`; }).join(' ');

  const onDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0 || (e.target as HTMLElement).closest('button')) return;
    drag.current = { x: e.clientX, y: e.clientY, cx: center.x, cy: center.y };
    e.currentTarget.setPointerCapture(e.pointerId);
  };
  const onMove = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (d) setCenter({ x: d.cx - (e.clientX - d.x), y: d.cy - (e.clientY - d.y) });
  };
  const onUp = () => { drag.current = null; };

  return (
    <div className="device-map" ref={wrap} onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={onUp}
      role="img" aria-label={`Map showing ${label}`}>
      {tiles.map((t) => (
        <img key={t.key} src={t.src} alt="" draggable={false} referrerPolicy="no-referrer"
          className="device-map-tile" style={{ left: t.x, top: t.y }} />
      ))}
      <svg className="device-map-overlay" width={size.w} height={size.h} aria-hidden="true">
        {trail.length > 1 && <polyline points={path} className="device-map-trail" />}
        {trail.slice(1).map((p) => { const q = at(p); return <circle key={p.recorded_at} cx={q.x} cy={q.y} r={3} className="device-map-past" />; })}
        <circle cx={here.x} cy={here.y} r={Math.max(radius, 8)} className="device-map-accuracy" />
        <circle cx={here.x} cy={here.y} r={9} className="device-map-dot" />
      </svg>
      <div className="device-map-controls">
        <button className="icon-btn" onClick={() => changeZoom(zoom + 1)} aria-label="Zoom in"><Plus size={18} /></button>
        <button className="icon-btn" onClick={() => changeZoom(zoom - 1)} aria-label="Zoom out"><Minus size={18} /></button>
        <button className="icon-btn" aria-label="Centre on device"
          onClick={() => setCenter(project(location.latitude, location.longitude, zoom))}><LocateFixed size={18} /></button>
      </div>
      <span className="device-map-credit">© OpenStreetMap contributors</span>
    </div>
  );
}
