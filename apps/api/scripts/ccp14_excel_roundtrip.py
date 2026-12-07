"""Roundtrip Excel para calibracion CCP-14.

Workflow:
  1. python apps/api/scripts/ccp14_excel_roundtrip.py --export
     -> escribe ccp14_ciudades.xlsx en el Escritorio del usuario.
  2. Frank abre el Excel, edita las columnas 'Region PGA', 'Region Ss',
     'Region S1' con el numero de region de cada mapa (del 1 al N). Guarda y cierra.
  3. python apps/api/scripts/ccp14_excel_roundtrip.py --import
     -> lee el xlsx, hace lookup region -> valor y actualiza ccp14_cities_seed.json.

Caracteristicas del Excel:
  - Hoja "Ciudades" con filas de datos + dropdowns de validacion (solo acepta
    numeros validos de region).
  - Hoja "Referencia" con las 3 tablas region -> valor del CCP-14.
  - Filas pre-llenadas con las regiones ya conocidas (Medellin calibrado).
  - Celdas resaltadas: verde si _calibrado, amarillo si pendiente.
  - Freeze panes en la fila 2.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation


SEED_PATH = (Path(__file__).resolve().parents[3]
             / "packages" / "engine" / "src" / "engine" / "seismic"
             / "ccp14_cities_seed.json")

# Tabla region -> valor (indice 0 = region 1)
ZONE_VALUES: dict[str, list[float]] = {
    "PGA": [0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50, 0.55],
    "Ss":  [0.10, 0.20, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.90, 1.00, 1.10, 1.20, 1.30],
    "S1":  [0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60, 0.65, 0.70, 0.75],
}
MAP_RANGE: dict[str, tuple[int, int]] = {
    "PGA": (1, 11), "Ss": (1, 13), "S1": (1, 15),
}


def _default_xlsx_path() -> Path:
    """Escritorio del usuario en Windows; ~/Desktop en otros OS."""
    desktop = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop"
    if not desktop.exists():
        desktop = Path.home() / "Desktop"
    desktop.mkdir(parents=True, exist_ok=True)
    return desktop / "ccp14_ciudades.xlsx"


def _value_from_region(map_name: str, region: int) -> float:
    lo, hi = MAP_RANGE[map_name]
    if not (lo <= region <= hi):
        raise ValueError(f"Region {region} fuera de rango [{lo},{hi}] para {map_name}")
    return ZONE_VALUES[map_name][region - 1]


def _region_from_value(map_name: str, value: float) -> int | None:
    """Si el valor coincide exactamente con uno de la tabla, retorna la region."""
    vals = ZONE_VALUES[map_name]
    for i, v in enumerate(vals):
        if abs(v - value) < 1e-6:
            return i + 1
    return None


def export_xlsx(path: Path) -> None:
    payload = json.loads(SEED_PATH.read_text(encoding="utf-8"))
    muns = payload["municipios"]

    wb = Workbook()

    # === Hoja 1: Ciudades ===
    ws = wb.active
    ws.title = "Ciudades"

    headers = [
        "Key", "Nombre", "Departamento", "DANE", "Lat", "Lon",
        "Region PGA (1-11)", "Region Ss (1-13)", "Region S1 (1-15)",
        "PGA actual", "Ss actual", "S1 actual",
        "Calibrado",
    ]
    ws.append(headers)

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="2C3E50", end_color="2C3E50", fill_type="solid")
    center = Alignment(horizontal="center", vertical="center")
    thin = Side(border_style="thin", color="D5D9E0")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    for col in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center
        cell.border = border

    yellow_fill = PatternFill(start_color="FFF9C4", end_color="FFF9C4", fill_type="solid")
    green_fill  = PatternFill(start_color="C8E6C9", end_color="C8E6C9", fill_type="solid")

    # Filas de datos
    row = 2
    for key, m in muns.items():
        regs = m.get("_regiones", {})
        calibrado = bool(m.get("_calibrado"))

        # si no hay _regiones pero los valores existen, intenta inferir la region
        reg_pga = regs.get("PGA") or _region_from_value("PGA", m.get("PGA", 0))
        reg_ss  = regs.get("Ss")  or _region_from_value("Ss",  m.get("Ss", 0))
        reg_s1  = regs.get("S1")  or _region_from_value("S1",  m.get("S1", 0))

        data = [
            key, m["nombre"], m["departamento"], m.get("code_dane", ""),
            m.get("lat"), m.get("lon"),
            reg_pga, reg_ss, reg_s1,
            m["PGA"], m["Ss"], m["S1"],
            "SI" if calibrado else "",
        ]
        for col, val in enumerate(data, start=1):
            cell = ws.cell(row=row, column=col, value=val)
            cell.border = border
            if col in (7, 8, 9):  # columnas editables
                cell.alignment = center
                cell.fill = green_fill if calibrado else yellow_fill
            elif col in (10, 11, 12):  # valores calculados (solo referencia)
                cell.alignment = center
                cell.font = Font(italic=True, color="808080")
            elif col == 13:
                cell.alignment = center
        row += 1

    # Anchos
    widths = [22, 22, 20, 8, 10, 10, 18, 18, 18, 11, 11, 11, 10]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w

    # Freeze panes en la fila 2
    ws.freeze_panes = "A2"

    # Data validation: dropdowns para las 3 columnas de region
    max_row = row - 1
    for col_letter, (mp, (lo, hi)) in zip(["G", "H", "I"], MAP_RANGE.items()):
        dv = DataValidation(
            type="whole", operator="between", formula1=str(lo), formula2=str(hi),
            allow_blank=True, showDropDown=False,
            errorTitle=f"Region {mp} invalida",
            error=f"Debe estar entre {lo} y {hi}",
            promptTitle=f"Region {mp}",
            prompt=f"Numero de region del mapa {mp} (del {lo} al {hi})",
        )
        dv.add(f"{col_letter}2:{col_letter}{max_row}")
        ws.add_data_validation(dv)

    # === Hoja 2: Referencia (tablas region -> valor) ===
    ws2 = wb.create_sheet("Referencia")
    ws2.append(["Mapa", "Region", "Valor (g)"])
    for col in range(1, 4):
        cell = ws2.cell(row=1, column=col)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center
    r = 2
    for mp, vals in ZONE_VALUES.items():
        for i, v in enumerate(vals, 1):
            ws2.append([mp, i, v])
            for col in range(1, 4):
                ws2.cell(row=r, column=col).alignment = center
            r += 1
    for i, w in enumerate([10, 10, 12], 1):
        ws2.column_dimensions[get_column_letter(i)].width = w
    ws2.freeze_panes = "A2"

    # === Hoja 3: Instrucciones ===
    ws3 = wb.create_sheet("Instrucciones", 0)
    instrucciones = [
        ["Calibracion CCP-14 — Ciudades"],
        [""],
        ["1. Ve a la hoja 'Ciudades'."],
        ["2. Para cada ciudad, abre los 3 mapas del CCP-14 (Figs 3.10.2.1-1/2/3)."],
        ["3. Identifica la REGION (el numero # dentro del contorno que encierra la ciudad)."],
        ["4. Escribe el numero en las columnas 'Region PGA', 'Region Ss', 'Region S1'."],
        ["5. Las columnas 'PGA actual / Ss actual / S1 actual' son SOLO INFORMATIVAS —"],
        ["   se recalculan automaticamente al importar."],
        [""],
        ["Rango valido de region (la hoja 'Referencia' tiene la tabla region->valor):"],
        ["   PGA: 1-11   |   Ss: 1-13   |   S1: 1-15"],
        [""],
        ["Celdas resaltadas:"],
        ["   AMARILLO = pendiente de calibrar"],
        ["   VERDE    = ya calibrada en una iteracion anterior"],
        [""],
        ["Cuando termines: guarda y cierra el archivo. Despues ejecuta:"],
        ["   python apps/api/scripts/ccp14_excel_roundtrip.py --import"],
        [""],
        ["El import valida cada region, hace el lookup region->valor y actualiza"],
        ["packages/engine/src/engine/seismic/ccp14_cities_seed.json con los valores."],
    ]
    for row_data in instrucciones:
        ws3.append(row_data)
    ws3.cell(row=1, column=1).font = Font(bold=True, size=14)
    ws3.column_dimensions["A"].width = 100

    wb.save(path)
    print(f"[OK] Excel exportado: {path}")
    print(f"     {sum(1 for m in muns.values() if m.get('_calibrado'))}/{len(muns)} ciudades ya calibradas.")
    print(f"     Edita las columnas 'Region PGA/Ss/S1', guarda y corre:")
    print(f"       python apps/api/scripts/ccp14_excel_roundtrip.py --import")


def import_xlsx(path: Path) -> None:
    if not path.exists():
        raise SystemExit(f"No encuentro {path}. Corre primero --export.")

    wb = load_workbook(path, data_only=True)
    if "Ciudades" not in wb.sheetnames:
        raise SystemExit("El Excel no tiene la hoja 'Ciudades'.")
    ws = wb["Ciudades"]

    payload = json.loads(SEED_PATH.read_text(encoding="utf-8"))
    muns = payload["municipios"]

    actualizadas = 0
    sin_cambio = 0
    errores: list[str] = []

    for row in ws.iter_rows(min_row=2, values_only=True):
        key = row[0]
        if not key or not isinstance(key, str):
            continue
        if key not in muns:
            errores.append(f"  key '{key}' no existe en el seed — ignorada")
            continue

        reg_pga, reg_ss, reg_s1 = row[6], row[7], row[8]
        if reg_pga is None or reg_ss is None or reg_s1 is None:
            sin_cambio += 1
            continue

        try:
            reg_pga, reg_ss, reg_s1 = int(reg_pga), int(reg_ss), int(reg_s1)
        except (TypeError, ValueError):
            errores.append(f"  {key}: regiones no son enteros — ignorada")
            continue

        try:
            new_pga = _value_from_region("PGA", reg_pga)
            new_ss  = _value_from_region("Ss",  reg_ss)
            new_s1  = _value_from_region("S1",  reg_s1)
        except ValueError as e:
            errores.append(f"  {key}: {e}")
            continue

        m = muns[key]
        changed = (m["PGA"] != new_pga or m["Ss"] != new_ss or m["S1"] != new_s1
                   or m.get("_regiones", {}) != {"PGA": reg_pga, "Ss": reg_ss, "S1": reg_s1}
                   or not m.get("_calibrado"))
        if changed:
            m["PGA"] = new_pga
            m["Ss"]  = new_ss
            m["S1"]  = new_s1
            m["_regiones"]  = {"PGA": reg_pga, "Ss": reg_ss, "S1": reg_s1}
            m["_calibrado"] = True
            actualizadas += 1
            print(f"  {key:22s} regs {reg_pga:>2}/{reg_ss:>2}/{reg_s1:>2}  "
                  f"-> PGA={new_pga}  Ss={new_ss}  S1={new_s1}")
        else:
            sin_cambio += 1

    # Actualiza _meta
    total = len(muns)
    cal = sum(1 for m in muns.values() if m.get("_calibrado"))
    payload["_meta"]["estado"] = (
        f"SEED calibrado: {cal}/{total} ciudades con _calibrado=true."
    )

    SEED_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"\n[OK] {actualizadas} ciudades actualizadas.")
    if sin_cambio:
        print(f"     {sin_cambio} ciudades sin cambios (regiones vacias o iguales).")
    if errores:
        print(f"\nErrores/advertencias:")
        for e in errores:
            print(e)
    print(f"\nSeed actualizado: {SEED_PATH}")
    print(f"Calibradas: {cal}/{total}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--export", action="store_true", help="Exportar Excel al escritorio")
    g.add_argument("--import", dest="import_", action="store_true", help="Importar Excel editado")
    p.add_argument("--path", type=Path, help="Ruta custom del xlsx (default: escritorio)")
    args = p.parse_args()

    xlsx_path = args.path or _default_xlsx_path()
    if args.export:
        export_xlsx(xlsx_path)
    else:
        import_xlsx(xlsx_path)


if __name__ == "__main__":
    main()
