'use client'

import { useEffect, useRef, useState } from 'react'
import { useParams, useRouter } from 'next/navigation'
import { AppHeader } from '@/components/app-header'
import { useRequireAuth } from '@/lib/use-require-auth'
import {
  FFTResult,
  GMRecord,
  IntensityMeasures,
  TimeseriesData,
} from '@/lib/ground-motion-types'
import {
  computeFFT,
  computeIntensity,
  exportFullReport,
  getRecord,
  getTimeseries,
  triggerDownload,
} from '@/lib/ground-motion-api'
import TimeHistoryPanel from '@/components/ground-motion/TimeHistoryPanel'
import IntensityPanel from '@/components/ground-motion/IntensityPanel'
import FrequencyPanel from '@/components/ground-motion/FrequencyPanel'
import ProcessingPanel from '@/components/ground-motion/ProcessingPanel'
import SpectrumPanel from '@/components/ground-motion/SpectrumPanel'
import InelasticSpectrumPanel from '@/components/ground-motion/InelasticSpectrumPanel'

type Tab = 'overview' | 'timeseries' | 'processing' | 'frequency' | 'intensity' | 'spectrum' | 'inelastic'

const TABS: { id: Tab; label: string; icon: string }[] = [
  { id: 'overview',   label: 'Resumen',          icon: '◎' },
  { id: 'timeseries', label: 'Historia de Tiempo', icon: '≈' },
  { id: 'processing', label: 'Procesamiento',      icon: '⚙' },
  { id: 'frequency',  label: 'Frecuencia',          icon: '∫' },
  { id: 'intensity',  label: 'Intensidad',          icon: '⚡' },
  { id: 'spectrum',   label: 'Espectro',            icon: '📈' },
  { id: 'inelastic',  label: 'Inelástico',          icon: '⤴' },
]

// Tabs disponibles para registros sin señal AT2 (solo tabla CEER).
const FLATFILE_ONLY_TABS: Tab[] = ['overview']

export default function GroundMotionDetailPage() {
  useRequireAuth()
  const params = useParams()
  const id     = params.id as string

  const [record, setRecord]       = useState<GMRecord | null>(null)
  const [tab, setTab]             = useState<Tab>('overview')
  const [tsData, setTsData]       = useState<TimeseriesData | null>(null)
  const [imData, setImData]       = useState<IntensityMeasures | null>(null)
  const [fftData, setFftData]     = useState<FFTResult | null>(null)
  const [isLoading, setIsLoading] = useState<Record<string, boolean>>({})
  const [error, setError]         = useState<string | null>(null)
  const [plotlyReady, setPlotlyReady] = useState(
    typeof window !== 'undefined' && !!(window as unknown as { Plotly?: unknown }).Plotly
  )
  const [exporting, setExporting]   = useState(false)
  const [exportError, setExportError] = useState<string | null>(null)

  const handleFullReport = async () => {
    if (exporting) return
    setExporting(true); setExportError(null)
    try {
      const { blob, filename } = await exportFullReport(id)
      triggerDownload(blob, filename)
    } catch (e) {
      setExportError(e instanceof Error ? e.message : 'Error exportando reporte')
    }
    setExporting(false)
  }

  const G = 9.80665

  // ── Cargar Plotly desde CDN (inyección manual — el <Script beforeInteractive>
  // de next/script no dispara onLoad dentro de páginas cliente del App Router) ──

  useEffect(() => {
    if ((window as unknown as { Plotly?: unknown }).Plotly) { setPlotlyReady(true); return }
    const existing = document.querySelector('script[data-plotly-cdn]') as HTMLScriptElement | null
    if (existing) {
      existing.addEventListener('load', () => setPlotlyReady(true))
      return
    }
    const s = document.createElement('script')
    s.src = 'https://cdn.plot.ly/plotly-2.35.2.min.js'
    s.async = true
    s.setAttribute('data-plotly-cdn', '1')
    s.onload = () => setPlotlyReady(true)
    document.head.appendChild(s)
  }, [])

  // ── Cargar registro ───────────────────────────────────────────────────────

  useEffect(() => {
    getRecord(id).then(setRecord).catch(e => setError(e.message))
  }, [id])

  const isFlatfileOnly = Boolean(record?.metadata_json?.flatfile_only)
  const visibleTabs = isFlatfileOnly
    ? TABS.filter(t => FLATFILE_ONLY_TABS.includes(t.id))
    : TABS

  // ── Cargar datos por pestaña ──────────────────────────────────────────────

  useEffect(() => {
    if (!record || !plotlyReady || isFlatfileOnly) return

    if (tab === 'timeseries' && !tsData) loadTimeseries()
    if (tab === 'intensity'  && !imData) loadIntensity()
    if (tab === 'frequency'  && !fftData) loadFFT()
    // El espectro se carga por botón (lazy)
  }, [tab, record, plotlyReady, isFlatfileOnly])

  const setLoading = (key: string, v: boolean) =>
    setIsLoading(prev => ({ ...prev, [key]: v }))

  const loadTimeseries = async () => {
    setLoading('ts', true)
    try {
      const d = await getTimeseries(id)
      setTsData(d)
    } catch (e: unknown) { setError(e instanceof Error ? e.message : 'Error') }
    setLoading('ts', false)
  }

  const loadIntensity = async () => {
    setLoading('im', true)
    try {
      const d = await computeIntensity(id)
      setImData(d)
    } catch (e: unknown) { setError(e instanceof Error ? e.message : 'Error') }
    setLoading('im', false)
  }

  const loadFFT = async () => {
    setLoading('fft', true)
    try {
      const d = await computeFFT(id)
      setFftData(d)
    } catch (e: unknown) { setError(e instanceof Error ? e.message : 'Error') }
    setLoading('fft', false)
  }

  if (!record && !error) {
    return (
      <div className="flex flex-col h-screen">
        <AppHeader crumb="Análisis de Movimiento del Suelo" />
        <div className="flex-1 flex items-center justify-center text-[var(--muted)]">Cargando…</div>
      </div>
    )
  }

  if (error && !record) {
    return (
      <div className="flex flex-col h-screen">
        <AppHeader crumb="Análisis de Movimiento del Suelo" />
        <div className="flex-1 flex items-center justify-center text-red-400">{error}</div>
      </div>
    )
  }

  const pga_g_str = (tsData?.pga_ms2 ? (tsData.pga_ms2 / G).toFixed(4) + ' g' :
                     imData           ? imData.pga_g.toFixed(4) + ' g' : '—')

  return (
    <>
      <div className="flex flex-col h-screen">
        <AppHeader crumb="Análisis de Movimiento del Suelo" />

        <div className="flex flex-1 min-h-0">
          {/* ── Barra lateral ─────────────────────────────────────────────── */}
          <aside className="w-52 flex-shrink-0 border-r border-[var(--border)] flex flex-col bg-[var(--surface)]">
            {/* Info del registro */}
            <div className="px-4 py-4 border-b border-[var(--border)]">
              <p className="text-xs text-[var(--muted)] mb-0.5">Registro</p>
              <p className="text-sm font-semibold leading-tight truncate">{record!.name}</p>
              <p className="text-xs text-[var(--muted)] mt-1 truncate">
                {record!.source_file ?? 'Flatfile tabulado CEER'}
              </p>
            </div>

            {/* Estadísticas rápidas — para flatfile-only muestro las del CEER */}
            {isFlatfileOnly ? (() => {
              const md = record!.metadata_json ?? {}
              const fmt = (k: string, d: number, u: string) =>
                typeof md[k] === 'number' ? (md[k] as number).toFixed(d) + ' ' + u : '—'
              return (
                <div className="px-4 py-3 border-b border-[var(--border)] flex flex-col gap-1.5">
                  <SidebarStat label="PGA" value={fmt('ceer_pga_rotd50_g', 4, 'g')} accent />
                  <SidebarStat label="PGV"   value={fmt('ceer_pgv_cm_s',  2, 'cm/s')} />
                  <SidebarStat label="Arias" value={fmt('ceer_arias_m_s', 3, 'm/s')} />
                  <SidebarStat label="R_rup" value={fmt('ceer_rrup_km',   1, 'km')} />
                  <SidebarStat label="R_hyp" value={fmt('ceer_rhyp_km',   1, 'km')} />
                  <SidebarStat label="R_epi" value={fmt('ceer_repi_km',   1, 'km')} />
                  <SidebarStat label="Suelo" value={String(md.ceer_soil_class ?? md.soil_class ?? '—')} />
                </div>
              )
            })() : (
              <div className="px-4 py-3 border-b border-[var(--border)] flex flex-col gap-1.5">
                <SidebarStat label="Δt" value={record!.dt ? record!.dt.toFixed(5) + ' s' : '—'} />
                <SidebarStat label="Muestras" value={record!.n_samples?.toLocaleString() ?? '—'} />
                <SidebarStat label="Duración" value={record!.duration ? record!.duration.toFixed(2) + ' s' : '—'} />
                <SidebarStat label="fs" value={record!.dt ? (1 / record!.dt).toFixed(1) + ' Hz' : '—'} />
                <SidebarStat label="Nyquist" value={record!.dt ? (0.5 / record!.dt).toFixed(1) + ' Hz' : '—'} />
                <SidebarStat label="Unidad" value={record!.acc_unit_original ?? '—'} />
                {pga_g_str !== '—' && <SidebarStat label="PGA" value={pga_g_str} accent />}
              </div>
            )}

            {/* Descarga de reporte completo */}
            <div className="px-4 py-3 border-b border-[var(--border)]">
              <button
                onClick={handleFullReport}
                disabled={exporting}
                title="Excel con FFT, Welch PSD, Arias acumulada y espectros Sa/Sd/Sv en hojas separadas"
                className="w-full px-3 py-2 rounded-lg text-xs font-semibold
                           bg-[var(--accent)] text-white
                           disabled:opacity-50 disabled:cursor-wait
                           hover:opacity-90 transition-opacity shadow-sm
                           flex items-center justify-center gap-2"
              >
                <span className="text-sm">⤓</span>
                {exporting ? 'Generando Excel…' : 'Descargar reporte completo'}
              </button>
              {exportError && (
                <p className="text-[11px] text-red-500 mt-2 leading-tight">{exportError}</p>
              )}
            </div>

            {/* Navegación */}
            <nav className="flex-1 px-2 py-2">
              {TABS.map(t => {
                const disabled = isFlatfileOnly && !FLATFILE_ONLY_TABS.includes(t.id)
                return (
                  <button
                    key={t.id}
                    onClick={() => !disabled && setTab(t.id)}
                    disabled={disabled}
                    title={disabled
                      ? 'Solo tabla CEER — señal de tiempo AT2 no disponible aún'
                      : undefined}
                    className={`w-full flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm mb-0.5 transition-colors text-left
                      ${disabled
                        ? 'text-[var(--muted)]/40 cursor-not-allowed'
                        : tab === t.id
                        ? 'bg-[var(--accent)]/10 text-[var(--accent)] font-medium'
                        : 'text-[var(--muted)] hover:text-[var(--foreground)] hover:bg-[var(--surface-alt)]'}`}
                  >
                    <span className="text-base w-5 text-center">{t.icon}</span>
                    {t.label}
                  </button>
                )
              })}
            </nav>

            {/* Metadatos */}
            {Object.keys(record!.metadata_json || {}).length > 0 && (
              <div className="px-4 py-3 border-t border-[var(--border)]">
                <p className="text-xs text-[var(--muted)] font-medium mb-2">Metadatos</p>
                {Object.entries(record!.metadata_json || {})
                  .filter(([, v]) => v)
                  .map(([k, v]) => (
                    <div key={k} className="flex gap-1 text-xs mb-1">
                      <span className="text-[var(--muted)] capitalize flex-shrink-0">{k}:</span>
                      <span className="truncate">{String(v)}</span>
                    </div>
                  ))}
              </div>
            )}
          </aside>

          {/* ── Contenido principal ───────────────────────────────────────── */}
          <main className="flex-1 overflow-y-auto px-6 py-6">

            {/* ── Resumen ────────────────────────────────────────────────── */}
            {tab === 'overview' && (
              <div className="flex flex-col gap-6 max-w-3xl">
                <div>
                  <div className="flex items-center gap-3 flex-wrap">
                    <h2 className="text-xl font-bold">{record!.name}</h2>
                    {isFlatfileOnly && (
                      <span className="text-[10px] font-mono font-bold px-2 py-1 rounded border uppercase tracking-wider
                                       border-cyan-400/40 bg-cyan-400/10 text-cyan-300">
                        CEER · RotD50
                      </span>
                    )}
                  </div>
                  <p className="text-sm text-[var(--muted)] mt-1">
                    {record!.source_file ?? 'Flatfile tabulado CEER — sin señal de tiempo'}
                  </p>
                </div>

                {isFlatfileOnly && (
                  <div className="pl-glass rounded-xl border-l-2 border-l-cyan-400/60 border border-[var(--panel-muted)]/40 px-4 py-3 text-xs text-[var(--text-muted)] leading-relaxed">
                    Flatfile CEER v1.0 del Sismo San José del Palmar (10-ago-2026). Sa_RotD50 + IMs tabulados;
                    el AT2 por componente (EW/NS) no está publicado aún en el repositorio ArtetaResearchGroup.
                  </div>
                )}

                {isFlatfileOnly && <FlatfileCEERPanel record={record!} plotlyReady={plotlyReady} />}

                {/* KPIs rápidos — solo registros con señal */}
                {!isFlatfileOnly && <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                  {[
                    { label: 'Muestras',  value: record!.n_samples?.toLocaleString() ?? '—', unit: 'pts' },
                    { label: 'Δt',        value: record!.dt?.toFixed(5) ?? '—',              unit: 's'   },
                    { label: 'Duración',  value: record!.duration?.toFixed(3) ?? '—',        unit: 's'   },
                    { label: 'Nyquist',   value: record!.dt ? (0.5 / record!.dt).toFixed(1) : '—', unit: 'Hz' },
                  ].map(k => (
                    <div key={k.label} className="bg-[var(--surface-alt)] rounded-xl px-4 py-3">
                      <div className="text-xs text-[var(--muted)]">{k.label}</div>
                      <div className="text-xl font-bold font-mono mt-1">{k.value}</div>
                      <div className="text-xs text-[var(--muted)]">{k.unit}</div>
                    </div>
                  ))}
                </div>}

                {/* Guía de flujo — solo registros con señal */}
                {!isFlatfileOnly && <div className="bg-[var(--surface-alt)] rounded-xl p-5">
                  <p className="text-sm font-semibold mb-3">Flujo de trabajo sugerido</p>
                  <ol className="flex flex-col gap-2">
                    {[
                      { tab: 'timeseries', label: 'Revisar historia de tiempo (a, v, d)' },
                      { tab: 'processing', label: 'Aplicar corrección de línea base y/o filtrado' },
                      { tab: 'frequency',  label: 'Analizar contenido frecuencial (FFT)' },
                      { tab: 'intensity',  label: 'Calcular medidas de intensidad (PGA, Arias, CAV, D5-95)' },
                      { tab: 'spectrum',   label: 'Calcular espectro de respuesta elástico (Newmark-β)' },
                      { tab: 'inelastic',  label: 'Calcular espectros inelásticos — ductilidad constante (EPP)' },
                    ].map((step, i) => (
                      <li key={i}
                        onClick={() => setTab(step.tab as Tab)}
                        className="flex items-center gap-3 cursor-pointer hover:text-[var(--accent)] transition-colors group">
                        <span className="w-6 h-6 rounded-full bg-[var(--surface)] flex items-center justify-center text-xs font-bold flex-shrink-0
                                         group-hover:bg-[var(--accent)] group-hover:text-white transition-colors">
                          {i + 1}
                        </span>
                        <span className="text-sm">{step.label}</span>
                      </li>
                    ))}
                  </ol>
                </div>}

                {/* Info del registro */}
                <div className="text-xs text-[var(--muted)] grid grid-cols-2 gap-2">
                  <div>Creado: {new Date(record!.created_at).toLocaleDateString('es-CO')}</div>
                  <div>ID: <span className="font-mono">{record!.id.slice(0, 8)}…</span></div>
                </div>
              </div>
            )}

            {/* ── Historia de Tiempo ─────────────────────────────────────── */}
            {tab === 'timeseries' && (
              <div>
                <h2 className="text-lg font-semibold mb-4">Historia de Tiempo</h2>
                {isLoading.ts ? (
                  <Loading text="Calculando velocidad y desplazamiento…" />
                ) : tsData ? (
                  <TimeHistoryPanel data={tsData} accUnit={record!.acc_unit_original ?? 'g'} />
                ) : (
                  <button onClick={loadTimeseries}
                    className="px-6 py-2.5 bg-[var(--accent)] text-white rounded-xl text-sm font-medium hover:opacity-90">
                    Cargar Historia de Tiempo
                  </button>
                )}
              </div>
            )}

            {/* ── Procesamiento ──────────────────────────────────────────── */}
            {tab === 'processing' && (
              <div>
                <h2 className="text-lg font-semibold mb-4">Procesamiento de Señal</h2>
                <ProcessingPanel
                  recordId={id}
                  component=""
                  onProcessed={(res) => {
                    // Actualizar historia de tiempo tras procesamiento
                    if (tsData) {
                      setTsData(prev => prev ? {
                        ...prev,
                        a_ms2: res.a_ms2,
                        v_ms:  res.v_ms,
                        d_m:   res.d_m,
                        pga_ms2: Math.max(...res.a_ms2.map(Math.abs)),
                      } : null)
                    }
                  }}
                />
              </div>
            )}

            {/* ── Frecuencia ─────────────────────────────────────────────── */}
            {tab === 'frequency' && (
              <div>
                <h2 className="text-lg font-semibold mb-4">Análisis Frecuencial</h2>
                {isLoading.fft ? (
                  <Loading text="Calculando FFT…" />
                ) : fftData ? (
                  <FrequencyPanel data={fftData} />
                ) : (
                  <button onClick={loadFFT}
                    className="px-6 py-2.5 bg-[var(--accent)] text-white rounded-xl text-sm font-medium hover:opacity-90">
                    Calcular FFT
                  </button>
                )}
              </div>
            )}

            {/* ── Intensidad ─────────────────────────────────────────────── */}
            {tab === 'intensity' && (
              <div>
                <h2 className="text-lg font-semibold mb-4">Medidas de Intensidad</h2>
                {isLoading.im ? (
                  <Loading text="Calculando medidas de intensidad…" />
                ) : imData ? (
                  <IntensityPanel data={imData} />
                ) : (
                  <button onClick={loadIntensity}
                    className="px-6 py-2.5 bg-[var(--accent)] text-white rounded-xl text-sm font-medium hover:opacity-90">
                    Calcular Medidas de Intensidad
                  </button>
                )}
              </div>
            )}

            {/* ── Espectro ───────────────────────────────────────────────── */}
            {tab === 'spectrum' && (
              <div>
                <h2 className="text-lg font-semibold mb-4">Espectro de Respuesta Elástico</h2>
                {plotlyReady && <SpectrumPanel recordId={id} component="" dt={record!.dt ?? undefined} />}
              </div>
            )}

            {/* ── Inelástico ─────────────────────────────────────────────── */}
            {tab === 'inelastic' && (
              <div>
                <h2 className="text-lg font-semibold mb-1">Espectros de Respuesta Inelástica</h2>
                <p className="text-xs text-[var(--muted)] mb-4">
                  Espectros de ductilidad constante — SDOF EPP, Newmark-β — μ = 1.5, 2, 3, 4, 6
                </p>
                {plotlyReady && <InelasticSpectrumPanel recordId={id} component="" dt={record!.dt ?? undefined} />}
              </div>
            )}
          </main>
        </div>
      </div>
    </>
  )
}

function FlatfileCEERPanel({ record, plotlyReady }: { record: GMRecord; plotlyReady: boolean }) {
  const md = record.metadata_json ?? {}
  const sa = (md.ceer_sa_rotd50 as number[][] | undefined) ?? []
  const plotRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!plotlyReady || !plotRef.current || sa.length === 0) return
    const Plotly = (window as unknown as { Plotly: { newPlot: (...a: unknown[]) => unknown } }).Plotly
    // Colores derivados del tema (CSS vars) — Plotly necesita color literal.
    const styles = getComputedStyle(document.documentElement)
    const textMuted = (styles.getPropertyValue('--text-muted') || '#94a3b8').trim()
    const borderCol = (styles.getPropertyValue('--border')     || '#cbd5e133').trim()
    const CYAN = '#22d3ee'   // mismo cyan de los Chips/sel. del listado
    Plotly.newPlot(
      plotRef.current,
      [{
        x: sa.map(p => p[0]),
        y: sa.map(p => p[1]),
        type: 'scatter',
        mode: 'lines+markers',
        line: { color: CYAN, width: 2.5, shape: 'spline' },
        marker: { color: CYAN, size: 6, line: { color: '#0e7490', width: 1 } },
        fill: 'tozeroy',
        fillcolor: 'rgba(34,211,238,0.08)',
        name: 'Sa_RotD50 (CEER)',
        hovertemplate: 'T = %{x:.3f} s<br>Sa = %{y:.4f} g<extra></extra>',
      }],
      {
        xaxis: {
          title: { text: 'Periodo T [s]', font: { size: 12, color: textMuted } },
          type:  'log',
          range: [Math.log10(0.02), 1.1],
          gridcolor: borderCol,
          zerolinecolor: borderCol,
          tickfont: { color: textMuted, size: 11 },
        },
        yaxis: {
          title: { text: 'Sa_RotD50 [g]', font: { size: 12, color: textMuted } },
          gridcolor: borderCol,
          zerolinecolor: borderCol,
          tickfont: { color: textMuted, size: 11 },
        },
        margin: { l: 60, r: 20, t: 10, b: 50 },
        paper_bgcolor: 'rgba(0,0,0,0)',
        plot_bgcolor:  'rgba(0,0,0,0)',
        font: { color: textMuted, size: 11, family: 'ui-monospace, SFMono-Regular, monospace' },
        showlegend: false,
      },
      { displayModeBar: false, responsive: true },
    )
  }, [plotlyReady, sa])

  const kpis = [
    { label: 'PGA_RotD50', value: md.ceer_pga_rotd50_g as number | undefined, fmt: (v: number) => v.toFixed(4), unit: 'g' },
    { label: 'PGV',        value: md.ceer_pgv_cm_s    as number | undefined, fmt: (v: number) => v.toFixed(2), unit: 'cm/s' },
    { label: 'Arias',      value: md.ceer_arias_m_s   as number | undefined, fmt: (v: number) => v.toFixed(4), unit: 'm/s' },
    { label: 'R_rup',      value: md.ceer_rrup_km     as number | undefined, fmt: (v: number) => v.toFixed(1), unit: 'km' },
    { label: 'R_hyp',      value: md.ceer_rhyp_km     as number | undefined, fmt: (v: number) => v.toFixed(1), unit: 'km' },
    { label: 'R_epi',      value: md.ceer_repi_km     as number | undefined, fmt: (v: number) => v.toFixed(1), unit: 'km' },
  ]
  return (
    <div className="flex flex-col gap-4">
      <div className="grid grid-cols-2 md:grid-cols-3 gap-3">
        {kpis.map(k => (
          <div key={k.label}
            className="pl-glass rounded-xl px-4 py-3 border border-[var(--panel-muted)]/40">
            <div className="text-xs text-[var(--text-muted)] uppercase tracking-wider font-semibold">{k.label}</div>
            <div className="text-xl font-bold font-mono mt-1 text-[var(--text)]">
              {typeof k.value === 'number' ? k.fmt(k.value) : '—'}
            </div>
            <div className="text-xs text-[var(--text-muted)] font-mono">{k.unit}</div>
          </div>
        ))}
      </div>

      {sa.length > 0 && (
        <div className="pl-glass rounded-xl p-4 border border-[var(--panel-muted)]/40">
          <div className="flex items-baseline justify-between mb-3">
            <p className="text-sm font-semibold text-[var(--text)]">Espectro Sa_RotD50 tabulado</p>
            <span className="text-[10px] font-mono text-[var(--text-muted)] uppercase tracking-wider">
              CEER · {sa.length} periodos
            </span>
          </div>
          <div ref={plotRef} style={{ width: '100%', height: 320 }} />
          <details className="mt-3">
            <summary className="text-xs text-[var(--text-muted)] cursor-pointer hover:text-[var(--text)] font-mono">
              Ver tabla ({sa.length} periodos)
            </summary>
            <table className="mt-2 text-xs font-mono w-full">
              <thead>
                <tr className="text-[var(--text-muted)] border-b border-[var(--border)] uppercase tracking-wider">
                  <th className="py-1 text-left font-semibold">T [s]</th>
                  <th className="py-1 text-right font-semibold">Sa_RotD50 [g]</th>
                </tr>
              </thead>
              <tbody>
                {sa.map(([T, saVal]) => (
                  <tr key={T} className="border-b border-[var(--border)]/40">
                    <td className="py-0.5 text-[var(--text)]">{T.toFixed(3)}</td>
                    <td className="py-0.5 text-right text-[var(--text)]">{saVal.toFixed(6)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        </div>
      )}
    </div>
  )
}

function SidebarStat({ label, value, accent }: { label: string; value: string; accent?: boolean }) {
  return (
    <div className="flex items-center justify-between">
      <span className="text-xs text-[var(--muted)]">{label}</span>
      <span className={`text-xs font-mono font-semibold ${accent ? 'text-[var(--accent)]' : ''}`}>{value}</span>
    </div>
  )
}

function Loading({ text }: { text: string }) {
  return (
    <div className="flex flex-col items-center justify-center py-12 text-[var(--muted)]">
      <div className="w-8 h-8 border-2 border-[var(--accent)] border-t-transparent rounded-full animate-spin mb-3" />
      <p className="text-sm">{text}</p>
    </div>
  )
}
