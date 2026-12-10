"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import dynamic from "next/dynamic";
import { AppHeader } from "@/components/app-header";
import { PageHero } from "@/components/ui/page-hero";
import { useRequireAuth } from "@/lib/use-require-auth";
import { listRecords } from "@/lib/ground-motion-api";
import type { GMRecord } from "@/lib/ground-motion-types";
import { regionColor } from "@/lib/region-colors";
import type { GMPoint } from "@/components/ground-motion/GMMap";

/** Mapa client-only — Leaflet requiere window. */
const GMMap = dynamic(() => import("@/components/ground-motion/GMMap"), {
  ssr: false,
  loading: () => (
    <div className="h-full w-full flex items-center justify-center text-sm text-[var(--text-muted)]">
      Cargando mapa…
    </div>
  ),
});

type MetaField = string | number | boolean | number[][] | null | undefined;

function _str(md: GMRecord["metadata_json"], key: string): string | null {
  const v = md?.[key] as MetaField;
  return v != null && v !== "" ? String(v) : null;
}
function _num(md: GMRecord["metadata_json"], key: string): number | null {
  const v = md?.[key] as MetaField;
  if (v == null || v === "") return null;
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? n : null;
}

// Epicentro San José del Palmar (Chocó) — coords del municipio.
const EPICENTER = { lat: 4.9077, lon: -76.2379, label: "San José del Palmar, Chocó" };

export default function GroundMotionMapPage() {
  useRequireAuth();

  const [records, setRecords]   = useState<GMRecord[]>([]);
  const [isLoading, setLoading] = useState(true);
  const [error, setError]       = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const [activeRegion, setActiveRegion] = useState<"all" | string>("all");
  const [showFlatfile, setShowFlatfile] = useState(true);
  const [showWithSignal, setShowWithSignal] = useState(true);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const rs = await listRecords();
        if (!cancelled) {
          setRecords(rs);
          setLoading(false);
        }
      } catch (e) {
        if (!cancelled) {
          setError(e instanceof Error ? e.message : String(e));
          setLoading(false);
        }
      }
    })();
    return () => { cancelled = true; };
  }, []);

  // ── Puntos del mapa (uno por registro con coords) ──────────────────────────
  const allPoints: GMPoint[] = useMemo(() => {
    const out: GMPoint[] = [];
    for (const r of records) {
      const md = r.metadata_json || {};
      // Preferimos coords CEER (más precisas) con fallback a las legacy del CSV.
      const lat = _num(md, "ceer_latitude") ?? _num(md, "latitude");
      const lon = _num(md, "ceer_longitude") ?? _num(md, "longitude");
      if (lat == null || lon == null) continue;
      out.push({
        id:          r.id,
        station:     _str(md, "station") ?? r.name,
        component:   (_str(md, "component") ?? "").toUpperCase(),
        name:        r.name,
        region:      _str(md, "region") ?? "SGC",
        soil:        _str(md, "ceer_soil_class") ?? _str(md, "soil_class"),
        lat, lon,
        flatfileOnly: md.flatfile_only === true,
        pga_g:       _num(md, "ceer_pga_rotd50_g"),
        rrup_km:     _num(md, "ceer_rrup_km"),
      });
    }
    // Dedupe por estación: un pin por estación física. El id guardado es el del
    // componente con más info (preferimos el que tenga PGA + señal).
    const byStation = new Map<string, GMPoint>();
    for (const p of out) {
      const key = `${p.region}/${p.station}`;
      const prev = byStation.get(key);
      if (!prev) { byStation.set(key, p); continue; }
      // Preferimos el que tenga señal; entre iguales, el que tenga PGA.
      const prevScore = (prev.flatfileOnly ? 0 : 2) + (prev.pga_g != null ? 1 : 0);
      const curScore  = (p.flatfileOnly ? 0 : 2)    + (p.pga_g    != null ? 1 : 0);
      if (curScore > prevScore) byStation.set(key, p);
    }
    return Array.from(byStation.values());
  }, [records]);

  const regions = useMemo(
    () => Array.from(new Set(allPoints.map((p) => p.region))).sort(),
    [allPoints],
  );

  const points = useMemo(
    () => allPoints.filter((p) => {
      if (activeRegion !== "all" && p.region !== activeRegion) return false;
      if (!showFlatfile   &&  p.flatfileOnly) return false;
      if (!showWithSignal && !p.flatfileOnly) return false;
      return true;
    }),
    [allPoints, activeRegion, showFlatfile, showWithSignal],
  );

  const counts = useMemo(() => {
    const flat = points.filter((p) => p.flatfileOnly).length;
    return { total: points.length, withSignal: points.length - flat, flatfile: flat };
  }, [points]);

  return (
    <div className="flex flex-col h-screen">
      <AppHeader crumb="Análisis de Movimiento del Suelo" />
      <PageHero
        eyebrow="Sismología · Distribución geográfica"
        title="Mapa de Estaciones"
        subtitle="Red CEER / SGC durante el sismo de San José del Palmar (10-ago-2026). Tamaño de pin proporcional al PGA_RotD50; triángulos = registros tabulados sin señal AT2; estrella roja = epicentro."
        tone="blue"
        icon="seismograph"
        actions={
          <Link
            href="/ground-motion"
            className="pl-cta-ghost"
            title="Volver al listado de registros"
          >
            <span className="text-base leading-none">≡</span>
            Vista lista
          </Link>
        }
      />

      <div className="flex-1 overflow-hidden">
        <div className="max-w-7xl mx-auto px-6 py-4 h-full flex flex-col gap-4">

          {/* Barra de filtros + leyenda compacta */}
          <div className="pl-glass rounded-xl border border-[var(--panel-muted)]/40 p-3 flex flex-wrap items-center gap-x-4 gap-y-2">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-xs font-semibold text-[var(--text-muted)] uppercase tracking-wider">Región</span>
              <Chip active={activeRegion === "all"} onClick={() => setActiveRegion("all")}>
                Todas
              </Chip>
              {regions.map((r) => (
                <Chip
                  key={r}
                  active={activeRegion === r}
                  onClick={() => setActiveRegion(r)}
                  color={regionColor(r)}
                >
                  {r}
                </Chip>
              ))}
            </div>

            <div className="h-5 w-px bg-[var(--panel-muted)]/50" />

            <div className="flex items-center gap-2">
              <span className="text-xs font-semibold text-[var(--text-muted)] uppercase tracking-wider">Tipo</span>
              <Toggle active={showWithSignal} onClick={() => setShowWithSignal((v) => !v)}>
                <span className="inline-block w-2 h-2 rounded-full bg-[var(--text)]" />
                Con señal AT2
              </Toggle>
              <Toggle active={showFlatfile} onClick={() => setShowFlatfile((v) => !v)}>
                <span className="inline-block w-0 h-0 border-l-[5px] border-r-[5px] border-b-[8px] border-l-transparent border-r-transparent border-b-cyan-400" />
                Solo tabla CEER
              </Toggle>
            </div>

            <div className="ml-auto text-xs font-mono text-[var(--text-muted)]">
              <span className="font-semibold text-[var(--text)]">{counts.total}</span> estaciones
              {" · "}
              <span className="text-emerald-500">{counts.withSignal}</span> con señal
              {" · "}
              <span className="text-cyan-500">{counts.flatfile}</span> tabla CEER
            </div>
          </div>

          {/* Mapa */}
          <div className="flex-1 min-h-0 relative pl-glass rounded-xl border border-[var(--panel-muted)]/40 overflow-hidden">
            {isLoading ? (
              <div className="h-full flex items-center justify-center text-[var(--text-muted)]">Cargando registros…</div>
            ) : error ? (
              <div className="h-full flex items-center justify-center text-rose-500">{error}</div>
            ) : (
              <>
                <GMMap
                  points={points}
                  selectedId={selectedId}
                  onSelect={setSelectedId}
                  epicenter={EPICENTER}
                />
                {/* Leyenda flotante — esquina inferior izquierda */}
                <div className="absolute left-3 bottom-3 z-[500] pl-glass rounded-lg border border-[var(--panel-muted)]/50 p-3 text-xs space-y-1.5 backdrop-blur-md max-w-[240px]">
                  <div className="font-semibold text-[var(--text)] text-[11px] uppercase tracking-wider mb-1">Leyenda</div>
                  <LegendRow swatch={<span className="inline-block w-3 h-3 rounded-full bg-emerald-500 border border-white/50" />}>
                    Pin circular · con señal AT2
                  </LegendRow>
                  <LegendRow swatch={<span className="inline-block w-0 h-0 border-l-[6px] border-r-[6px] border-b-[10px] border-l-transparent border-r-transparent border-b-cyan-400" />}>
                    Triángulo · solo tabla CEER
                  </LegendRow>
                  <LegendRow swatch={<span className="text-rose-500 text-base leading-none">★</span>}>
                    Epicentro del evento
                  </LegendRow>
                  <div className="pt-1.5 border-t border-[var(--panel-muted)]/50">
                    <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">Tamaño ∝ PGA_RotD50</div>
                    <div className="flex items-end gap-2 mt-1">
                      <span className="inline-block w-2 h-2 rounded-full bg-slate-400" />
                      <span className="inline-block w-3 h-3 rounded-full bg-slate-400" />
                      <span className="inline-block w-4 h-4 rounded-full bg-slate-400" />
                      <span className="inline-block w-5 h-5 rounded-full bg-slate-400" />
                      <span className="text-[10px] font-mono text-[var(--text-muted)] ml-1">0.001 → 0.4 g</span>
                    </div>
                  </div>
                </div>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

// ─── Pequeños helpers UI ─────────────────────────────────────────────────────

function Chip({
  active, onClick, color, children,
}: {
  active: boolean;
  onClick: () => void;
  color?: string;
  children: React.ReactNode;
}) {
  const activeStyle = active && color
    ? { background: color, color: "#ffffff", boxShadow: `0 4px 14px -4px ${color}99` }
    : undefined;
  return (
    <button
      onClick={onClick}
      className={`px-2.5 py-1 rounded-md text-xs font-semibold transition-all ${
        active
          ? "text-white shadow"
          : "bg-[var(--panel-muted)]/40 text-[var(--text-muted)] hover:text-[var(--text)] border border-[var(--panel-muted)]/50 hover:border-[var(--color-accent)]/40"
      }`}
      style={activeStyle ?? (active ? {
        background: "linear-gradient(135deg, #22d3ee 0%, #3b82f6 100%)",
        color: "#ffffff",
        boxShadow: "0 4px 14px -4px rgba(59,130,246,0.5)",
      } : undefined)}
    >
      {children}
    </button>
  );
}

function Toggle({
  active, onClick, children,
}: {
  active: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      onClick={onClick}
      className={`px-2.5 py-1 rounded-md text-xs font-semibold border transition-all flex items-center gap-1.5 ${
        active
          ? "bg-[var(--panel-muted)]/50 text-[var(--text)] border-[var(--panel-muted)]/70"
          : "bg-transparent text-[var(--text-muted)]/60 border-[var(--panel-muted)]/40 opacity-60 hover:opacity-90"
      }`}
    >
      {children}
    </button>
  );
}

function LegendRow({ swatch, children }: { swatch: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="flex items-center gap-2 text-[var(--text)]">
      <span className="w-5 flex items-center justify-center">{swatch}</span>
      <span className="text-[11px]">{children}</span>
    </div>
  );
}
