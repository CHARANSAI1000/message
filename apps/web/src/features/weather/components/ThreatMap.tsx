import { Maximize2, Minimize2 } from 'lucide-react';
import { useEffect, useMemo, useRef, useState, type PointerEvent, type ReactNode } from 'react';
import {
  coordinatesIn, fitView, MAX_ZOOM, MIN_ZOOM, outerRings, PLACE_ZOOM, splitTrack, stormCoordinates, TILE, worldPixel, worldPosition,
  type LonLat,
} from '../stormMap';
import type { CyclonePoint, Geometry, Storm, WindZone } from '../types';

type Props = {
  latitude: number;
  longitude: number;
  locationName: string;
  /** IMD-shaped layers (drawn when IMD is the primary source). */
  observed?: CyclonePoint[];
  forecast?: CyclonePoint[];
  windZones?: WindZone[];
  cone?: Geometry | null;
  /** Normalised GDACS storms (already filtered to what should be shown). */
  storms?: Storm[];
  /** Storm to zoom to; null fits everything. */
  focusId?: string | null;
  title?: string;
  subtitle?: string;
  note?: ReactNode;
};

const EMPTY_POINTS: CyclonePoint[] = [];
const EMPTY_ZONES: WindZone[] = [];
const EMPTY_STORMS: Storm[] = [];

const byTime = (a: CyclonePoint, b: CyclonePoint) => Date.parse(a.time || '') - Date.parse(b.time || '');

function Swirl({ x, y, label, title }: { x: number; y: number; label: string; title: string }) {
  return (
    <g className="cyclone-current-marker">
      <circle cx={x} cy={y} r="29" className="cyclone-pulse" />
      <circle cx={x} cy={y} r="18" className="cyclone-current-halo" />
      <circle cx={x} cy={y} r="15" className="cyclone-logo-bg" />
      <path d={`M ${x - 9} ${y - 5} C ${x - 5} ${y - 13}, ${x + 7} ${y - 13}, ${x + 10} ${y - 5} C ${x + 14} ${y + 3}, ${x + 4} ${y + 9}, ${x - 3} ${y + 6} C ${x - 9} ${y + 4}, ${x - 7} ${y - 4}, ${x - 1} ${y - 5} C ${x + 5} ${y - 6}, ${x + 7} ${y}, ${x + 3} ${y + 3} C ${x} ${y + 5}, ${x - 3} ${y + 2}, ${x - 1} ${y} M ${x - 5} ${y + 5} C ${x - 3} ${y + 10}, ${x + 1} ${y + 12}, ${x + 6} ${y + 11}`} className="cyclone-logo-swirl" />
      <text x={x + 23} y={y - 17} className="cyclone-current-label">{label}</text>
      <title>{title}</title>
    </g>
  );
}

/** Hand-made slippy map: OSM tiles + an SVG overlay for storm tracks, wind-impact areas and the selected place. */
export default function ThreatMap({
  latitude, longitude, locationName, observed = EMPTY_POINTS, forecast = EMPTY_POINTS, windZones = EMPTY_ZONES, cone = null,
  storms = EMPTY_STORMS, focusId = null, title, subtitle, note,
}: Props) {
  const [zoom, setZoom] = useState(PLACE_ZOOM);
  const [center, setCenter] = useState({ latitude, longitude });
  const [mapSize, setMapSize] = useState({ width: 900, height: 520 });
  const [fullscreen, setFullscreen] = useState(false);
  const drag = useRef<{ x: number; y: number; worldX: number; worldY: number; pointerId: number } | null>(null);
  const mapRef = useRef<HTMLDivElement>(null);

  const sortedObserved = useMemo(() => [...observed].sort(byTime), [observed]);
  const sortedForecast = useMemo(() => [...forecast].sort(byTime), [forecast]);
  const latestObserved = sortedObserved[sortedObserved.length - 1];
  const path = useMemo(() => [...sortedObserved, ...sortedForecast], [sortedObserved, sortedForecast]);
  const stormLayers = useMemo(() => storms.map((storm) => ({ storm, ...splitTrack(storm) })), [storms]);

  // Signatures stand in for array identities: the minute-by-minute poll must not reset the user's pan/zoom.
  const fitSignature = [
    focusId ?? '',
    path.map((p) => `${p.latitude},${p.longitude},${p.time || ''}`).join('|'),
    windZones.map((z) => `${z.band}:${coordinatesIn(z.geometry).length}`).join('|'),
    coordinatesIn(cone).length,
    storms.map((s) => `${s.id}:${s.track.length}:${s.latest?.time || ''}:${s.wind_zones.length}`).join('|'),
  ].join('#');

  useEffect(() => {
    const node = mapRef.current;
    if (!node) return;
    const measure = (width: number, height: number) =>
      setMapSize({ width: Math.max(240, Math.round(width)), height: Math.max(300, Math.round(height)) });
    const observer = new ResizeObserver((entries) => {
      const rect = entries[0]?.contentRect;
      if (rect) measure(rect.width, rect.height);
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, [fullscreen]);

  // React registers wheel listeners as passive, so preventDefault needs a native listener.
  useEffect(() => {
    const node = mapRef.current;
    if (!node) return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      setZoom((value) => Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, value + (event.deltaY < 0 ? 1 : -1))));
    };
    node.addEventListener('wheel', onWheel, { passive: false });
    return () => node.removeEventListener('wheel', onWheel);
  }, []);

  // Fit the focused storm, or every storm + official layers + the selected place; with nothing to show,
  // centre on the selected place.
  useEffect(() => {
    const focused = focusId ? storms.find((s) => s.id === focusId) : undefined;
    const fit: LonLat[] = focused ? stormCoordinates(focused) : [
      ...path.map((p) => [p.longitude, p.latitude] as LonLat),
      ...windZones.flatMap((zone) => coordinatesIn(zone.geometry)),
      ...coordinatesIn(cone),
      ...storms.flatMap(stormCoordinates),
      [longitude, latitude],
    ];
    const view = fitView(fit, mapSize.width, mapSize.height, { latitude, longitude });
    setCenter(view.center);
    setZoom(view.zoom);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [latitude, longitude, fitSignature, mapSize, fullscreen]);

  useEffect(() => {
    if (!fullscreen) return;
    const key = (event: KeyboardEvent) => { if (event.key === 'Escape') setFullscreen(false); };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [fullscreen]);

  const centerWorld = worldPixel(center.latitude, center.longitude, zoom);
  const left = centerWorld.x - mapSize.width / 2;
  const top = centerWorld.y - mapSize.height / 2;
  const firstX = Math.floor(left / TILE), lastX = Math.floor((left + mapSize.width) / TILE);
  const firstY = Math.floor(top / TILE), lastY = Math.floor((top + mapSize.height) / TILE);
  const tiles = [];
  const worldTiles = 2 ** zoom;
  for (let x = firstX; x <= lastX; x++) {
    for (let y = firstY; y <= lastY; y++) {
      if (y < 0 || y >= worldTiles) continue;
      const wrappedX = ((x % worldTiles) + worldTiles) % worldTiles;
      tiles.push(
        <img
          key={`${zoom}-${x}-${y}`}
          src={`https://tile.openstreetmap.org/${zoom}/${wrappedX}/${y}.png`}
          alt=""
          draggable={false}
          style={{ position: 'absolute', width: TILE, height: TILE, left: x * TILE - left, top: y * TILE - top }}
        />,
      );
    }
  }
  const project = (point: { latitude: number; longitude: number }) => {
    const pos = worldPixel(point.latitude, point.longitude, zoom);
    return { x: pos.x - left, y: pos.y - top };
  };
  const at = (lat: number, lon: number) => project({ latitude: lat, longitude: lon });
  const ringPoints = (ring: number[][]) => ring.map(([lon, lat]) => { const p = at(lat, lon); return `${p.x},${p.y}`; }).join(' ');
  const linePoints = (points: { lat: number; lon: number }[]) => points.map((p) => { const q = at(p.lat, p.lon); return `${q.x},${q.y}`; }).join(' ');

  const onPointerDown = (event: PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    drag.current = { x: event.clientX, y: event.clientY, worldX: centerWorld.x, worldY: centerWorld.y, pointerId: event.pointerId };
    event.currentTarget.setPointerCapture(event.pointerId);
  };
  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    const start = drag.current;
    if (start && start.pointerId === event.pointerId) {
      setCenter(worldPosition(start.worldX - (event.clientX - start.x), start.worldY - (event.clientY - start.y), zoom));
    }
  };
  const onPointerUp = (event: PointerEvent<HTMLDivElement>) => { if (drag.current?.pointerId === event.pointerId) drag.current = null; };
  const currentPosition = latestObserved ? `${latestObserved.latitude.toFixed(4)}° N, ${latestObserved.longitude.toFixed(4)}° E` : '';
  const here = project({ latitude, longitude });
  const anyCurrent = !!latestObserved || storms.some((s) => s.current);
  const anyEnded = storms.some((s) => !s.current);
  const zoneLevels = new Set(storms.flatMap((s) => s.wind_zones.map((z) => z.level)));

  const heading = title ?? (latestObserved ? 'Cyclone position and forecast path' : 'Cyclone map');
  const subheading = subtitle ?? (latestObserved
    ? `${latestObserved.cyclone_name || 'Cyclone'} · Reported ${latestObserved.time || 'time not provided'} · ${currentPosition}`
    : 'No cyclone position to show');

  return (
    <div className={`threat-map-wrap cyclone-map-wrap ${fullscreen ? 'map-fullscreen' : ''}`}>
      <div className="map-toolbar cyclone-map-toolbar">
        <div>
          <strong>{heading}</strong>
          <small>{subheading}</small>
        </div>
        <div className="map-actions">
          <button type="button" aria-label="Zoom out" onClick={() => setZoom((v) => Math.max(MIN_ZOOM, v - 1))}>−</button>
          <button type="button" aria-label="Zoom in" onClick={() => setZoom((v) => Math.min(MAX_ZOOM, v + 1))}>+</button>
          <button type="button" aria-label={fullscreen ? 'Exit full screen' : 'Expand map'} onClick={() => setFullscreen((v) => !v)}>
            {fullscreen ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
          </button>
        </div>
      </div>
      <div
        ref={mapRef}
        className="threat-map cyclone-map"
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
      >
        {tiles}
        <svg viewBox={`0 0 ${mapSize.width} ${mapSize.height}`} preserveAspectRatio="none" className="map-overlay" style={{ width: mapSize.width, height: mapSize.height }}>
          {/* GDACS storms: wind-impact areas under tracks, ended storms greyed. */}
          {stormLayers.map(({ storm }) => (
            <g key={`zones-${storm.id}`} className={`storm-layer ${storm.current ? '' : 'storm-ended'} ${focusId === storm.id ? 'storm-focused' : ''}`}>
              {storm.wind_zones.flatMap((zone, index) => outerRings(zone.geometry).map((ring, i) => (
                <polygon key={`${index}-${i}`} points={ringPoints(ring)} className={`storm-zone storm-zone-${zone.level}`}>
                  <title>{`${storm.name}: ${zone.level} wind-impact area${zone.label ? ` (${zone.label})` : ''}`}</title>
                </polygon>
              )))}
              {outerRings(storm.cone).map((ring, index) => (
                <polygon key={`cone-${index}`} points={ringPoints(ring)} className="forecast-cone storm-cone"><title>{`${storm.name}: forecast uncertainty cone`}</title></polygon>
              ))}
            </g>
          ))}
          {stormLayers.map(({ storm, observed: past, forecast: ahead, latest }) => {
            const ended = !storm.current;
            const head = latest ? at(latest.lat, latest.lon) : null;
            return (
              <g key={`track-${storm.id}`} className={`storm-layer ${ended ? 'storm-ended' : ''}`}>
                {past.length > 1 && <polyline points={linePoints(past)} className="storm-track" />}
                {ahead.length > 0 && <polyline points={linePoints(latest && !latest.forecast ? [latest, ...ahead] : ahead)} className="storm-track storm-track-forecast" />}
                {past.map((point, index) => {
                  if (!ended && latest && point.lat === latest.lat && point.lon === latest.lon && point.time === latest.time) return null;
                  const { x, y } = at(point.lat, point.lon);
                  return <circle key={`p-${index}`} cx={x} cy={y} r="4" className="storm-point"><title>{`${storm.name} · observed · ${point.time || 'time not reported'}${point.category ? ` · ${point.category}` : ''}`}</title></circle>;
                })}
                {ahead.map((point, index) => {
                  const { x, y } = at(point.lat, point.lon);
                  return <circle key={`f-${index}`} cx={x} cy={y} r="5" className="storm-point storm-point-forecast"><title>{`${storm.name} · forecast · ${point.time || 'time not reported'}${point.category ? ` · ${point.category}` : ''}`}</title></circle>;
                })}
                {head && latest && (ended ? (
                  <g>
                    <circle cx={head.x} cy={head.y} r="7" className="storm-ended-dot" />
                    <text x={head.x + 11} y={head.y - 9} className="map-label storm-label">{`${storm.name} · ended`}</text>
                    <title>{`${storm.name} (ended) · last position ${latest.time || 'time not reported'}`}</title>
                  </g>
                ) : (
                  <Swirl x={head.x} y={head.y} label={`${storm.name.toUpperCase()} · NOW`}
                    title={`${storm.name} latest position · ${latest.time || 'time not reported'}`} />
                ))}
              </g>
            );
          })}
          {/* IMD layers (primary source when configured). */}
          {windZones.flatMap((zone, index) => outerRings(zone.geometry).map((ring, i) => (
            <polygon key={`wind-${index}-${i}`} points={ringPoints(ring)} className="wind-zone"><title>{`Official IMD wind warning: ${zone.band}`}</title></polygon>
          )))}
          {outerRings(cone).map((ring, index) => (
            <polygon key={`cone-${index}`} points={ringPoints(ring)} className="forecast-cone"><title>Official IMD forecast area</title></polygon>
          ))}
          {path.length > 1 && <polyline points={path.map((p) => { const q = project(p); return `${q.x},${q.y}`; }).join(' ')} className="cyclone-path" />}
          {sortedObserved.slice(0, -1).map((point, index) => {
            const { x, y } = project(point);
            return <circle key={`past-${point.time}-${index}`} cx={x} cy={y} r="5" className="storm-observed"><title>{`Observed position · ${point.time || 'time unavailable'}`}</title></circle>;
          })}
          {sortedForecast.map((point, index) => {
            const { x, y } = project(point);
            return <circle key={`forecast-${point.time}-${index}`} cx={x} cy={y} r="6" className="storm-forecast"><title>{`Forecast position · ${point.time || 'time unavailable'}`}</title></circle>;
          })}
          {latestObserved && (() => {
            const { x, y } = project(latestObserved);
            return <Swirl x={x} y={y} label={`${latestObserved.cyclone_name || 'CYCLONE'} · NOW`}
              title={`${latestObserved.cyclone_name || 'Cyclone'} latest observed position: ${currentPosition} · ${latestObserved.time || 'time unavailable'}`} />;
          })()}
          <g>
            <circle cx={here.x} cy={here.y} r="10" className="location-halo" />
            <circle cx={here.x} cy={here.y} r="5" className="location-dot" />
            <text x={here.x + 12} y={here.y + 19} className="map-label">{locationName}</text>
          </g>
        </svg>
        <span className="map-attribution">© OpenStreetMap contributors</span>
      </div>
      <div className="map-legend cyclone-map-legend">
        {anyCurrent && <span><i className="legend-current-cyclone" />Latest cyclone position</span>}
        {anyEnded && <span><i className="legend-ended" />Ended storm (last position)</span>}
        <span><i className="legend-forecast-hollow" />Forecast position</span>
        <span><i className="legend-location" />Your selected location</span>
        {(['red', 'orange', 'green'] as const).filter((level) => zoneLevels.has(level)).map((level) => (
          <span key={level}><i className={`legend-zone legend-zone-${level}`} />{level[0].toUpperCase() + level.slice(1)} wind-impact area</span>
        ))}
        {windZones.length > 0 && <span><i className="legend-wind" />IMD wind warning area</span>}
        {(!!cone || storms.some((s) => s.cone)) && <span><i className="legend-cone" />Possible path area</span>}
      </div>
      {note && <p className="map-data-note">{note}</p>}
    </div>
  );
}
