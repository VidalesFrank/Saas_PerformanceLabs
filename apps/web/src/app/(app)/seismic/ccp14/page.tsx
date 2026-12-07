"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AppHeader } from "@/components/app-header";
import { SpectrumChart, interpolateSpectrum } from "@/components/seismic/SpectrumChart";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Input, Label } from "@/components/ui/input";
import { PageHero, PageHeroChip } from "@/components/ui/page-hero";
import { api } from "@/lib/api";
import type {
  Ccp14EspectroResult,
  Ccp14MunicipioInfo,
  Ccp14MunicipiosStats,
  Ccp14OperationalCategory,
  Ccp14OperationalCategoryInfo,
  Ccp14RFactors,
  Ccp14SoilType,
  Ccp14SoilTypeInfo,
  Ccp14PerformanceZone,
} from "@/lib/ccp14-types";
import type { ParametrosEspectro } from "@/lib/seismic-types";
import { useRequireAuth } from "@/lib/use-require-auth";

type SpecTab = "Sa" | "Sd" | "Sv";

const SOIL_COLORS: Record<string, string> = {
  A: "#087f5b", B: "#0e7fa8", C: "#7048e8", D: "#b45309", E: "#c81e3a",
};

// Categorias operacionales — semaforizadas (critico rojo, esencial ambar, otro azul)
const CATEGORY_ACCENT: Record<Ccp14OperationalCategory, string> = {
  critico:  "#ef4444",
  esencial: "#f59e0b",
  otro:     "#0e7fa8",
};

const ZONE_BADGE: Record<Ccp14PerformanceZone, { label: string; className: string }> = {
  1: { label: "Zona 1 — Baja",           className: "bg-success/15 text-success" },
  2: { label: "Zona 2 — Intermedia",     className: "bg-warning/15 text-warning" },
  3: { label: "Zona 3 — Alta",           className: "bg-danger/15 text-danger" },
  4: { label: "Zona 4 — Muy alta",       className: "bg-danger/25 text-danger" },
};

/**
 * Adapta los parametros CCP-14 al shape que espera SpectrumChart
 * (que fue disenado para NSR-10 con Aa/Av/Fa/Fv/SDs/SD1/T0/Ts/TL).
 * Ponemos TL = Ts * 10 para que la "zona larga" del shading no aparezca
 * (CCP-14 no tiene corte TL — el espectro es SD1/T hasta infinito).
 */
function paramsForChart(r: Ccp14EspectroResult, T_max: number): ParametrosEspectro {
  const p = r.params;
  return {
    Aa: p.PGA ?? 0, Av: p.S1 ?? 0,
    Fa: p.Fa ?? 1, Fv: p.Fv ?? 1,
    SDs: p.SDs, SD1: p.SD1,
    T0: p.T0, Ts: p.Ts,
    TL: Math.max(T_max + 1, p.Ts * 10),  // efectivamente sin corte TL
    I: 1, use_group: "I",
  };
}

function exportCSV(result: Ccp14EspectroResult) {
  const m = result.municipio;
  const p = result.params;
  const header = [
    `# Espectro CCP-14 — ${m?.nombre ?? "Microzonificacion particular"} (${m?.departamento ?? "-"})`,
    `# Categoria operacional: ${p.operational_category} | Suelo ${p.soil_type ?? "-"} | PGA=${p.PGA ?? "-"} | Ss=${p.Ss ?? "-"} | S1=${p.S1 ?? "-"}`,
    `# Fpga=${p.Fpga ?? "-"} | Fa=${p.Fa ?? "-"} | Fv=${p.Fv ?? "-"} | As=${p.As} | SDs=${p.SDs} | SD1=${p.SD1} | T0=${p.T0}s | Ts=${p.Ts}s`,
    `# Zona desempeno sismico: ${p.zona_desempeno} (${p.zona_desempeno_label})`,
    `# Periodo retorno: ${p.periodo_retorno_anos ?? 1000} anos | Amortiguamiento: ${((p.amortiguamiento ?? 0.05) * 100).toFixed(0)}%`,
    "T (s),Sa (g),Sd (cm),Sv (cm/s)",
  ].join("\n");
  const rows = result.puntos.map((pt) => `${pt.T},${pt.Sa},${pt.Sd},${pt.Sv}`).join("\n");
  const blob = new Blob([header + "\n" + rows], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `espectro-ccp14-${(m?.nombre ?? "sitio").toLowerCase().replace(/\s+/g, "-")}-suelo${p.soil_type ?? "x"}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

async function exportPDF(result: Ccp14EspectroResult, chartsEl: HTMLElement | null) {
  const [{ jsPDF }, html2canvas] = await Promise.all([
    import("jspdf"),
    import("html2canvas").then((m) => m.default),
  ]);

  const doc = new jsPDF({ orientation: "portrait", unit: "mm", format: "a4" });
  const W = doc.internal.pageSize.getWidth();
  const margin = 18;
  let y = 20;

  const m = result.municipio;
  const p = result.params;

  doc.setFontSize(15);
  doc.setFont("helvetica", "bold");
  doc.text("Espectro de Diseño — CCP-14 (Puentes)", margin, y);
  y += 8;

  doc.setFontSize(10);
  doc.setFont("helvetica", "normal");
  doc.setTextColor(80, 90, 110);
  if (m) {
    doc.text(`Puente en: ${m.nombre}, ${m.departamento}`, margin, y);
    y += 5;
  }
  doc.text(
    `Suelo: ${p.soil_type ?? "-"}   |   Categoría: ${p.operational_category}   |   Zona: ${p.zona_desempeno}   |   Periodo retorno: ${p.periodo_retorno_anos ?? 1000} años   |   Generado: ${new Date().toLocaleDateString("es-CO")}`,
    margin, y
  );
  y += 9;

  doc.setDrawColor(215, 219, 228);
  doc.line(margin, y, W - margin, y);
  y += 7;

  doc.setFont("helvetica", "bold");
  doc.setFontSize(10);
  doc.setTextColor(16, 21, 34);
  doc.text("Parámetros espectrales CCP-14", margin, y);
  y += 6;

  const rows: [string, string, string, string][] = [
    ["PGA", `${(p.PGA ?? 0).toFixed(3)} g`, "Fpga", (p.Fpga ?? 1).toFixed(3)],
    ["Ss",  `${(p.Ss  ?? 0).toFixed(3)} g`, "Fa",   (p.Fa   ?? 1).toFixed(3)],
    ["S1",  `${(p.S1  ?? 0).toFixed(3)} g`, "Fv",   (p.Fv   ?? 1).toFixed(3)],
    ["As = Fpga·PGA", `${p.As.toFixed(4)} g`, "SDs = Fa·Ss", `${p.SDs.toFixed(4)} g`],
    ["SD1 = Fv·S1",   `${p.SD1.toFixed(4)} g`, "Ts = SD1/SDs", `${p.Ts.toFixed(4)} s`],
    ["T₀ = 0.2·Ts",   `${p.T0.toFixed(4)} s`,  "Zona desempeño", String(p.zona_desempeno)],
  ];

  doc.setFontSize(9);
  const colW = (W - 2 * margin) / 4;
  for (const row of rows) {
    doc.setFont("helvetica", "bold");
    doc.setTextColor(84, 91, 108);
    doc.text(row[0], margin, y);
    doc.setFont("helvetica", "normal");
    doc.setTextColor(16, 21, 34);
    doc.text(row[1], margin + colW, y);
    if (row[2]) {
      doc.setFont("helvetica", "bold");
      doc.setTextColor(84, 91, 108);
      doc.text(row[2], margin + colW * 2, y);
      doc.setFont("helvetica", "normal");
      doc.setTextColor(16, 21, 34);
      doc.text(row[3], margin + colW * 3, y);
    }
    y += 5.5;
  }

  y += 4;
  doc.setDrawColor(215, 219, 228);
  doc.line(margin, y, W - margin, y);
  y += 6;

  if (chartsEl) {
    try {
      const canvas = await html2canvas(chartsEl, { scale: 2, backgroundColor: "#ffffff" });
      const imgW = W - 2 * margin;
      const imgH = (canvas.height * imgW) / canvas.width;
      doc.addImage(canvas.toDataURL("image/png"), "PNG", margin, y, imgW, imgH);
      y += imgH + 4;
    } catch { /* ignore */ }
  }

  doc.setFontSize(8);
  doc.setTextColor(120, 128, 140);
  doc.text(
    "Fuente: CCP-14 — Código Colombiano de Diseño de Puentes (INVIAS/AIS 2014) · Sección 3.10 Efectos Sísmicos",
    margin, 285,
  );

  doc.save(`espectro-ccp14-${(m?.nombre ?? "sitio").toLowerCase().replace(/\s+/g, "-")}.pdf`);
}


export default function SeismicCcp14Page() {
  const ready = useRequireAuth();

  const [allMunicipios, setAllMunicipios] = useState<Ccp14MunicipioInfo[]>([]);
  const [query, setQuery] = useState("");
  const [suggestions, setSuggestions] = useState<Ccp14MunicipioInfo[]>([]);
  const [selected, setSelected] = useState<Ccp14MunicipioInfo | null>(null);

  const [stats, setStats] = useState<Ccp14MunicipiosStats | null>(null);
  const [soilTypes, setSoilTypes] = useState<Ccp14SoilTypeInfo[]>([]);
  const [categories, setCategories] = useState<Ccp14OperationalCategoryInfo[]>([]);
  const [rFactors, setRFactors] = useState<Ccp14RFactors | null>(null);

  const [soilType, setSoilType] = useState<Ccp14SoilType>("D");
  const [category, setCategory] = useState<Ccp14OperationalCategory>("otro");
  const T_MAX = 4.0;

  const [result, setResult] = useState<Ccp14EspectroResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<SpecTab>("Sa");
  const [showTable, setShowTable] = useState(false);
  const [showRTable, setShowRTable] = useState(false);
  const [taInput, setTaInput] = useState("");
  const [exporting, setExporting] = useState(false);

  const chartsRef = useRef<HTMLDivElement>(null);
  const searchDebounce = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    api.get<Ccp14MunicipioInfo[]>("/api/v1/seismic/ccp14/municipios/all", false).then(setAllMunicipios).catch(() => {});
    api.get<Ccp14SoilTypeInfo[]>("/api/v1/seismic/ccp14/soil-types", false).then(setSoilTypes).catch(() => {});
    api.get<Ccp14OperationalCategoryInfo[]>("/api/v1/seismic/ccp14/operational-categories", false).then(setCategories).catch(() => {});
    api.get<Ccp14MunicipiosStats>("/api/v1/seismic/ccp14/municipios/stats", false).then(setStats).catch(() => {});
    api.get<Ccp14RFactors>("/api/v1/seismic/ccp14/r-factors", false).then(setRFactors).catch(() => {});
  }, []);

  useEffect(() => {
    if (searchDebounce.current) clearTimeout(searchDebounce.current);
    if (!query.trim()) { setSuggestions([]); return; }
    searchDebounce.current = setTimeout(() => {
      api
        .get<Ccp14MunicipioInfo[]>(`/api/v1/seismic/ccp14/municipios?q=${encodeURIComponent(query)}&limit=20`, false)
        .then(setSuggestions)
        .catch(() => setSuggestions([]));
    }, 280);
    return () => { if (searchDebounce.current) clearTimeout(searchDebounce.current); };
  }, [query]);

  const ta = taInput.trim() ? parseFloat(taInput) : NaN;
  const taValid = !isNaN(ta) && ta > 0;

  const saAtTa = useMemo(
    () => (taValid && result ? interpolateSpectrum(result.puntos, ta, "Sa") : null),
    [taValid, result, ta],
  );

  const calculateSpectrum = useCallback(
    async (mun: Ccp14MunicipioInfo, soil: Ccp14SoilType, cat: Ccp14OperationalCategory) => {
      setLoading(true);
      setError(null);
      try {
        const res = await api.post<Ccp14EspectroResult>("/api/v1/seismic/ccp14/espectro", {
          municipio_id: mun.id,
          soil_type:    soil,
          operational_category: cat,
          T_max: T_MAX,
        });
        setResult(res);
      } catch (err: unknown) {
        setError(err instanceof Error ? err.message : "Error al calcular el espectro");
        setResult(null);
      } finally {
        setLoading(false);
      }
    },
    []
  );

  function selectMunicipio(m: Ccp14MunicipioInfo) {
    setSelected(m);
    setQuery(m.nombre);
    setSuggestions([]);
    calculateSpectrum(m, soilType, category);
  }

  function onSoilChange(s: Ccp14SoilType) {
    setSoilType(s);
    if (selected) calculateSpectrum(selected, s, category);
  }

  function onCategoryChange(c: Ccp14OperationalCategory) {
    setCategory(c);
    if (selected) calculateSpectrum(selected, soilType, c);
  }

  async function handlePDF() {
    if (!result) return;
    setExporting(true);
    try { await exportPDF(result, chartsRef.current); }
    finally { setExporting(false); }
  }

  if (!ready) return null;

  const zone = result?.params.zona_desempeno;
  const zoneBadge = zone ? ZONE_BADGE[zone] : null;
  const chartParams = result ? paramsForChart(result, T_MAX) : null;

  return (
    <div className="flex flex-1 flex-col">
      <AppHeader crumb="Espectros CCP-14 · Puentes" />
      <PageHero
        eyebrow="Sismología · Espectros de Puentes"
        title="Espectros de diseño CCP-14"
        subtitle="Código Colombiano de Diseño de Puentes (INVIAS/AIS 2014) · Sección 3.10. Periodo de retorno 1000 años (7% excedencia en 75 años). Mapas de PGA, Ss y S1 por zonas discretas."
        tone="amber"
        icon="wave"
        meta={
          stats ? (
            <>
              <PageHeroChip label="Municipios"     value={stats.total.toLocaleString()} tone="amber" />
              <PageHeroChip label="Zona 1 (baja)"  value={`${stats.por_zona_desempeno?.["1"] ?? 0}`} tone="emerald" />
              <PageHeroChip label="Zona 2"         value={`${stats.por_zona_desempeno?.["2"] ?? 0}`} tone="cyan" />
              <PageHeroChip label="Zona 3"         value={`${stats.por_zona_desempeno?.["3"] ?? 0}`} tone="amber" />
              <PageHeroChip label="Zona 4 (alta)"  value={`${stats.por_zona_desempeno?.["4"] ?? 0}`} tone="amber" />
            </>
          ) : null
        }
      />

      {/* Banner cross-link */}
      <div className="mx-auto w-full max-w-7xl px-6 pt-4">
        <Link
          href="/seismic"
          className="group flex items-center gap-2 rounded-md border border-border bg-surface-2/60 px-3 py-2 text-xs text-text-muted transition-colors hover:border-accent/50 hover:text-text"
        >
          <span className="font-mono text-[10px] uppercase tracking-wider text-text-muted/80">
            ¿Edificaciones?
          </span>
          <span>Ir a espectros NSR-10 (Título A — periodo retorno 475 años) →</span>
        </Link>
      </div>

      <main className="mx-auto grid w-full max-w-7xl flex-1 grid-cols-1 gap-6 px-6 py-6 lg:grid-cols-[360px_1fr]">
        {/* ── Panel izquierdo ── */}
        <div className="flex flex-col gap-5">
          {/* Búsqueda */}
          <Card>
            <CardHeader>
              <h1 className="text-base font-semibold text-text">Espectros CCP-14 · Puentes</h1>
              <p className="mt-0.5 text-xs text-text-muted">
                Espectro de diseño según el sitio y la clasificación operacional del puente.
              </p>
            </CardHeader>
            <CardBody className="flex flex-col gap-4">
              {/* Municipio */}
              <div className="relative">
                <div className="mb-1 flex items-baseline justify-between">
                  <Label htmlFor="mun-search">Sitio del puente</Label>
                  {stats && (
                    <span className="font-mono text-[10px] text-text-muted">
                      {stats.total} en catálogo (seed)
                    </span>
                  )}
                </div>
                <Input
                  id="mun-search"
                  placeholder="Buscar municipio o departamento…"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  autoComplete="off"
                />
                {suggestions.length > 0 && (
                  <ul className="absolute z-50 mt-1 max-h-96 w-full overflow-y-auto overflow-hidden rounded-md border border-[var(--panel-muted)]/60 bg-[var(--color-surface)] shadow-xl">
                    {suggestions.map((m) => (
                      <li key={m.id}>
                        <button
                          type="button"
                          className="flex w-full items-center justify-between px-3 py-2 text-left text-sm transition-colors hover:bg-[var(--panel-muted)]/40"
                          onClick={() => selectMunicipio(m)}
                        >
                          <span className="min-w-0 flex-1">
                            <span className="font-semibold text-text">{m.nombre}</span>
                            <span className="ml-2 text-[11px] text-text-muted">{m.departamento}</span>
                          </span>
                          <span className="ml-2 shrink-0 font-mono text-[10px] text-text-muted">
                            PGA={m.PGA.toFixed(2)}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              {/* Suelo */}
              <div>
                <Label>Perfil de suelo (CCP-14 3.10.3.1)</Label>
                <div className="mt-1 grid grid-cols-5 gap-1.5">
                  {(["A","B","C","D","E"] as Ccp14SoilType[]).map((s) => (
                    <button
                      key={s}
                      type="button"
                      onClick={() => onSoilChange(s)}
                      style={soilType === s ? { borderColor: SOIL_COLORS[s], color: SOIL_COLORS[s], background: SOIL_COLORS[s] + "18" } : {}}
                      className={`rounded-md border py-2 text-sm font-bold transition-colors ${
                        soilType === s ? "border-current" : "border-border text-text-muted hover:text-text"
                      }`}
                    >
                      {s}
                    </button>
                  ))}
                </div>
                {soilTypes.find((st) => st.id === soilType) && (
                  <p className="mt-2 text-xs leading-relaxed text-text-muted">
                    {soilTypes.find((st) => st.id === soilType)?.descripcion}
                  </p>
                )}
              </div>

              {/* Categoria operacional */}
              <div>
                <Label>Clasificación operacional (3.10.5)</Label>
                <div className="mt-1 grid grid-cols-3 gap-1.5">
                  {(["critico","esencial","otro"] as Ccp14OperationalCategory[]).map((c) => {
                    const active = category === c;
                    const accent = CATEGORY_ACCENT[c];
                    return (
                      <button
                        key={c}
                        type="button"
                        onClick={() => onCategoryChange(c)}
                        style={active ? { borderColor: accent, color: accent, background: `${accent}18` } : {}}
                        className={`rounded-md border py-2 text-[11px] font-bold uppercase tracking-wider transition-colors ${
                          active ? "border-current" : "border-border text-text-muted hover:text-text"
                        }`}
                      >
                        {c}
                      </button>
                    );
                  })}
                </div>
                {categories.find((c) => c.id === category) && (
                  <p className="mt-2 text-xs leading-relaxed text-text-muted">
                    {categories.find((c) => c.id === category)?.descripcion}
                  </p>
                )}
                <p className="mt-1.5 text-[10px] leading-relaxed text-text-muted/80">
                  Nota: en CCP-14 la categoría operacional NO multiplica el espectro —
                  afecta solo el factor R de modificación de respuesta.
                </p>
              </div>

              <div className="border-t border-border pt-3">
                <Label htmlFor="ta-input">Período fundamental Tr (s)</Label>
                <Input
                  id="ta-input"
                  type="number"
                  step="0.01"
                  min="0.01"
                  placeholder="ej. 0.80"
                  value={taInput}
                  onChange={(e) => setTaInput(e.target.value)}
                />
                <p className="mt-1 text-[11px] text-text-muted">
                  Período del modo fundamental del puente — se entrega Csm(Tr) para diseño.
                </p>
              </div>
            </CardBody>
          </Card>

          {/* Parámetros */}
          {result && (
            <Card>
              <CardHeader className="flex flex-row items-center justify-between">
                <h2 className="text-sm font-semibold text-text">Parámetros CCP-14</h2>
                {zoneBadge && (
                  <span className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${zoneBadge.className}`}>
                    {zoneBadge.label}
                  </span>
                )}
              </CardHeader>
              <CardBody>
                <dl className="grid grid-cols-2 gap-x-4 gap-y-3 text-xs">
                  {[
                    { label: "PGA",              value: `${(result.params.PGA ?? 0).toFixed(3)} g`, hint: "Pico del terreno" },
                    { label: "Ss",               value: `${(result.params.Ss  ?? 0).toFixed(3)} g`, hint: "Sa(T=0.2s) en roca" },
                    { label: "S1",               value: `${(result.params.S1  ?? 0).toFixed(3)} g`, hint: "Sa(T=1.0s) en roca" },
                    { label: "Fpga",             value: (result.params.Fpga ?? 1).toFixed(3),        hint: "Factor sitio T=0" },
                    { label: "Fa",               value: (result.params.Fa   ?? 1).toFixed(3),        hint: "Factor sitio corto" },
                    { label: "Fv",               value: (result.params.Fv   ?? 1).toFixed(3),        hint: "Factor sitio largo" },
                    { label: "As = Fpga·PGA",    value: `${result.params.As.toFixed(4)} g`,          hint: "Intercepto espectro" },
                    { label: "SDs = Fa·Ss",      value: `${result.params.SDs.toFixed(4)} g`,         hint: "Meseta" },
                    { label: "SD1 = Fv·S1",      value: `${result.params.SD1.toFixed(4)} g`,         hint: "Sa en T=1s" },
                    { label: "T₀ = 0.2·Ts",      value: `${result.params.T0.toFixed(4)} s`,          hint: "Inicio meseta" },
                    { label: "Ts = SD1/SDs",     value: `${result.params.Ts.toFixed(4)} s`,          hint: "Fin meseta" },
                    { label: "Retorno",          value: `${result.params.periodo_retorno_anos ?? 1000} a`, hint: "CCP-14 Art. 3.10.1" },
                  ].map(({ label, value, hint }) => (
                    <div key={label}>
                      <dt className="font-mono text-[10px] text-text-muted">{hint}</dt>
                      <dd className="mt-0.5 font-mono font-semibold text-text">
                        <span className="mr-1 text-text-muted">{label} =</span>
                        {value}
                      </dd>
                    </div>
                  ))}
                </dl>
              </CardBody>
            </Card>
          )}

          {/* Factores R */}
          {rFactors && (
            <Card>
              <CardHeader>
                <button
                  type="button"
                  onClick={() => setShowRTable((s) => !s)}
                  className="flex w-full items-center justify-between text-left"
                >
                  <h2 className="text-sm font-semibold text-text">Factores R (3.10.7.1)</h2>
                  <span className="text-xs text-text-muted">{showRTable ? "−" : "+"}</span>
                </button>
                <p className="mt-0.5 text-[11px] text-text-muted">
                  Subestructuras — depende de la categoría operacional seleccionada.
                </p>
              </CardHeader>
              {showRTable && (
                <CardBody>
                  <table className="w-full text-left text-[11px]">
                    <thead className="font-mono text-[10px] uppercase tracking-wider text-text-muted">
                      <tr>
                        <th className="py-1.5 pr-2">Subestructura</th>
                        <th className="py-1.5 text-right">C</th>
                        <th className="py-1.5 text-right">E</th>
                        <th className="py-1.5 text-right">O</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rFactors.subestructuras.map((row) => {
                        const activeR = row[category];
                        return (
                          <tr key={row.id} className="border-t border-border">
                            <td className="py-1.5 pr-2 text-text">{row.nombre}</td>
                            {(["critico","esencial","otro"] as const).map((c) => (
                              <td
                                key={c}
                                className={`py-1.5 text-right font-mono font-bold ${
                                  c === category ? "text-accent" : "text-text-muted"
                                }`}
                                style={c === category ? { color: CATEGORY_ACCENT[c] } : {}}
                              >
                                {row[c].toFixed(1)}
                              </td>
                            ))}
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                  <p className="mt-2 text-[10px] text-text-muted">
                    C = Crítico · E = Esencial · O = Otros. Fila activa = <span className="font-semibold" style={{ color: CATEGORY_ACCENT[category] }}>R para {category}</span>.
                  </p>
                </CardBody>
              )}
            </Card>
          )}

          {/* Exportar */}
          {result && (
            <div className="flex gap-2">
              <Button className="flex-1 text-xs" onClick={() => exportCSV(result)}>
                Exportar CSV
              </Button>
              <Button className="flex-1 text-xs" onClick={handlePDF} disabled={exporting}>
                {exporting ? "Generando…" : "Exportar PDF"}
              </Button>
            </div>
          )}

          {error && <p className="rounded-md bg-danger/10 px-3 py-2 text-xs text-danger">{error}</p>}
        </div>

        {/* ── Panel derecho ── */}
        <div className="flex flex-col gap-5">
          {/* Nota del seed */}
          {stats && stats.total < 500 && (
            <div className="rounded-md border border-warning/30 bg-warning/5 px-4 py-3 text-xs text-text-muted">
              <p className="font-semibold text-warning">Catálogo CCP-14 en fase SEED ({stats.total} ciudades principales)</p>
              <p className="mt-1 leading-relaxed">
                La digitalización completa de los 3 mapas de zonificación (PGA, Ss, S1) para los 1117 municipios
                del DANE está en curso. Mientras tanto están disponibles las capitales de departamento y
                principales ciudades. Para sitios fuera del catálogo, usar el endpoint{" "}
                <code className="rounded bg-surface-2 px-1 py-0.5 font-mono text-[10px]">
                  POST /api/v1/seismic/ccp14/espectro/from-params
                </code>{" "}
                con (As, SDs, SD1) de un estudio particular.
              </p>
            </div>
          )}

          {/* Espectros */}
          <Card>
            <CardHeader>
              <div className="flex items-center justify-between">
                <div>
                  <h2 className="text-sm font-medium text-text">
                    {result && result.municipio
                      ? `Espectros — ${result.municipio.nombre}, Suelo ${result.params.soil_type}`
                      : "Espectros de respuesta CCP-14"}
                  </h2>
                  {result && (
                    <p className="mt-0.5 text-[11px] text-text-muted">
                      Categoría: <span className="font-semibold" style={{ color: CATEGORY_ACCENT[result.params.operational_category] }}>
                        {result.params.operational_category}
                      </span> · Retorno {result.params.periodo_retorno_anos ?? 1000} años · ξ = 5%
                    </p>
                  )}
                </div>
                {result && (
                  <div className="flex gap-1">
                    {(["Sa", "Sd", "Sv"] as SpecTab[]).map((tab) => (
                      <button
                        key={tab}
                        type="button"
                        onClick={() => setActiveTab(tab)}
                        className={`rounded-md px-3 py-1 text-xs font-semibold transition-colors ${
                          activeTab === tab ? "bg-accent text-white" : "text-text-muted hover:text-text"
                        }`}
                      >
                        {tab}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </CardHeader>
            <CardBody>
              {!result && !loading && (
                <div className="flex h-48 items-center justify-center text-sm text-text-muted">
                  Selecciona una ciudad en el buscador para ver el espectro CCP-14.
                </div>
              )}
              {loading && (
                <div className="flex h-48 items-center justify-center text-sm text-text-muted">
                  Calculando espectro CCP-14…
                </div>
              )}
              {result && chartParams && (
                <>
                  <div ref={chartsRef}>
                    <SpectrumChart
                      puntos={result.puntos}
                      params={chartParams}
                      spectralType={activeTab}
                      tAnalisis={taValid ? ta : null}
                    />
                  </div>

                  {taValid && saAtTa !== null && (
                    <div className="mt-4 rounded-md border border-border bg-surface-2 px-4 py-3">
                      <p className="text-xs font-semibold text-text">
                        Csm en Tr = {ta.toFixed(2)} s
                      </p>
                      <div className="mt-2 grid grid-cols-2 gap-4 text-xs">
                        <div>
                          <p className="font-mono text-[10px] text-text-muted">CCP-14 elástico (Csm)</p>
                          <p className="mt-0.5 font-mono font-bold" style={{ color: CATEGORY_ACCENT[result.params.operational_category] }}>
                            Csm = {saAtTa.toFixed(4)} g
                          </p>
                        </div>
                        <div>
                          <p className="font-mono text-[10px] text-text-muted">R recomendado (ver tabla)</p>
                          <p className="mt-0.5 font-mono font-bold text-text">
                            Csm / R · W
                          </p>
                        </div>
                      </div>
                      <p className="mt-2 border-t border-border pt-2 text-[11px] text-text-muted">
                        Fuerza sísmica = Csm × W / R, con R elegido según el tipo de subestructura
                        (Tabla 3.10.7.1-1) y la categoría operacional.
                      </p>
                    </div>
                  )}

                  <button
                    type="button"
                    onClick={() => setShowTable((s) => !s)}
                    className="mt-3 text-xs font-medium text-accent hover:underline"
                  >
                    {showTable ? "Ocultar tabla de valores" : "Ver tabla de valores"}
                  </button>

                  {showTable && (
                    <div className="mt-3 max-h-64 overflow-y-auto rounded-md border border-border">
                      <table className="w-full text-left text-xs">
                        <thead className="sticky top-0 bg-surface-2 font-mono uppercase tracking-wide text-text-muted">
                          <tr>
                            <th className="px-3 py-2">T (s)</th>
                            <th className="px-3 py-2">Sa (g)</th>
                            <th className="px-3 py-2">Sd (cm)</th>
                            <th className="px-3 py-2">Sv (cm/s)</th>
                          </tr>
                        </thead>
                        <tbody className="font-mono">
                          {result.puntos
                            .filter((_, i) => i % 3 === 0)
                            .map((p) => (
                              <tr key={p.T} className="border-t border-border">
                                <td className="px-3 py-1.5">{p.T.toFixed(3)}</td>
                                <td className="px-3 py-1.5">{p.Sa.toFixed(4)}</td>
                                <td className="px-3 py-1.5">{p.Sd.toFixed(3)}</td>
                                <td className="px-3 py-1.5">{p.Sv.toFixed(3)}</td>
                              </tr>
                            ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </>
              )}
            </CardBody>
          </Card>
        </div>
      </main>
    </div>
  );
}
