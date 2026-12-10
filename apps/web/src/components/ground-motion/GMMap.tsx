"use client";

import "leaflet/dist/leaflet.css";
import { Fragment, useMemo } from "react";
import {
  CircleMarker,
  MapContainer,
  Marker,
  Popup,
  TileLayer,
  Tooltip,
  useMap,
} from "react-leaflet";
import L, { LatLngBounds } from "leaflet";
import { useTheme } from "@/lib/theme";
import { regionColor } from "@/lib/region-colors";

export interface GMPoint {
  id:        string;
  station:   string;
  component: string;         // EW, NS, ROTD50, ...
  name:      string;         // nombre del registro (COALA_EW, CLOCC_RotD50)
  region:    string;
  soil:      string | null;
  lat:       number;
  lon:       number;
  flatfileOnly: boolean;
  pga_g:     number | null;  // PGA_RotD50 del flatfile (o null)
  rrup_km:   number | null;
}

interface Props {
  points: GMPoint[];
  selectedId: string | null;
  onSelect:  (id: string) => void;
  /** Epicentro del evento (opcional); se dibuja como estrella roja. */
  epicenter?: { lat: number; lon: number; label: string; magnitude?: number };
  /** Centro inicial — default Colombia. */
  initialCenter?: [number, number];
  initialZoom?: number;
}

/** Encuadra el mapa sobre todos los puntos al montar. Responde solo a cambios
 * del número de puntos (filtros), no a cambios de selección. */
function FitBoundsOnChange({ bounds }: { bounds: LatLngBounds | null }) {
  const map = useMap();
  useMemo(() => {
    if (!bounds || !bounds.isValid()) return;
    map.fitBounds(bounds, { padding: [48, 48], maxZoom: 9, animate: false });
  }, [bounds, map]);
  return null;
}

/** Escala log del radio del pin por PGA — min 5px (sin dato) → max 16px (PGA ≥ 0.4g). */
function pinRadius(pga: number | null, selected: boolean): number {
  if (pga == null) return selected ? 9 : 6;
  // log map 0.001 g → 0; 0.4 g → 1
  const t = Math.max(0, Math.min(1, (Math.log10(pga) - Math.log10(0.001)) / (Math.log10(0.4) - Math.log10(0.001))));
  const base = 5 + t * 10;
  return selected ? base + 4 : base;
}

/** DivIcon de triángulo para registros flatfile-only (CEER sin AT2). */
function flatfileTriangle(color: string, size: number, selected: boolean): L.DivIcon {
  const s = size * 2;
  const border = selected ? "#ffffff" : color;
  const stroke = selected ? 3 : 1.2;
  const svg = `
<svg xmlns="http://www.w3.org/2000/svg" width="${s}" height="${s}" viewBox="0 0 ${s} ${s}" style="display:block;overflow:visible">
  <polygon points="${s/2},2 ${s - 2},${s - 2} 2,${s - 2}"
           fill="${color}" fill-opacity="0.82"
           stroke="${border}" stroke-width="${stroke}" stroke-linejoin="round"/>
</svg>`;
  return L.divIcon({
    html: svg,
    className: "gm-flatfile-pin",
    iconSize: [s, s],
    iconAnchor: [s / 2, s / 2],
    popupAnchor: [0, -s / 2],
  });
}

/** Estrella para el epicentro del evento. */
function epicenterIcon(): L.DivIcon {
  const svg = `
<svg xmlns="http://www.w3.org/2000/svg" width="36" height="36" viewBox="0 0 36 36" style="display:block">
  <defs>
    <filter id="g" x="-50%" y="-50%" width="200%" height="200%">
      <feGaussianBlur stdDeviation="2.5"/>
    </filter>
  </defs>
  <polygon points="18,2 22,13 34,13 24,20 28,32 18,25 8,32 12,20 2,13 14,13"
           fill="#dc2626" opacity="0.35" filter="url(#g)"/>
  <polygon points="18,2 22,13 34,13 24,20 28,32 18,25 8,32 12,20 2,13 14,13"
           fill="#dc2626" stroke="#ffffff" stroke-width="1.5" stroke-linejoin="round"/>
</svg>`;
  return L.divIcon({
    html: svg,
    className: "gm-epicenter-pin",
    iconSize: [36, 36],
    iconAnchor: [18, 18],
    popupAnchor: [0, -18],
  });
}

export default function GMMap({
  points,
  selectedId,
  onSelect,
  epicenter,
  initialCenter = [4.5, -74.1],
  initialZoom = 6,
}: Props) {
  const { theme } = useTheme();

  const bounds = useMemo<LatLngBounds | null>(() => {
    if (points.length === 0) return null;
    const lats = points.map((p) => p.lat);
    const lons = points.map((p) => p.lon);
    if (epicenter) {
      lats.push(epicenter.lat);
      lons.push(epicenter.lon);
    }
    return new LatLngBounds(
      [Math.min(...lats), Math.min(...lons)],
      [Math.max(...lats), Math.max(...lons)],
    );
  }, [points, epicenter]);

  const tileUrl = "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png";

  return (
    <MapContainer
      center={initialCenter}
      zoom={initialZoom}
      style={{ height: "100%", width: "100%", borderRadius: "0.75rem" }}
      attributionControl={false}
      scrollWheelZoom={true}
    >
      <TileLayer
        key={theme}
        url={tileUrl}
        attribution='© <a href="https://openstreetmap.org">OpenStreetMap</a>'
        maxZoom={19}
        className={`pl-tile-${theme}`}
      />
      <FitBoundsOnChange bounds={bounds} />

      {epicenter && (
        <Marker position={[epicenter.lat, epicenter.lon]} icon={epicenterIcon()}>
          <Tooltip direction="top" offset={[0, -18]} opacity={0.95} permanent={false}>
            <span className="font-mono text-[11px] font-semibold">Epicentro</span>
          </Tooltip>
          <Popup>
            <div className="text-xs leading-5">
              <div className="font-semibold text-rose-600">★ Epicentro</div>
              <div>{epicenter.label}</div>
              {epicenter.magnitude != null && (
                <div className="font-mono mt-1">Magnitud M {epicenter.magnitude.toFixed(1)}</div>
              )}
            </div>
          </Popup>
        </Marker>
      )}

      {points.map((pt) => {
        const sel   = pt.id === selectedId;
        const color = regionColor(pt.region);
        const r     = pinRadius(pt.pga_g, sel);
        const label = (
          <Tooltip
            permanent={sel}
            direction="top"
            offset={[0, sel ? -14 : -8]}
            opacity={0.95}
          >
            <span className="font-mono text-[11px] font-semibold">{pt.station}</span>
          </Tooltip>
        );
        const popup = (
          <Popup>
            <div className="text-xs leading-5 min-w-[160px]">
              <div className="flex items-center gap-2 mb-1">
                <span className="font-semibold">{pt.station}</span>
                {pt.flatfileOnly && (
                  <span className="text-[9px] font-mono font-bold px-1.5 py-0.5 rounded uppercase tracking-wider
                                   border border-cyan-500/50 bg-cyan-500/10 text-cyan-600">
                    CEER
                  </span>
                )}
              </div>
              <div className="text-slate-500">{pt.region} · suelo {pt.soil ?? "s/d"}</div>
              <div className="mt-1 font-mono text-slate-700 dark:text-slate-200">
                <div>PGA: {pt.pga_g != null ? `${pt.pga_g.toFixed(3)} g` : "—"}</div>
                <div>R_rup: {pt.rrup_km != null ? `${pt.rrup_km.toFixed(1)} km` : "—"}</div>
              </div>
              <a
                href={`/ground-motion/${pt.id}`}
                className="inline-block mt-2 text-xs font-semibold text-cyan-600 hover:text-cyan-700 underline underline-offset-2"
              >
                Abrir registro →
              </a>
            </div>
          </Popup>
        );

        if (pt.flatfileOnly) {
          return (
            <Marker
              key={pt.id}
              position={[pt.lat, pt.lon]}
              icon={flatfileTriangle(color, r, sel)}
              eventHandlers={{ click: () => onSelect(pt.id) }}
            >
              {label}
              {popup}
            </Marker>
          );
        }

        return (
          <Fragment key={pt.id}>
            {sel && (
              <CircleMarker
                center={[pt.lat, pt.lon]}
                radius={r + 10}
                pathOptions={{
                  color,
                  fillColor:   color,
                  fillOpacity: 0.18,
                  weight:      0,
                  interactive: false,
                }}
              />
            )}
            <CircleMarker
              center={[pt.lat, pt.lon]}
              radius={r}
              pathOptions={{
                color:       sel ? "#ffffff" : color,
                fillColor:   color,
                fillOpacity: sel ? 1 : 0.82,
                weight:      sel ? 3 : 1,
              }}
              eventHandlers={{ click: () => onSelect(pt.id) }}
            >
              {label}
              {popup}
            </CircleMarker>
          </Fragment>
        );
      })}
    </MapContainer>
  );
}
