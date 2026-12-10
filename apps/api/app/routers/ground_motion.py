"""Router para el módulo Ground Motion Analysis — Análisis de Acelerogramas.

Endpoints:
  POST /api/v1/ground-motion/detect          Detectar estructura del archivo (sin auth)
  POST /api/v1/ground-motion/records         Crear registro (importar)
  GET  /api/v1/ground-motion/records         Listar registros del usuario
  GET  /api/v1/ground-motion/records/{id}    Obtener registro + datos
  DELETE /api/v1/ground-motion/records/{id}  Eliminar registro
  GET  /api/v1/ground-motion/records/{id}/timeseries    Historia de tiempo
  POST /api/v1/ground-motion/records/{id}/process       Procesar señal (baseline/filter)
  POST /api/v1/ground-motion/records/{id}/intensity     Calcular IMs (sync)
  POST /api/v1/ground-motion/records/{id}/fft           FFT (sync)
  POST /api/v1/ground-motion/records/{id}/spectrum      Espectro de respuesta (sync/async)
  GET  /api/v1/ground-motion/jobs/{job_id}              Estado de job
  GET  /api/v1/ground-motion/jobs/{job_id}/result       Resultado de job
"""

from __future__ import annotations

import io
import json
import os
import re
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.config import settings
from app.db import get_db
from app.models import GMJob, GMJobStatus, GroundMotionRecord, User

from app.engine.ground_motion.io.batch_export import (
    ExportItem, SignalTable, build_txt, build_xlsx,
)
from app.engine.ground_motion.io.detector import detect_structure
from app.engine.ground_motion.io.parser import (
    ColumnMapping,
    build_record,
    load_record_auto,
    record_from_storage_dict,
    record_to_storage_dict,
    save_record_binary,
)
from app.engine.ground_motion.io.miniseed import apply_calibration
from app.engine.ground_motion.processing.downsample import lttb_indices
from app.engine.ground_motion.processing.integration import compute_all, compute_all_corrected
from app.engine.ground_motion.processing.baseline import (
    apply_baseline_correction,
    baseline_correction_report,
)
from app.engine.ground_motion.processing.filtering import butterworth_filter, filter_report
from app.engine.ground_motion.analysis.intensity import compute_all_intensity_measures
from app.engine.ground_motion.analysis.frequency import compute_fft, compute_psd_welch
from app.engine.ground_motion.analysis.spectra import (
    response_spectrum,
    response_spectrum_multi_xi,
    rotd_spectrum,
    default_period_array,
    spectrum_at_period,
)
from app.engine.ground_motion.analysis.inelastic_spectra import inelastic_spectrum_multi_mu

import numpy as np

router = APIRouter(prefix="/api/v1/ground-motion", tags=["ground-motion"])


# ── Directorio de datos ───────────────────────────────────────────────────────

def _gm_dir(record_id: str) -> str:
    base = os.path.join(settings.base_data_dir, "ground_motion", record_id)
    os.makedirs(base, exist_ok=True)
    return base


def _load_record_data(record: GroundMotionRecord):
    """Carga el registro desde disco.

    Soporta tres orígenes:
      1. Formato interno v1/v2 (JSON o binario) via `raw_data_path`.
      2. Archivos .AT2 formato CEER (campañas locales, p.ej. Colombia
         10-ago-2026): `raw_data_path` queda None, el seed solo apunta
         a `source_file`; aquí los parseamos on-the-fly.
      3. Flatfile-only (CEER v1.0 con Sa_RotD50 tabulado pero sin AT2
         subido todavía): no hay señal de tiempo, no se puede procesar.
    """
    md = record.metadata_json or {}
    if md.get("flatfile_only"):
        raise HTTPException(
            409,
            "Este registro solo tiene espectro tabulado CEER (Sa_RotD50, PGA, "
            "PGV, Arias, Rrup, Soil_Class) — el repositorio ArtetaResearchGroup "
            "aún no publica la señal de tiempo AT2 para esta estación.",
        )

    # Camino normal (registros importados por el usuario)
    if record.raw_data_path and os.path.exists(record.raw_data_path):
        return load_record_auto(record.raw_data_path)

    # Camino alterno: .AT2 CEER (catálogo local) — parseo lazy
    if (
        record.source_file
        and os.path.exists(record.source_file)
        and (md.get("source_format") == "CEER" or record.source_file.lower().endswith(".at2"))
    ):
        return _build_gmrecord_from_at2(record)

    raise HTTPException(404, "Datos del registro no encontrados en disco.")


def _build_gmrecord_from_at2(record: GroundMotionRecord):
    """Construye un GroundMotionRecord en memoria desde un .AT2 CEER.

    Usado para registros del catálogo local donde `raw_data_path` es None y
    solo tenemos el `.AT2` en disco. El objeto resultante es compatible con
    todo el resto del pipeline (get_acceleration_channel, effective_values_si,
    integración, FFT, intensidad, espectros).
    """
    import numpy as np
    from app.engine.building.at2_parser import parse_at2_ceer
    from app.engine.ground_motion.record import (
        GroundMotionRecord as GMRecord, SignalChannel,
    )

    dt, ag_g = parse_at2_ceer(record.source_file)
    n = int(len(ag_g))
    md = record.metadata_json or {}
    component = (md.get("component") or "H1").upper()

    # Convertir g → m/s²  (SI);  raw_values queda en g.
    a_si = (ag_g * 9.80665).astype(np.float64)

    ch = SignalChannel(
        name=f"ACC_{component}",
        quantity="acceleration",
        component=component,
        original_unit="g",
        si_unit="m/s²",
        raw_values=ag_g.astype(np.float64),
        values_si=a_si,
    )
    gm = GMRecord(
        id=record.id,
        name=record.name,
        source_file=record.source_file,
        source_format="at2_ceer",
        dt=float(dt),
        n_samples=n,
        duration=float((n - 1) * dt) if n > 1 else 0.0,
        fs=float(1.0 / dt) if dt > 0 else 0.0,
        nyquist=float(0.5 / dt) if dt > 0 else 0.0,
        time=np.arange(n, dtype=np.float64) * dt,
        channels=[ch],
        metadata={
            "event":     md.get("event_name"),
            "station":   md.get("station"),
            "component": component,
            "soil_type": md.get("soil_class"),
            "region":    md.get("region"),
            "campaign":  md.get("campaign"),
            "source":    "CEER .AT2",
        },
    )
    return gm


def _save_record_data(record_db: GroundMotionRecord, gm_rec) -> str:
    """Serializa el registro en formato binario (record_meta.json + arrays/*.npy)."""
    gm_rec.id = record_db.id
    return save_record_binary(gm_rec, _gm_dir(record_db.id))


# ── Esquemas Pydantic ─────────────────────────────────────────────────────────

class ColumnMappingIn(BaseModel):
    col_index: int
    quantity: str       # 'acceleration' | 'time' | 'velocity' | 'displacement' | 'ignore'
    unit: str           # 'g', 'm/s²', 's', 'cm/s', etc.
    component: str = ""
    name: str = ""


class CalibrationSpec(BaseModel):
    """Calibración opcional de counts crudos a m/s² físicos (solo miniSEED).

    Dos modos mutuamente excluyentes:
      - 'sensitivity':   requiere sensitivity_counts_per_g (~500 000 para redes SGC)
      - 'pga_reference': requiere pga_reference_ms2 (normaliza para que |a|_max
                         coincida con ese valor tras remover DC)

    Si el request no incluye este bloque, los canales se guardan tal como
    vienen — típicamente en 'counts' para miniSEED — y se pueden calibrar
    después vía POST /records/{id}/recalibrate.
    """
    mode: str = Field(..., description="'sensitivity' | 'pga_reference'")
    sensitivity_counts_per_g: float | None = None
    pga_reference_ms2: float | None = None
    component: str = Field("", description="Componente específico a calibrar (vacío = todos)")


class CreateRecordRequest(BaseModel):
    name: str = Field("", description="Nombre del registro")
    column_mappings: list[ColumnMappingIn]
    dt: float | None = Field(None, description="Δt en segundos (requerido si no hay columna de tiempo)")
    metadata: dict = Field(default_factory=dict)
    flatten: bool = Field(
        False,
        description=(
            "True si el archivo es UNA sola serie de tiempo repartida en varias "
            "columnas por línea (formato PEER/NGA — ver detect().wrapped_series_hint). "
            "Las columnas mapeadas se concatenan fila-mayor en un único canal."
        ),
    )
    calibration: CalibrationSpec | None = Field(
        None,
        description="Calibración opcional counts→m/s² para archivos miniSEED (ver CalibrationSpec).",
    )


class RecordOut(BaseModel):
    id: str
    name: str
    source_file: str | None
    owner_id: str | None = None
    is_owner: bool = False
    dt: float | None
    n_samples: int | None
    duration: float | None
    acc_unit_original: str | None
    metadata_json: dict | None
    created_at: str
    updated_at: str | None = None


class ProcessRequest(BaseModel):
    operation: str      # 'baseline' | 'filter'
    component: str = ""
    # Baseline params
    baseline_method: str = "linear"   # 'mean' | 'linear' | 'polynomial'
    polynomial_order: int = 2
    # Filter params
    filter_type: str = "bandpass"      # 'lowpass' | 'highpass' | 'bandpass' | 'bandstop'
    fc_low: float | None = None
    fc_high: float | None = None
    filter_order: int = 4
    # Integration options
    correct_after_integrate: bool = True


class SpectrumRequest(BaseModel):
    component: str = ""
    xi: float = 0.05
    xi_list: list[float] = Field(default_factory=lambda: [0.02, 0.05, 0.10])
    T_min: float = 0.01
    T_max: float = 4.0
    n_points: int = 150
    multi_xi: bool = False


class SpectrumAtPeriodRequest(BaseModel):
    component: str = ""
    T: float
    xi: float = 0.05


class RotDRequest(BaseModel):
    """Par horizontal para espectros RotD50/RotD100 (Boore 2010).

    Recibe los IDs de dos registros con componentes horizontales ortogonales
    (típicamente NS y EW) de la misma estación y mismo dt.
    """
    id_h1: str
    id_h2: str
    xi: float = 0.05
    T_min: float = 0.01
    T_max: float = 4.0
    n_points: int = 150
    n_angles: int = 180
    percentiles: list[float] = Field(default_factory=lambda: [50.0, 100.0])


# ── Endpoint: detectar estructura del archivo ─────────────────────────────────

@router.post("/detect")
async def detect_file_structure(file: UploadFile = File(...)) -> dict:
    """Detecta la estructura matemática del archivo sin crear ningún registro.

    Retorna columnas, filas, tipo de separador, metadata del encabezado
    y heurísticas por columna. No requiere autenticación.
    """
    content = await file.read()
    try:
        result = detect_structure(file.filename or "unknown.txt", content)
    except Exception as exc:
        raise HTTPException(400, f"Error analizando el archivo: {exc}")

    return {
        "filename":        result.filename,
        "file_format":     result.file_format,
        "n_rows":          result.n_rows,
        "n_cols":          result.n_cols,
        "has_header":      result.has_header,
        "delimiter":       result.delimiter,
        "header_metadata": result.header_metadata,
        "n_skipped_rows":  result.n_skipped_rows,
        "warnings":        result.warnings,
        "preview_rows":    result.preview_rows,
        "wrapped_series_hint": result.wrapped_series_hint,
        "columns": [
            {
                "index":                    c.index,
                "header":                   c.header,
                "n_valid":                  c.n_valid,
                "n_nan":                    c.n_nan,
                "min_val":                  c.min_val,
                "max_val":                  c.max_val,
                "mean_val":                 c.mean_val,
                "is_monotonic_increasing":  c.is_monotonic_increasing,
                "is_oscillatory":           c.is_oscillatory,
                "delta_stats":              c.delta_stats,
                "preview":                  c.preview,
                "suggested_role":           c.suggested_role,
                "confidence":               c.confidence,
            }
            for c in result.columns
        ],
    }


# ── Endpoint: crear registro (importar) ──────────────────────────────────────

@router.post("/records", response_model=RecordOut)
async def create_record(
    file: UploadFile = File(...),
    config: str = Form(...),   # JSON string de CreateRecordRequest
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Importa un archivo de acelerograma y crea un GroundMotionRecord."""
    # Parsear config
    try:
        req = CreateRecordRequest.model_validate_json(config)
    except Exception as exc:
        raise HTTPException(422, f"Config inválida: {exc}")

    content = await file.read()
    filename = file.filename or "record.txt"

    # Convertir mapeos
    mappings = [
        ColumnMapping(
            col_index=m.col_index,
            quantity=m.quantity,
            unit=m.unit,
            component=m.component,
            name=m.name,
        )
        for m in req.column_mappings
    ]

    # Construir record científico
    try:
        gm_rec = build_record(
            filename=filename,
            content=content,
            column_mappings=mappings,
            dt=req.dt,
            record_name=req.name or Path(filename).stem,
            metadata=req.metadata,
            flatten=req.flatten,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except Exception as exc:
        raise HTTPException(500, f"Error importando el registro: {exc}\n{traceback.format_exc()}")

    # Calibración opcional inline (típico para miniSEED counts → m/s²)
    if req.calibration is not None:
        try:
            apply_calibration(
                gm_rec,
                mode=req.calibration.mode,
                sensitivity_counts_per_g=req.calibration.sensitivity_counts_per_g,
                pga_reference_ms2=req.calibration.pga_reference_ms2,
                component=req.calibration.component,
            )
        except ValueError as exc:
            raise HTTPException(422, f"Calibración inválida: {exc}")
    else:
        # Auto-calibración por defecto para canales en counts sin calibración
        # explícita: sensibilidad típica de dataloggers 24-bit de acelerógrafos
        # fuerte-movimiento (verificado contra dataset MADOS: 501k–510k counts/g).
        # El usuario puede recalibrar después via /records/{id}/recalibrate con
        # el valor exacto del datasheet.
        _needs_autocal = any(
            ch.quantity == "acceleration" and ch.original_unit == "counts"
            for ch in gm_rec.channels
        )
        if _needs_autocal:
            _DEFAULT_SENSITIVITY = 500_000.0
            apply_calibration(
                gm_rec,
                mode="sensitivity",
                sensitivity_counts_per_g=_DEFAULT_SENSITIVITY,
            )
            gm_rec.metadata.setdefault("calibration_note",
                f"Auto-calibrado con sensibilidad default {_DEFAULT_SENSITIVITY:.0f} counts/g. "
                f"Usa /recalibrate para ajustar con la sensibilidad exacta del sensor."
            )

    # Crear registro en BD
    acc_ch = gm_rec.get_acceleration_channel()
    record_db = GroundMotionRecord(
        owner_id=current_user.id,
        name=gm_rec.name,
        source_file=filename,
        dt=gm_rec.dt,
        n_samples=gm_rec.n_samples,
        duration=gm_rec.duration,
        acc_unit_original=acc_ch.original_unit if acc_ch else None,
        metadata_json=gm_rec.metadata,
    )
    db.add(record_db)
    db.flush()   # obtener ID

    # Guardar JSON en disco
    path = _save_record_data(record_db, gm_rec)
    record_db.raw_data_path = path
    db.commit()
    db.refresh(record_db)

    return _record_to_out(record_db, current_user.id)


# ── Endpoint: listar registros ────────────────────────────────────────────────

@router.get("/records", response_model=list[RecordOut])
def list_records(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),  # noqa: ARG001 — auth gate
) -> list:
    # Catalogo compartido: todos los usuarios autenticados ven todos los registros.
    # La propiedad de un registro solo importa para operaciones de escritura
    # (delete / process) — ver _assert_owner_or_403.
    records = (
        db.query(GroundMotionRecord)
        .order_by(GroundMotionRecord.created_at.desc())
        .all()
    )
    return [_record_to_out(r, current_user.id) for r in records]


# ── Endpoint: obtener registro ────────────────────────────────────────────────

@router.get("/records/{record_id}")
def get_record(
    record_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    record_db = _get_record_or_404(record_id, current_user.id, db)
    out = _record_to_out(record_db, current_user.id)
    # Jobs del registro: solo los del usuario actual (los jobs son por-usuario).
    jobs = [_job_to_out(j) for j in record_db.jobs if j.owner_id == current_user.id]
    out["jobs"] = jobs
    return out


# ── Endpoint: eliminar registro ───────────────────────────────────────────────

@router.delete("/records/{record_id}", status_code=204)
def delete_record(
    record_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    record_db = _get_record_or_404(record_id, current_user.id, db)
    _assert_owner_or_403(record_db, current_user.id)
    # Eliminar archivos del disco
    gm_dir = os.path.join(settings.base_data_dir, "ground_motion", record_id)
    import shutil
    if os.path.isdir(gm_dir):
        shutil.rmtree(gm_dir, ignore_errors=True)
    db.delete(record_db)
    db.commit()


# ── Endpoint: historia de tiempo ──────────────────────────────────────────────

@router.get("/records/{record_id}/timeseries")
def get_timeseries(
    record_id: str,
    component: str = "",
    max_points: int = 20000,
    full: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Retorna la historia de tiempo (a, v, d) con integración numérica.

    Query params:
      component:  H1|H2|V|NS|EW|X|Y|Z (vacío → primer canal de aceleración).
      max_points: máximo de puntos a devolver en las series para el gráfico
                  (default 20 000). Si n_samples <= max_points o full=true,
                  se devuelve la señal completa.
      full:       true → ignora max_points y devuelve la señal cruda (útil
                  para exportar o análisis del cliente; puede ser MUY grande).

    Los valores agregados (PGA, PGV, PGD, t_pga) SIEMPRE se calculan sobre
    la señal completa — el downsampling es únicamente para visualización.
    """
    record_db = _get_record_or_404(record_id, current_user.id, db)
    gm_rec    = _load_record_data(record_db)

    acc_ch = gm_rec.get_acceleration_channel(component)
    if acc_ch is None:
        raise HTTPException(404, "No se encontró canal de aceleración para el componente indicado.")

    # Trabajar con arrays directos (sin roundtrip a listas Python)
    a_full     = acc_ch.effective_values_si()
    a_raw_full = acc_ch.raw_values
    dt         = record_db.dt or gm_rec.dt
    n          = int(len(a_full))
    t_full     = gm_rec.time if len(gm_rec.time) == n else np.arange(n) * dt

    # Integración numérica: SIEMPRE sobre la señal completa (los picos se
    # calculan aquí; luego decimamos solo lo que se manda al gráfico).
    vel_full, disp_full = compute_all_corrected(a_full, dt)

    # PGA se define como max|a - baseline| (Boore & Bommer 2005). Quitar el DC
    # es especialmente importante para registros calibrados desde counts, donde
    # el offset del ADC ~5000 counts introduce un sesgo de ~0.1 m/s².
    a_dc = float(a_full.mean())
    a_centered = a_full - a_dc
    pga_ms2 = float(np.max(np.abs(a_centered)))
    pgv_ms  = float(np.max(np.abs(vel_full)))
    pgd_m   = float(np.max(np.abs(disp_full)))
    idx_pga = int(np.argmax(np.abs(a_centered)))
    t_pga   = float(t_full[idx_pga])

    # Downsampling visual (LTTB) si la señal excede max_points
    downsampled = False
    if not full and n > max_points and max_points >= 3:
        idx = lttb_indices(t_full, a_full, max_points)
        t_out       = t_full[idx]
        a_out       = a_full[idx]
        a_raw_out   = a_raw_full[idx] if len(a_raw_full) == n else a_raw_full
        v_out       = vel_full[idx]
        d_out       = disp_full[idx]
        downsampled = True
    else:
        t_out, a_out, a_raw_out = t_full, a_full, a_raw_full
        v_out, d_out            = vel_full, disp_full

    # si_unit == 'counts' significa que no se aplicó calibración a m/s². El
    # frontend debe mostrar la unidad real y avisar que hay que calibrar.
    a_unit = acc_ch.si_unit or "m/s²"
    needs_calibration = (a_unit == "counts")

    return {
        "t":                t_out.tolist(),
        "a_ms2":            a_out.tolist(),        # nombre histórico; contiene la unidad indicada en a_unit
        "a_raw":            a_raw_out.tolist(),
        "v_ms":             v_out.tolist(),
        "d_m":              d_out.tolist(),
        "a_unit_original":  acc_ch.original_unit,
        "a_unit":           a_unit,                 # unidad REAL de a_ms2 / v_ms / d_m
        "pga_unit":         a_unit,
        "needs_calibration": needs_calibration,
        "component":        acc_ch.component,
        "dt":               dt,
        "n_samples":        n,
        "n_returned":       int(len(t_out)),
        "downsampled":      downsampled,
        "duration":         gm_rec.duration,
        "fs":               gm_rec.fs,
        "nyquist":          gm_rec.nyquist,
        "pga_ms2":          pga_ms2,
        "pga_pos_ms2":      float(np.max(a_centered)),
        "pga_neg_ms2":      float(np.min(a_centered)),
        "t_pga":            t_pga,
        "pgv_ms":           pgv_ms,
        "pgd_m":            pgd_m,
    }


# ── Endpoint: procesar señal ──────────────────────────────────────────────────

@router.post("/records/{record_id}/process")
def process_signal(
    record_id: str,
    req: ProcessRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Aplica corrección de línea base o filtrado y guarda el resultado."""
    record_db = _get_record_or_404(record_id, current_user.id, db)
    _assert_owner_or_403(record_db, current_user.id)
    gm_rec    = _load_record_data(record_db)

    acc_ch = gm_rec.get_acceleration_channel(req.component)
    if acc_ch is None:
        raise HTTPException(404, "Canal de aceleración no encontrado.")

    original = acc_ch.effective_values_si()

    if req.operation == "baseline":
        corrected = apply_baseline_correction(
            original, req.baseline_method, req.polynomial_order
        )
        report = baseline_correction_report(original, corrected, gm_rec.dt)
        acc_ch.processed_values = corrected
        from app.engine.ground_motion.record import ProcessingStep
        acc_ch.processing_history.append(ProcessingStep(
            operation=f"baseline_{req.baseline_method}",
            params={"method": req.baseline_method, "polynomial_order": req.polynomial_order},
            description=f"Corrección de línea base: {req.baseline_method}",
        ))

    elif req.operation == "filter":
        if req.fc_low is None and req.fc_high is None:
            raise HTTPException(422, "Especifica fc_low y/o fc_high para el filtro.")
        try:
            corrected = butterworth_filter(
                original, gm_rec.fs,
                req.filter_type, req.fc_low, req.fc_high, req.filter_order
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        report = filter_report(original, corrected, gm_rec.fs)
        acc_ch.processed_values = corrected
        from app.engine.ground_motion.record import ProcessingStep
        acc_ch.processing_history.append(ProcessingStep(
            operation="filter_butterworth",
            params={
                "filter_type": req.filter_type, "fc_low": req.fc_low,
                "fc_high": req.fc_high, "order": req.filter_order,
            },
            description=f"Filtro Butterworth {req.filter_type}",
        ))

    elif req.operation == "reset":
        acc_ch.processed_values = None
        acc_ch.processing_history.clear()
        report = {"message": "Señal restaurada a valores SI originales."}
        corrected = original

    else:
        raise HTTPException(422, f"Operación desconocida: {req.operation}")

    # Guardar cambios
    _save_record_data(record_db, gm_rec)
    record_db.updated_at = datetime.now(timezone.utc)
    db.commit()

    # Calcular series derivadas para la respuesta
    vel, disp = compute_all_corrected(corrected, gm_rec.dt)

    t = gm_rec.time.tolist() if len(gm_rec.time) > 0 else (np.arange(len(corrected)) * gm_rec.dt).tolist()

    return {
        "operation": req.operation,
        "report": report,
        "t": t,
        "a_ms2": corrected.tolist(),
        "a_original_ms2": original.tolist(),
        "v_ms": vel.tolist(),
        "d_m": disp.tolist(),
    }


# ── Endpoint: recalibración (counts → m/s²) ──────────────────────────────────

@router.post("/records/{record_id}/recalibrate")
def recalibrate_record(
    record_id: str,
    spec: CalibrationSpec,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Aplica calibración a los canales de aceleración de un registro ya importado.

    Reescala values_si desde raw_values usando sensibilidad del sensor (counts/g)
    o normalizando por un PGA de referencia (m/s²). Actualiza el JSON en disco,
    invalida processed_values (el usuario reprocesa después si quiere) y refresca
    el resumen en BD (acc_unit_original queda en 'm/s²').

    Idempotente: siempre parte de raw_values, no de calibraciones anteriores.
    """
    record_db = _get_record_or_404(record_id, current_user.id, db)
    _assert_owner_or_403(record_db, current_user.id)
    gm_rec = _load_record_data(record_db)

    try:
        result = apply_calibration(
            gm_rec,
            mode=spec.mode,
            sensitivity_counts_per_g=spec.sensitivity_counts_per_g,
            pga_reference_ms2=spec.pga_reference_ms2,
            component=spec.component,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc))

    # Refrescar acc_unit_original si todos los canales quedaron en m/s²
    acc_ch = gm_rec.get_acceleration_channel()
    if acc_ch is not None:
        record_db.acc_unit_original = acc_ch.original_unit  # se mantiene 'counts' como origen

    _save_record_data(record_db, gm_rec)
    record_db.updated_at = datetime.now(timezone.utc)
    db.commit()

    return result


# ── Endpoint: intensity measures ──────────────────────────────────────────────

@router.post("/records/{record_id}/intensity")
def compute_intensity(
    record_id: str,
    component: str = "",
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Calcula todos los parámetros de intensidad sísmica (PGA, PGV, Arias, CAV, ...)."""
    record_db = _get_record_or_404(record_id, current_user.id, db)
    gm_rec    = _load_record_data(record_db)

    acc_ch = gm_rec.get_acceleration_channel(component)
    if acc_ch is None:
        raise HTTPException(404, "Canal de aceleración no encontrado.")

    acc_ms2 = acc_ch.effective_values_si()
    vel, disp = compute_all_corrected(acc_ms2, gm_rec.dt)

    ims = compute_all_intensity_measures(acc_ms2, vel, disp, gm_rec.dt)

    from app.engine.ground_motion.analysis.intensity import compute_significant_duration
    dur_595 = compute_significant_duration(acc_ms2, gm_rec.dt, 5.0, 95.0)
    dur_575 = compute_significant_duration(acc_ms2, gm_rec.dt, 5.0, 75.0)

    return {
        **ims,
        "duration_record": gm_rec.duration,
        "dt": gm_rec.dt,
        "fs": gm_rec.fs,
        "nyquist": gm_rec.nyquist,
        "ia_cumulative": dur_595["ia_cum"],
        "ia_cumulative_normalized": dur_595["ia_cum_normalized"],
        "t": dur_595["t"],
        "D5_95_details": {k: v for k, v in dur_595.items() if k not in ("ia_cum", "ia_cum_normalized", "t")},
        "D5_75_details": {k: v for k, v in dur_575.items() if k not in ("ia_cum", "ia_cum_normalized", "t")},
    }


# ── Endpoint: FFT ─────────────────────────────────────────────────────────────

@router.post("/records/{record_id}/fft")
def compute_frequency(
    record_id: str,
    component: str = "",
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Calcula FFT y PSD (Welch) de la señal de aceleración."""
    record_db = _get_record_or_404(record_id, current_user.id, db)
    gm_rec    = _load_record_data(record_db)

    acc_ch = gm_rec.get_acceleration_channel(component)
    if acc_ch is None:
        raise HTTPException(404, "Canal de aceleración no encontrado.")

    acc_ms2 = acc_ch.effective_values_si()

    fft_result = compute_fft(acc_ms2, gm_rec.dt)
    psd_result = compute_psd_welch(acc_ms2, gm_rec.dt)

    return {
        "fft": fft_result,
        "psd": psd_result,
        "dt": gm_rec.dt,
        "fs": gm_rec.fs,
        "nyquist": gm_rec.nyquist,
        "n_samples": gm_rec.n_samples,
    }


# ── Endpoint: espectro de respuesta ──────────────────────────────────────────

@router.post("/records/{record_id}/spectrum")
def compute_spectrum_endpoint(
    record_id: str,
    req: SpectrumRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Calcula el espectro de respuesta elástico usando Newmark-β.

    Para N_points ≤ 300 se calcula sincrónicamente.
    Para N_points > 300 se lanzará una tarea Celery (aún no implementado en Phase 1).
    """
    record_db = _get_record_or_404(record_id, current_user.id, db)
    gm_rec    = _load_record_data(record_db)

    acc_ch = gm_rec.get_acceleration_channel(req.component)
    if acc_ch is None:
        raise HTTPException(404, "Canal de aceleración no encontrado.")

    acc_ms2 = acc_ch.effective_values_si()
    T_array = default_period_array(req.T_min, req.T_max, req.n_points)

    if req.multi_xi:
        result = response_spectrum_multi_xi(acc_ms2, gm_rec.dt, T_array, req.xi_list)
    else:
        result = response_spectrum(acc_ms2, gm_rec.dt, T_array, req.xi)

    result["component"] = req.component or "default"
    result["record_name"] = record_db.name
    return result


# ── Endpoint: demanda a periodo específico ─────────────────────────────────────

@router.post("/records/{record_id}/spectrum/at-period")
def spectrum_at_period_endpoint(
    record_id: str,
    req: SpectrumAtPeriodRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Calcula la demanda espectral para un periodo T específico (Spectrum Inspector)."""
    record_db = _get_record_or_404(record_id, current_user.id, db)
    gm_rec    = _load_record_data(record_db)

    acc_ch = gm_rec.get_acceleration_channel(req.component)
    if acc_ch is None:
        raise HTTPException(404, "Canal de aceleración no encontrado.")

    acc_ms2 = acc_ch.effective_values_si()
    result  = spectrum_at_period(acc_ms2, gm_rec.dt, req.T, req.xi)
    return result


# ── Endpoint: RotD50 / RotD100 (par horizontal — Boore 2010) ────────────────

@router.post("/rotd")
def compute_rotd_endpoint(
    req: RotDRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Espectros rotacionalmente invariantes a partir de dos componentes horizontales.

    RotD50 (mediana) y RotD100 (máximo) sobre todas las orientaciones θ ∈ [0, 180°).
    Standard en NGA-West2 y ASCE 7-22 como IM horizontal de referencia.

    Requiere que ambos registros tengan el mismo Δt (tolerancia 1 %). La
    longitud se trunca al mínimo de los dos para alinear la historia temporal.
    """
    if req.id_h1 == req.id_h2:
        raise HTTPException(422, "id_h1 e id_h2 deben ser registros distintos.")

    rec1_db = _get_record_or_404(req.id_h1, current_user.id, db)
    rec2_db = _get_record_or_404(req.id_h2, current_user.id, db)
    gm1 = _load_record_data(rec1_db)
    gm2 = _load_record_data(rec2_db)

    if gm1.dt is None or gm2.dt is None:
        raise HTTPException(422, "Ambos registros deben tener dt definido.")
    if abs(gm1.dt - gm2.dt) / gm1.dt > 0.01:
        raise HTTPException(
            422,
            f"Δt incompatible entre registros: {gm1.dt:.6f}s vs {gm2.dt:.6f}s "
            f"(diferencia > 1 %)."
        )

    ch1 = gm1.get_acceleration_channel()
    ch2 = gm2.get_acceleration_channel()
    if ch1 is None or ch2 is None:
        raise HTTPException(404, "Canal de aceleración no encontrado en uno de los registros.")

    a1 = ch1.effective_values_si()
    a2 = ch2.effective_values_si()
    n  = min(len(a1), len(a2))
    a1 = np.asarray(a1[:n], dtype=float)
    a2 = np.asarray(a2[:n], dtype=float)

    T_array = default_period_array(req.T_min, req.T_max, req.n_points)
    percentiles = tuple(float(p) for p in req.percentiles)

    try:
        result = rotd_spectrum(
            a1, a2, gm1.dt, T_array,
            xi=req.xi, n_angles=req.n_angles, percentiles=percentiles,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    # Metadata para el frontend — en DB es metadata_json, en engine es metadata
    md1 = rec1_db.metadata_json or {}
    md2 = rec2_db.metadata_json or {}
    result["meta"] = {
        "h1": {
            "id": req.id_h1,
            "name": rec1_db.name,
            "component": (md1.get("component") or ch1.component or "").upper(),
            "station": md1.get("station"),
        },
        "h2": {
            "id": req.id_h2,
            "name": rec2_db.name,
            "component": (md2.get("component") or ch2.component or "").upper(),
            "station": md2.get("station"),
        },
        "dt": gm1.dt,
        "n_samples_used": n,
    }
    return result


# ── Endpoint: exportar espectros elásticos (Excel / TXT) ─────────────────────

_G = 9.80665  # m/s² → g

_XI_HEADER = {
    0.02: "ξ=2%",
    0.05: "ξ=5%",
    0.10: "ξ=10%",
    0.20: "ξ=20%",
}


def _xi_label(xi: float) -> str:
    """Etiqueta corta para amortiguamiento; cae en genérico si no es estándar."""
    return _XI_HEADER.get(round(xi, 4), f"ξ={xi * 100:g}%")


def _safe_filename(name: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", (name or "registro").strip()) or "registro"
    return stem[:80]


def _spectrum_export_meta(record_db, gm_rec, req: "SpectrumRequest") -> list[tuple[str, Any]]:
    return [
        ("Registro",           record_db.name or ""),
        ("Componente",         req.component or "default"),
        ("Archivo origen",     record_db.source_file or ""),
        ("dt (s)",             gm_rec.dt),
        ("Muestras (npts)",    gm_rec.n_samples),
        ("Duración (s)",       gm_rec.duration),
        ("T mín (s)",          req.T_min),
        ("T máx (s)",          req.T_max),
        ("Puntos del espectro", req.n_points),
        ("Amortiguamientos ξ", ", ".join(f"{xi * 100:g}%" for xi in req.xi_list)),
        ("Método",             "Newmark-β (β = 1/4, γ = 1/2, aceleración promedio constante)"),
        ("Unidades",           "T [s] · Sa [g] · Sd [cm] · Sv [cm/s]"),
        ("Generado",           datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")),
    ]


def _build_spectrum_xlsx(record_db, gm_rec, req: "SpectrumRequest", result: dict) -> bytes:
    """Genera un XLSX con hojas Resumen, Sa (g), Sd (cm), Sv (cm/s)."""
    import xlsxwriter

    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})

    title_fmt   = wb.add_format({"bold": True, "font_size": 14, "font_color": "#0f172a"})
    label_fmt   = wb.add_format({"bold": True, "bg_color": "#f1f5f9", "border": 1, "border_color": "#e2e8f0"})
    value_fmt   = wb.add_format({"border": 1, "border_color": "#e2e8f0"})
    header_fmt  = wb.add_format({
        "bold": True, "bg_color": "#0f172a", "font_color": "#ffffff",
        "align": "center", "valign": "vcenter", "border": 1, "border_color": "#0f172a",
    })
    period_fmt  = wb.add_format({"num_format": "0.000", "align": "right", "border": 1, "border_color": "#e2e8f0"})
    number_fmt  = wb.add_format({"num_format": "0.00000", "align": "right", "border": 1, "border_color": "#e2e8f0"})

    # ── Hoja Resumen ──────────────────────────────────────────────────────────
    ws = wb.add_worksheet("Resumen")
    ws.set_column(0, 0, 26)
    ws.set_column(1, 1, 60)
    ws.write(0, 0, "Espectros de respuesta elásticos", title_fmt)
    ws.write(1, 0, "PerformanceLabs — Análisis de Movimiento del Suelo")
    for i, (k, v) in enumerate(_spectrum_export_meta(record_db, gm_rec, req), start=3):
        ws.write(i, 0, k, label_fmt)
        ws.write(i, 1, v, value_fmt)

    T = result["T"]
    xi_keys = sorted(result["spectra"].keys(), key=lambda s: float(s))

    def _write_sheet(sheet_name: str, key: str, factor: float, unit: str) -> None:
        s = wb.add_worksheet(sheet_name)
        s.set_column(0, 0, 12)
        s.set_column(1, len(xi_keys), 16)
        s.freeze_panes(1, 1)
        s.write(0, 0, "T (s)", header_fmt)
        for j, xi_str in enumerate(xi_keys, start=1):
            xi = float(xi_str)
            s.write(0, j, f"{key} {_xi_label(xi)} ({unit})", header_fmt)
        for i, t_val in enumerate(T, start=1):
            s.write_number(i, 0, float(t_val), period_fmt)
            for j, xi_str in enumerate(xi_keys, start=1):
                y = result["spectra"][xi_str][key][i - 1]
                s.write_number(i, j, float(y) * factor, number_fmt)

    _write_sheet("Sa (g)",    "Sa", 1.0 / _G, "g")
    _write_sheet("Sd (cm)",   "Sd", 100.0,    "cm")
    _write_sheet("Sv (cm-s)", "Sv", 100.0,    "cm/s")

    wb.close()
    return buf.getvalue()


def _build_spectrum_txt(record_db, gm_rec, req: "SpectrumRequest", result: dict) -> bytes:
    """TXT tabular único con encabezado explicativo y columnas Sa/Sd/Sv por ξ."""
    T = result["T"]
    xi_keys = sorted(result["spectra"].keys(), key=lambda s: float(s))
    xi_labels = [_xi_label(float(k)) for k in xi_keys]

    lines: list[str] = []
    lines.append("# Espectros de respuesta elásticos — PerformanceLabs")
    for k, v in _spectrum_export_meta(record_db, gm_rec, req):
        lines.append(f"# {k}: {v}")
    lines.append("#")
    lines.append("# Columnas (separadas por espacios):")
    header = ["T(s)"]
    for lbl in xi_labels:
        header.append(f"Sa_{lbl}(g)")
    for lbl in xi_labels:
        header.append(f"Sd_{lbl}(cm)")
    for lbl in xi_labels:
        header.append(f"Sv_{lbl}(cm/s)")
    lines.append("#   " + "  ".join(f"{h:>14s}" for h in header))

    for i, t_val in enumerate(T):
        row = [f"{float(t_val):14.6f}"]
        for xi_str in xi_keys:
            row.append(f"{float(result['spectra'][xi_str]['Sa'][i]) / _G:14.6f}")
        for xi_str in xi_keys:
            row.append(f"{float(result['spectra'][xi_str]['Sd'][i]) * 100.0:14.6f}")
        for xi_str in xi_keys:
            row.append(f"{float(result['spectra'][xi_str]['Sv'][i]) * 100.0:14.6f}")
        lines.append("    " + "  ".join(row))

    return ("\n".join(lines) + "\n").encode("utf-8")


@router.post("/records/{record_id}/spectrum/export")
def export_spectrum_endpoint(
    record_id: str,
    req: "SpectrumRequest",
    format: str = "xlsx",
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Exporta los espectros elásticos Sa, Sd, Sv a Excel (.xlsx) o TXT.

    Recalcula multi-ξ con los mismos parámetros del panel y arma el archivo
    en memoria. Sa se entrega en g, Sd en cm, Sv en cm/s.
    """
    fmt = (format or "xlsx").lower()
    if fmt not in ("xlsx", "txt"):
        raise HTTPException(400, "Formato inválido. Usa 'xlsx' o 'txt'.")

    record_db = _get_record_or_404(record_id, current_user.id, db)
    gm_rec    = _load_record_data(record_db)

    acc_ch = gm_rec.get_acceleration_channel(req.component)
    if acc_ch is None:
        raise HTTPException(404, "Canal de aceleración no encontrado.")

    acc_ms2 = acc_ch.effective_values_si()
    T_array = default_period_array(req.T_min, req.T_max, req.n_points)
    # Forzamos multi-ξ para incluir todos los amortiguamientos que muestra el panel.
    result = response_spectrum_multi_xi(acc_ms2, gm_rec.dt, T_array, req.xi_list)

    stem = _safe_filename(record_db.name)
    comp = f"_{_safe_filename(req.component)}" if req.component else ""

    if fmt == "xlsx":
        data = _build_spectrum_xlsx(record_db, gm_rec, req, result)
        filename = f"{stem}{comp}_espectros.xlsx"
        return StreamingResponse(
            io.BytesIO(data),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    data = _build_spectrum_txt(record_db, gm_rec, req, result)
    filename = f"{stem}{comp}_espectros.txt"
    return StreamingResponse(
        io.BytesIO(data),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── Endpoint: exportar reporte completo (FFT + Welch + Arias + Espectros) ────

def _build_full_report_xlsx(
    record_db,
    gm_rec,
    req: "SpectrumRequest",
    fft: dict,
    welch: dict,
    arias_cum: "np.ndarray",
    arias_total: float,
    time_vec: "np.ndarray",
    spec: dict,
) -> bytes:
    """Reporte Excel único con 5 hojas:
      - Resumen           Metadata del registro + parámetros usados
      - FFT               freq (Hz), periodo (s), amplitud, fase
      - Welch_PSD         freq (Hz), PSD
      - Arias_Acumulada   t (s), Ia(t) [m/s], Ia(t)/Ia_total [%]
      - Espectros         T (s), Sa(ξ) [g], Sd(ξ) [cm], Sv(ξ) [cm/s]
    """
    import xlsxwriter

    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})

    title_fmt   = wb.add_format({"bold": True, "font_size": 14, "font_color": "#0f172a"})
    label_fmt   = wb.add_format({"bold": True, "bg_color": "#f1f5f9", "border": 1, "border_color": "#e2e8f0"})
    value_fmt   = wb.add_format({"border": 1, "border_color": "#e2e8f0"})
    header_fmt  = wb.add_format({
        "bold": True, "bg_color": "#0f172a", "font_color": "#ffffff",
        "align": "center", "valign": "vcenter", "border": 1, "border_color": "#0f172a",
    })
    period_fmt  = wb.add_format({"num_format": "0.000", "align": "right", "border": 1, "border_color": "#e2e8f0"})
    number_fmt  = wb.add_format({"num_format": "0.00000", "align": "right", "border": 1, "border_color": "#e2e8f0"})
    sci_fmt     = wb.add_format({"num_format": "0.000E+00", "align": "right", "border": 1, "border_color": "#e2e8f0"})

    # ── Resumen ───────────────────────────────────────────────────────────────
    ws = wb.add_worksheet("Resumen")
    ws.set_column(0, 0, 28)
    ws.set_column(1, 1, 60)
    ws.write(0, 0, "Reporte completo — Análisis de acelerograma", title_fmt)
    ws.write(1, 0, "PerformanceLabs")
    meta = [
        ("Registro",            record_db.name or ""),
        ("Componente",          req.component or "default"),
        ("Archivo origen",      record_db.source_file or ""),
        ("dt (s)",              gm_rec.dt),
        ("Muestras (npts)",     gm_rec.n_samples),
        ("Duración (s)",        gm_rec.duration),
        ("Nyquist (Hz)",        float(fft.get("nyquist_hz") or 0.0)),
        ("Frec. dominante FFT (Hz)",   float(fft.get("dominant_freq_hz") or 0.0)),
        ("Periodo dominante FFT (s)",  float(fft.get("dominant_period_s") or 0.0)),
        ("Frec. dominante Welch (Hz)", float(welch.get("dominant_freq_hz") or 0.0)),
        ("Intensidad de Arias total (m/s)", float(arias_total)),
        ("T mín espectros (s)", req.T_min),
        ("T máx espectros (s)", req.T_max),
        ("Puntos del espectro", req.n_points),
        ("Amortiguamientos ξ",  ", ".join(f"{xi * 100:g}%" for xi in req.xi_list)),
        ("Método espectro",     "Newmark-β (β=1/4, γ=1/2, aceleración promedio constante)"),
        ("Unidades",            "aceleración en m/s² (salvo Sa en g); Sd en cm; Sv en cm/s"),
        ("Generado",            datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")),
    ]
    for i, (k, v) in enumerate(meta, start=3):
        ws.write(i, 0, k, label_fmt)
        ws.write(i, 1, v, value_fmt)

    # ── FFT ───────────────────────────────────────────────────────────────────
    ws = wb.add_worksheet("FFT")
    ws.set_column(0, 3, 16)
    ws.freeze_panes(1, 0)
    for j, h in enumerate(["Frecuencia (Hz)", "Periodo (s)", "Amplitud (m/s²)", "Fase (rad)"]):
        ws.write(0, j, h, header_fmt)
    freqs = fft["freq"]
    periods = fft["period"]
    amps = fft["amplitude"]
    phases = fft["phase"]
    for i in range(len(freqs)):
        ws.write_number(i + 1, 0, float(freqs[i]), number_fmt)
        p = periods[i]
        # Periodo = inf en freq=0 → dejamos en blanco para no romper el .xlsx.
        if p is None or (isinstance(p, float) and (p == float("inf") or p != p)):
            ws.write_blank(i + 1, 1, None, number_fmt)
        else:
            ws.write_number(i + 1, 1, float(p), number_fmt)
        ws.write_number(i + 1, 2, float(amps[i]), sci_fmt)
        ws.write_number(i + 1, 3, float(phases[i]), number_fmt)

    # ── Welch PSD ─────────────────────────────────────────────────────────────
    ws = wb.add_worksheet("Welch_PSD")
    ws.set_column(0, 1, 18)
    ws.freeze_panes(1, 0)
    for j, h in enumerate(["Frecuencia (Hz)", "PSD ((m/s²)²/Hz)"]):
        ws.write(0, j, h, header_fmt)
    for i, (f_, p_) in enumerate(zip(welch["freq"], welch["psd"])):
        ws.write_number(i + 1, 0, float(f_), number_fmt)
        ws.write_number(i + 1, 1, float(p_), sci_fmt)

    # ── Arias acumulada ───────────────────────────────────────────────────────
    ws = wb.add_worksheet("Arias_Acumulada")
    ws.set_column(0, 2, 18)
    ws.freeze_panes(1, 0)
    for j, h in enumerate(["t (s)", "Ia(t) (m/s)", "Ia(t)/Ia_total (%)"]):
        ws.write(0, j, h, header_fmt)
    ia_total_safe = float(arias_total) if arias_total > 1e-20 else 1.0
    for i in range(len(time_vec)):
        ws.write_number(i + 1, 0, float(time_vec[i]), number_fmt)
        ws.write_number(i + 1, 1, float(arias_cum[i]), sci_fmt)
        ws.write_number(i + 1, 2, float(arias_cum[i]) / ia_total_safe * 100.0, number_fmt)

    # ── Espectros Sa, Sd, Sv (todos los ξ en una sola hoja) ───────────────────
    ws = wb.add_worksheet("Espectros_Sa_Sd_Sv")
    T = spec["T"]
    xi_keys = sorted(spec["spectra"].keys(), key=lambda s: float(s))
    n_xi = len(xi_keys)
    ws.set_column(0, 0, 12)
    ws.set_column(1, 1 + 3 * n_xi, 16)
    ws.freeze_panes(1, 1)
    ws.write(0, 0, "T (s)", header_fmt)
    col = 1
    for kind, unit, factor in [("Sa", "g", 1.0 / _G), ("Sd", "cm", 100.0), ("Sv", "cm/s", 100.0)]:
        for xi_str in xi_keys:
            xi = float(xi_str)
            ws.write(0, col, f"{kind} {_xi_label(xi)} ({unit})", header_fmt)
            col += 1
    for i, t_val in enumerate(T, start=1):
        ws.write_number(i, 0, float(t_val), period_fmt)
        col = 1
        for kind, _, factor in [("Sa", "g", 1.0 / _G), ("Sd", "cm", 100.0), ("Sv", "cm/s", 100.0)]:
            for xi_str in xi_keys:
                y = spec["spectra"][xi_str][kind][i - 1]
                ws.write_number(i, col, float(y) * factor, number_fmt)
                col += 1

    wb.close()
    return buf.getvalue()


@router.post("/records/{record_id}/export-full-report")
def export_full_report_endpoint(
    record_id: str,
    req: "SpectrumRequest",
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Exporta un Excel con FFT, Welch PSD, Arias acumulada y espectros Sa/Sd/Sv.

    Reusa los parámetros de ``SpectrumRequest`` (componente, xi_list, T_min/max,
    n_points) para los espectros; FFT y Welch se calculan sobre la señal cruda
    efectiva del canal elegido. Nombre de archivo:
        {record}_reporte_completo.xlsx
    """
    from app.engine.ground_motion.analysis.intensity import (
        compute_arias_cumulative, compute_arias_intensity,
    )

    record_db = _get_record_or_404(record_id, current_user.id, db)
    gm_rec    = _load_record_data(record_db)

    acc_ch = gm_rec.get_acceleration_channel(req.component)
    if acc_ch is None:
        raise HTTPException(404, "Canal de aceleración no encontrado.")
    acc_ms2 = acc_ch.effective_values_si()

    # 1. FFT  2. Welch PSD  3. Arias  4. Espectros
    fft_data   = compute_fft(acc_ms2, gm_rec.dt)
    welch_data = compute_psd_welch(acc_ms2, gm_rec.dt)
    arias_cum  = compute_arias_cumulative(acc_ms2, gm_rec.dt)
    arias_tot  = compute_arias_intensity(acc_ms2, gm_rec.dt)
    time_vec   = np.arange(len(acc_ms2), dtype=float) * gm_rec.dt

    T_array = default_period_array(req.T_min, req.T_max, req.n_points)
    spec_result = response_spectrum_multi_xi(acc_ms2, gm_rec.dt, T_array, req.xi_list)

    xlsx = _build_full_report_xlsx(
        record_db, gm_rec, req,
        fft_data, welch_data, arias_cum, arias_tot, time_vec, spec_result,
    )

    stem = _safe_filename(record_db.name)
    comp = f"_{_safe_filename(req.component)}" if req.component else ""
    filename = f"{stem}{comp}_reporte_completo.xlsx"
    return StreamingResponse(
        io.BytesIO(xlsx),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── Endpoint: exportar varios registros (Excel / TXT) ────────────────────────

# La señal pesa ~100 000 filas por registro; el RotD50 solo 21.
_MAX_EXPORT_RECORDS = 500
_MAX_EXPORT_SIGNALS = 20


class BatchExportRequest(BaseModel):
    record_ids: list[str] = Field(..., min_length=1, max_length=_MAX_EXPORT_RECORDS)
    format: Literal["xlsx", "txt"] = "xlsx"
    include_rotd50: bool = True
    include_signal: bool = False


def _export_signal(record: GroundMotionRecord):
    """Señal del registro como tabla exportable, o el motivo por el que no hay."""
    try:
        gm = _load_record_data(record)
    except HTTPException as exc:
        return None, str(exc.detail)
    columns = []
    for ch in gm.acceleration_components():
        tag = f"_{ch.component}" if ch.component else ""
        if (ch.original_unit or "").lower() == "counts":
            # Sin calibrar: dividir por g daría una aceleración falsa.
            columns.append((f"acc{tag} (counts)", np.asarray(ch.effective_values_si(), dtype=float)))
        else:
            columns.append((f"acc{tag} (g)", np.asarray(ch.effective_values_si(), dtype=float) / _G))
    if not columns:
        return None, "El registro no tiene canal de aceleración."
    return SignalTable(dt=float(gm.dt), columns=columns), None


def _export_item(record: GroundMotionRecord) -> ExportItem:
    md = record.metadata_json or {}

    def first(*keys: str):
        return next((md[k] for k in keys if md.get(k) not in (None, "")), None)

    info = {
        "name":         record.name,
        "station":      first("station"),
        "station_ceer": first("station_code_ceer"),
        "component":    first("component"),
        "region":       first("region"),
        "campaign":     first("campaign_label", "campaign"),
        "event_date":   first("event_date"),
        "soil":         first("soil_class", "ceer_soil_class"),
        "latitude":     first("ceer_latitude", "latitude"),
        "longitude":    first("ceer_longitude", "longitude"),
        "repi_km":      first("ceer_repi_km"),
        "rhyp_km":      first("ceer_rhyp_km"),
        "rrup_km":      first("ceer_rrup_km"),
        "pga_rotd50_g": first("ceer_pga_rotd50_g"),
        "pgv_cm_s":     first("ceer_pgv_cm_s"),
        "arias_m_s":    first("ceer_arias_m_s"),
        "dt":           record.dt,
        "n_samples":    record.n_samples,
        "duration":     record.duration,
        "source_file":  re.split(r"[\\/]", record.source_file)[-1] if record.source_file else None,
    }
    # Metadata de importaciones manuales puede traer cualquier tipo JSON.
    info = {k: v if v is None or isinstance(v, (str, int, float)) else str(v) for k, v in info.items()}
    rotd50 = [(float(t), float(sa)) for t, sa in (md.get("ceer_sa_rotd50") or [])]
    return ExportItem(info=info, rotd50=rotd50, load_signal=lambda: _export_signal(record))


@router.post("/records/export-batch")
def export_batch_endpoint(
    req: BatchExportRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Exporta los registros seleccionados, en el orden recibido.

    xlsx → un libro con Resumen, comparativo RotD50 y una hoja por registro.
    txt  → un archivo por registro; varios se entregan en un ZIP.
    """
    if not (req.include_rotd50 or req.include_signal):
        raise HTTPException(422, "Elige al menos un contenido: RotD50 o señal.")
    ids = list(dict.fromkeys(req.record_ids))
    if req.include_signal and len(ids) > _MAX_EXPORT_SIGNALS:
        raise HTTPException(
            422, f"Con la señal de tiempo se pueden exportar máximo {_MAX_EXPORT_SIGNALS} registros a la vez.",
        )
    found = {r.id: r for r in db.query(GroundMotionRecord).filter(GroundMotionRecord.id.in_(ids)).all()}
    if len(found) != len(ids):
        raise HTTPException(404, "Algunos registros seleccionados ya no existen. Recarga la lista.")
    items = [_export_item(found[i]) for i in ids]

    if req.format == "xlsx":
        data, ext = build_xlsx(items, req.include_rotd50, req.include_signal), "xlsx"
    else:
        data, ext = build_txt(items, req.include_rotd50, req.include_signal)
    media = {
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "zip":  "application/zip",
        "txt":  "text/plain; charset=utf-8",
    }[ext]
    stem = _safe_filename(items[0].name) if len(items) == 1 else f"registros_{len(items)}"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")
    return StreamingResponse(
        io.BytesIO(data), media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{stem}_{stamp}.{ext}"'},
    )


# ── Endpoint: espectro de respuesta inelástica ───────────────────────────────

@router.post("/records/{record_id}/inelastic-spectrum", response_model=dict)
async def compute_inelastic_spectrum(
    record_id: str,
    params: dict = Body(default={}),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Espectro de respuesta inelástica (ductilidad constante EPP).

    Calcula espectros de ductilidad constante para múltiples valores de μ
    usando el oscilador SDOF elasto-perfectamente plástico (α=0) con el
    método Newmark-β predictor-corrector (misma formulación que /spectrum).

    Body params:
      - xi       : float — amortiguamiento fraccional (default 0.05).
      - mu_list  : list[float] — ductilidades objetivo (default [1.0, 1.5, 2.0, 3.0, 4.0, 6.0]).
      - T_min    : float — periodo mínimo en s (default 0.01).
      - T_max    : float — periodo máximo en s (default 4.0).
      - n_points : int — número de puntos del espectro (default 100).
      - component: str — componente del canal de aceleración (default "").

    Returns:
      {
        "T":          [...],
        "Sa_elastic": [...],
        "spectra": {
          "1.0": {"Sa_inel": [...], "Sd_inel": [...], "R": [...]},
          "2.0": {...},
          ...
        },
        "xi": float,
        "mu_list": [...],
        "component": str,
        "record_name": str,
      }
    """
    xi        = float(params.get("xi", 0.05))
    mu_list   = list(params.get("mu_list", [1.0, 1.5, 2.0, 3.0, 4.0, 6.0]))
    T_min     = float(params.get("T_min", 0.01))
    T_max     = float(params.get("T_max", 4.0))
    n_points  = int(params.get("n_points", 100))
    component = str(params.get("component", ""))

    record_db = _get_record_or_404(record_id, current_user.id, db)
    gm_rec    = _load_record_data(record_db)

    acc_ch = gm_rec.get_acceleration_channel(component)
    if acc_ch is None:
        raise HTTPException(404, "Canal de aceleración no encontrado.")

    acc_ms2 = acc_ch.effective_values_si()
    T_array = default_period_array(T_min, T_max, n_points)

    result = inelastic_spectrum_multi_mu(acc_ms2, gm_rec.dt, T_array, xi, mu_list)
    result["component"]   = component or "default"
    result["record_name"] = record_db.name
    return result


# ── Endpoint: estado de job ───────────────────────────────────────────────────

@router.get("/jobs/{job_id}")
def get_job_status(
    job_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    job = db.get(GMJob, job_id)
    if not job or job.owner_id != current_user.id:
        raise HTTPException(404, "Job no encontrado.")
    return _job_to_out(job)


@router.get("/jobs/{job_id}/result")
def get_job_result(
    job_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    job = db.get(GMJob, job_id)
    if not job or job.owner_id != current_user.id:
        raise HTTPException(404, "Job no encontrado.")
    if job.status != GMJobStatus.success:
        raise HTTPException(400, f"Job aún no completado (status: {job.status}).")
    if not job.result_path or not os.path.exists(job.result_path):
        raise HTTPException(404, "Archivo de resultado no encontrado.")
    with open(job.result_path, "r", encoding="utf-8") as f:
        return json.load(f)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _get_record_or_404(record_id: str, _user_id: str, db: Session) -> GroundMotionRecord:
    """Lee cualquier registro existente (catalogo compartido).

    `_user_id` se mantiene por retrocompatibilidad con todos los call sites del
    router; la autorizacion de escritura vive en `_assert_owner_or_403`.
    """
    rec = db.get(GroundMotionRecord, record_id)
    if not rec:
        raise HTTPException(404, "Registro de movimiento del suelo no encontrado.")
    return rec


def _assert_owner_or_403(rec: GroundMotionRecord, user_id: str) -> None:
    """Rechaza si el usuario no es dueno del registro. Usar para delete/edit."""
    if rec.owner_id != user_id:
        raise HTTPException(
            status_code=403,
            detail="Solo el propietario del registro puede modificarlo o eliminarlo.",
        )


def _record_to_out(r: GroundMotionRecord, current_user_id: str | None = None) -> dict:
    return {
        "id":                r.id,
        "name":              r.name,
        "source_file":       r.source_file,
        "owner_id":          r.owner_id,
        "is_owner":          (current_user_id is not None and r.owner_id == current_user_id),
        "dt":                r.dt,
        "n_samples":         r.n_samples,
        "duration":          r.duration,
        "acc_unit_original": r.acc_unit_original,
        "metadata_json":     r.metadata_json or {},
        "created_at":        r.created_at.isoformat() if r.created_at else "",
        "updated_at":        r.updated_at.isoformat() if r.updated_at else "",
    }


def _job_to_out(j: GMJob) -> dict:
    return {
        "id":             j.id,
        "job_type":       j.job_type,
        "status":         j.status.value,
        "result_summary": j.result_summary,
        "error_message":  j.error_message,
        "created_at":     j.created_at.isoformat() if j.created_at else "",
        "finished_at":    j.finished_at.isoformat() if j.finished_at else None,
    }
