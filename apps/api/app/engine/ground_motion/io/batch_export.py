"""Exportación de varios registros sísmicos a un libro Excel o a archivos TXT.

Módulo Python puro (sin FastAPI ni base de datos). El router arma una lista de
``ExportItem`` y aquí se construye el archivo.

Excel: hoja ``Resumen`` (una fila por registro), hoja ``RotD50`` (comparativo
       T vs. estación) y una hoja por cada registro.
TXT:   un archivo por tabla (``<registro>_RotD50.txt`` / ``<registro>_senal.txt``),
       más los dos archivos de resumen. Si son varios se entregan en un ZIP.

El RotD50 NO se calcula aquí: es el espectro tabulado del flatfile CEER. Es un
dato de la estación, así que NS y EW de una misma estación comparten la curva.
"""
from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np

G = 9.80665  # m/s² por g

NO_ROTD50 = "Sin espectro RotD50 tabulado para esta estación."

# (encabezado, clave en ExportItem.info) — columnas de la hoja Resumen y
# encabezado de cada hoja individual.
INFO_FIELDS: list[tuple[str, str]] = [
    ("Registro",            "name"),
    ("Estación",            "station"),
    ("Código CEER",         "station_ceer"),
    ("Componente",          "component"),
    ("Región",              "region"),
    ("Campaña",             "campaign"),
    ("Fecha del evento",    "event_date"),
    ("Suelo NSR-10",        "soil"),
    ("Latitud (°)",         "latitude"),
    ("Longitud (°)",        "longitude"),
    ("R_epi (km)",          "repi_km"),
    ("R_hyp (km)",          "rhyp_km"),
    ("R_rup (km)",          "rrup_km"),
    ("PGA RotD50 (g)",      "pga_rotd50_g"),
    ("PGV (cm/s)",          "pgv_cm_s"),
    ("Arias (m/s)",         "arias_m_s"),
    ("dt (s)",              "dt"),
    ("Muestras",            "n_samples"),
    ("Duración (s)",        "duration"),
    ("Archivo origen",      "source_file"),
]


@dataclass
class SignalTable:
    """Historia de aceleraciones: un vector de tiempo y una o más columnas."""
    dt: float
    columns: list[tuple[str, np.ndarray]]   # (encabezado con unidad, valores)


@dataclass
class ExportItem:
    info: dict[str, Any]
    rotd50: list[tuple[float, float]] = field(default_factory=list)  # (T [s], Sa [g])
    # Perezoso: las señales se leen de disco una a una para no llenar la memoria.
    # Devuelve (tabla, None) o (None, motivo por el que no hay señal).
    load_signal: Callable[[], tuple[SignalTable | None, str | None]] | None = None

    @property
    def name(self) -> str:
        return str(self.info.get("name") or "registro")


# ── Nombres ──────────────────────────────────────────────────────────────────

def unique_names(names: list[str], max_len: int, reserved: tuple[str, ...] = ()) -> list[str]:
    """Nombres seguros y únicos SIN distinguir mayúsculas.

    Excel y Windows consideran iguales ``Niza_EW`` y ``NIZA_EW``, que son dos
    estaciones distintas: al repetido se le agrega ``_2``, ``_3``…
    """
    used = {r.lower() for r in reserved}
    out: list[str] = []
    for raw in names:
        base = re.sub(r"[^\w.-]+", "_", raw.strip()).strip("_.") or "registro"
        candidate, k = base[:max_len], 2
        while candidate.lower() in used:
            suffix = f"_{k}"
            candidate = base[: max_len - len(suffix)] + suffix
            k += 1
        used.add(candidate.lower())
        out.append(candidate)
    return out


# ── Comparativo RotD50 ───────────────────────────────────────────────────────

def rotd50_matrix(items: list[ExportItem]) -> tuple[list[float], list[tuple[str, dict[float, float]]]]:
    """Periodos (unión ordenada) y una curva por estación, sin repetir NS/EW."""
    curves: list[tuple[str, dict[float, float]]] = []
    seen: set[tuple] = set()
    for it in items:
        if not it.rotd50:
            continue
        station = str(it.info.get("station") or it.name)
        key = (it.info.get("campaign"), it.info.get("region"), station)
        if key in seen:
            continue
        seen.add(key)
        curves.append((station, dict(it.rotd50)))
    periods = sorted({t for _, c in curves for t in c})
    return periods, curves


# ── Excel ────────────────────────────────────────────────────────────────────

def build_xlsx(items: list[ExportItem], include_rotd50: bool, include_signal: bool) -> bytes:
    import xlsxwriter

    buf = io.BytesIO()
    # constant_memory: cada fila se escribe a disco; obliga a llenar las hojas
    # en orden de filas, pero permite señales de 100 000 muestras.
    wb = xlsxwriter.Workbook(buf, {
        "constant_memory": True,
        "strings_to_formulas": False,
        "strings_to_urls": False,
        "nan_inf_to_errors": True,
    })
    line = {"border": 1, "border_color": "#e2e8f0"}
    title = wb.add_format({"bold": True, "font_size": 14, "font_color": "#0f172a"})
    label = wb.add_format({"bold": True, "bg_color": "#f1f5f9", **line})
    value = wb.add_format({"align": "left", **line})
    header = wb.add_format({"bold": True, "bg_color": "#0f172a", "font_color": "#ffffff",
                            "align": "center", "valign": "vcenter", "border": 1})
    period = wb.add_format({"num_format": "0.000", **line})
    number = wb.add_format({"num_format": "0.000000", **line})
    plain = wb.add_format({"num_format": "0.000000"})
    note = wb.add_format({"italic": True, "font_color": "#b45309"})

    def put(ws, r: int, c: int, v: Any, fmt) -> None:
        if v is None or v == "":
            ws.write_blank(r, c, None, fmt)
        else:
            ws.write(r, c, v, fmt)

    # Resumen
    ws = wb.add_worksheet("Resumen")
    ws.set_column(0, len(INFO_FIELDS), 16)
    ws.freeze_panes(1, 2)
    sheets = unique_names([it.name for it in items], 31, ("Resumen", "RotD50", "History"))
    ws.write(0, 0, "Hoja", header)
    for c, (h, _) in enumerate(INFO_FIELDS, start=1):
        ws.write(0, c, h, header)
    for r, (it, sheet) in enumerate(zip(items, sheets), start=1):
        ws.write_url(r, 0, f"internal:'{sheet}'!A1", None, sheet)
        for c, (_, key) in enumerate(INFO_FIELDS, start=1):
            put(ws, r, c, it.info.get(key), value)

    # Comparativo
    if include_rotd50:
        periods, curves = rotd50_matrix(items)
        if curves:
            ws = wb.add_worksheet("RotD50")
            ws.set_column(0, len(curves), 14)
            ws.freeze_panes(1, 1)
            ws.write(0, 0, "T (s)", header)
            for c, name in enumerate(_curve_headers(curves), start=1):
                ws.write(0, c, name, header)
            for r, t in enumerate(periods, start=1):
                ws.write_number(r, 0, t, period)
                for c, (_, curve) in enumerate(curves, start=1):
                    put(ws, r, c, curve.get(t), number)

    # Una hoja por registro
    for it, sheet in zip(items, sheets):
        ws = wb.add_worksheet(sheet)
        ws.set_column(0, 0, 22)
        ws.set_column(1, 1, 26)
        ws.set_column(3, 8, 16)
        ws.write(0, 0, it.name, title)
        r = 1
        for h, key in INFO_FIELDS:
            ws.write(r, 0, h, label)
            put(ws, r, 1, it.info.get(key), value)
            r += 1
        r += 1

        signal, reason = (None, None)
        if include_signal and it.load_signal:
            signal, reason = it.load_signal()
        if include_rotd50 and not it.rotd50:
            ws.write(r, 0, NO_ROTD50, note)
            r += 1
        if include_signal and signal is None:
            ws.write(r, 0, reason or "Sin señal de tiempo.", note)
            r += 1

        rot = it.rotd50 if include_rotd50 else []
        if rot:
            ws.write(r, 0, "T (s)", header)
            ws.write(r, 1, "Sa RotD50 (g)", header)
        if signal:
            ws.write(r, 3, "t (s)", header)
            for c, (h, _) in enumerate(signal.columns, start=4):
                ws.write(r, c, h, header)
        r += 1
        n_sig = max((len(v) for _, v in signal.columns), default=0) if signal else 0
        for i in range(max(len(rot), n_sig)):
            if i < len(rot):
                ws.write_number(r + i, 0, rot[i][0], period)
                ws.write_number(r + i, 1, rot[i][1], number)
            if signal and i < n_sig:
                ws.write_number(r + i, 3, i * signal.dt, plain)
                for c, (_, v) in enumerate(signal.columns, start=4):
                    if i < len(v):
                        ws.write_number(r + i, c, float(v[i]), plain)

    wb.close()
    return buf.getvalue()


def _curve_headers(curves: list[tuple[str, dict]]) -> list[str]:
    return [f"{station} (g)" for station, _ in curves]


# ── TXT ──────────────────────────────────────────────────────────────────────

def _fmt(v: Any) -> str:
    return "" if v is None else str(v)


def _info_header(it: ExportItem) -> list[str]:
    return [f"# {h}: {_fmt(it.info.get(k))}" for h, k in INFO_FIELDS]


def build_txt(items: list[ExportItem], include_rotd50: bool, include_signal: bool) -> tuple[bytes, str]:
    """Devuelve ``(contenido, extensión)`` con extensión ``txt`` o ``zip``."""
    buf = io.BytesIO()
    single: tuple[str, str] | None = None
    count = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:

        def add(filename: str, text: str) -> None:
            nonlocal single, count
            count += 1
            single = (filename, text) if count == 1 else None
            z.writestr(filename, text.encode("utf-8"))

        stems = unique_names([it.name for it in items], 80, ("Resumen", "RotD50_comparativo"))
        for it, stem in zip(items, stems):
            head = _info_header(it)
            if include_rotd50:
                if it.rotd50:
                    body = [f"{t:12.4f}\t{sa:14.8f}" for t, sa in it.rotd50]
                    add(f"{stem}_RotD50.txt", "\n".join([*head, "# T(s)\tSa_RotD50(g)", *body]) + "\n")
                elif not include_signal:
                    add(f"{stem}_RotD50.txt", "\n".join([*head, f"# {NO_ROTD50}"]) + "\n")
            if include_signal and it.load_signal:
                signal, reason = it.load_signal()
                if signal is None:
                    add(f"{stem}_senal.txt", "\n".join([*head, f"# {reason}"]) + "\n")
                else:
                    n = min(len(v) for _, v in signal.columns)
                    table = np.column_stack([np.arange(n) * signal.dt, *(v[:n] for _, v in signal.columns)])
                    out = io.StringIO()
                    cols = "\t".join(["t(s)", *(h for h, _ in signal.columns)])
                    out.write("\n".join([*head, f"# {cols}"]) + "\n")
                    np.savetxt(out, table, fmt="%.8g", delimiter="\t")
                    add(f"{stem}_senal.txt", out.getvalue())

        if len(items) > 1:
            rows = ["\t".join(h for h, _ in INFO_FIELDS)]
            rows += ["\t".join(_fmt(it.info.get(k)) for _, k in INFO_FIELDS) for it in items]
            add("Resumen.txt", "\n".join(rows) + "\n")
            periods, curves = rotd50_matrix(items) if include_rotd50 else ([], [])
            if curves:
                rows = ["\t".join(["T(s)", *(s for s, _ in curves)])]
                rows += ["\t".join([f"{t:g}", *(_fmt(c.get(t)) for _, c in curves)]) for t in periods]
                add("RotD50_comparativo.txt", "\n".join(rows) + "\n")

    if single is not None:
        return single[1].encode("utf-8"), "txt"
    return buf.getvalue(), "zip"
