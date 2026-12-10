"""
Enriquece la campaña ``colombia_2026_08_10`` con el flatfile oficial CEER
publicado en el repo ArtetaResearchGroup/Choco-2026-GM-Records-and-ShakeMaps
(v1.0, 95 estaciones tabuladas, 89 con AT2 subidos).

Acciones por ejecución (idempotente por ``name``):

1. Lee ``colombia_library/Electronic_flatfile_RotD50_CEER_2026.csv``.
2. Para cada estación del flatfile:
     a. Si ya existe en BD (por ``station`` o por alias/coords) → enriquece
        ``metadata_json`` con PGA/PGV/Arias/Rrup/Repi/Rhyp/Sa_RotD50/Soil_Class
        y marca ``station_code_ceer`` cuando el nombre canónico difiere.
     b. Si NO existe y hay AT2 en ``colombia_library/<REGION>/`` → crea
        registros EW/NS (parsing CEER diferido vía ``source_file``).
     c. Si NO existe y NO hay AT2 → crea un registro ``flatfile_only=True``
        (solo espectro tabulado + metadatos CEER). Sin señal cruda.
3. Completa CPER5_NS si falta.

Alias Manizales (coords idénticas en el flatfile):
    Cable             ↔ MUCC
    Infi_Profundo     ↔ MINFD
    Infi_Superficial  ↔ MINFS
    La_Nubia          ↔ MUCN
    Niza              ↔ NIZA
    Palermo           ↔ CPALE
    Palogrande        ↔ MUCP

Uso (dentro del container):
    docker exec -it saas_performancelabs-worker-1 \
        python /app/scripts/update_colombia_2026_08_10_ceer.py --apply

    docker exec saas_performancelabs-worker-1 \
        python /app/scripts/update_colombia_2026_08_10_ceer.py --dry-run
"""
from __future__ import annotations

import argparse
import csv
import math
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_API_DIR = _HERE.parent
if str(_API_DIR) not in sys.path:
    sys.path.insert(0, str(_API_DIR))

from app.db import SessionLocal  # noqa: E402
from app.models import GroundMotionRecord, User  # noqa: E402
from app.engine.building.at2_parser import parse_at2_ceer  # noqa: E402

CAMPAIGN = "colombia_2026_08_10"
CAMPAIGN_LABEL = "Sismo San José del Palmar (10-ago-2026)"
EVENT_DATE = "2026-08-10"
EVENT_NAME = "San José del Palmar"

LIBRARY_DIR = _API_DIR / "colombia_library"
FLATFILE = LIBRARY_DIR / "Electronic_flatfile_RotD50_CEER_2026.csv"

# Nombre legacy (en BD) → código CEER (en flatfile). Verificado por coords.
ALIAS_LEGACY_TO_CEER: dict[str, str] = {
    "Cable":            "MUCC",
    "Infi_Profundo":    "MINFD",
    "Infi_Superficial": "MINFS",
    "La_Nubia":         "MUCN",
    "Niza":             "NIZA",
    "Palermo":          "CPALE",
    "Palogrande":       "MUCP",
}
ALIAS_CEER_TO_LEGACY: dict[str, str] = {v: k for k, v in ALIAS_LEGACY_TO_CEER.items()}

# Cuando creamos registros flatfile-only, asignamos región por proximidad geográfica.
# Centros aproximados (lat, lon) y radio en grados ≈ (111 km × deg).
REGION_CENTERS: list[tuple[str, float, float, float]] = [
    ("CALI",      3.44, -76.52, 0.25),   # ~28 km
    ("MANIZALES", 5.07, -75.52, 0.20),
    ("PEREIRA",   4.82, -75.70, 0.25),
]


def _infer_region(lat: float, lon: float) -> str:
    """Asigna región por cercanía a los centros Cali/Manizales/Pereira. SGC fallback."""
    best: tuple[str, float] | None = None
    for name, clat, clon, _ in REGION_CENTERS:
        d = math.hypot(lat - clat, lon - clon)
        if best is None or d < best[1]:
            best = (name, d)
    if best is not None:
        name, d = best
        for n, _, _, r in REGION_CENTERS:
            if n == name and d <= r:
                return name
    return "SGC"


# Columnas Sa_RotD50 en el flatfile: valor en g a periodo T [s].
SA_COLUMNS: list[tuple[float, str]] = [
    (0.020, "Sa_RotD50_T_0.020_s_g"),
    (0.030, "Sa_RotD50_T_0.030_s_g"),
    (0.050, "Sa_RotD50_T_0.050_s_g"),
    (0.075, "Sa_RotD50_T_0.075_s_g"),
    (0.100, "Sa_RotD50_T_0.100_s_g"),
    (0.150, "Sa_RotD50_T_0.150_s_g"),
    (0.200, "Sa_RotD50_T_0.200_s_g"),
    (0.250, "Sa_RotD50_T_0.250_s_g"),
    (0.300, "Sa_RotD50_T_0.300_s_g"),
    (0.400, "Sa_RotD50_T_0.400_s_g"),
    (0.500, "Sa_RotD50_T_0.500_s_g"),
    (0.750, "Sa_RotD50_T_0.750_s_g"),
    (0.780, "Sa_RotD50_T_0.780_s_g"),
    (1.000, "Sa_RotD50_T_1.000_s_g"),
    (1.500, "Sa_RotD50_T_1.500_s_g"),
    (2.000, "Sa_RotD50_T_2.000_s_g"),
    (3.000, "Sa_RotD50_T_3.000_s_g"),
    (4.000, "Sa_RotD50_T_4.000_s_g"),
    (5.000, "Sa_RotD50_T_5.000_s_g"),
    (7.500, "Sa_RotD50_T_7.500_s_g"),
    (10.000, "Sa_RotD50_T_10.000_s_g"),
]


def _f(v: str | None) -> float | None:
    if v in (None, "", "-"):
        return None
    try:
        return float(v)
    except ValueError:
        return None


def _soil_clean(raw: str | None) -> str | None:
    """Soil_Class del flatfile: '999' = desconocido; S1..S6 = NSR-10."""
    if raw is None:
        return None
    r = raw.strip()
    if r in ("", "999", "-"):
        return None
    return r


def _ceer_enrichment(row: dict[str, str]) -> dict:
    """Extrae los campos CEER (Rrup/PGA/Sa_RotD50/...) de una fila del flatfile."""
    sa_rotd50: list[list[float]] = []
    for T, col in SA_COLUMNS:
        v = _f(row.get(col))
        if v is not None:
            sa_rotd50.append([T, v])
    return {
        "ceer_latitude":   _f(row.get("Latitude_deg")),
        "ceer_longitude":  _f(row.get("Longitude_deg")),
        "ceer_repi_km":    _f(row.get("Repi_km")),
        "ceer_rhyp_km":    _f(row.get("Rhyp_km")),
        "ceer_rrup_km":    _f(row.get("Rrup_km")),
        "ceer_pga_rotd50_g": _f(row.get("PGA_RotD50_g")),
        "ceer_pgv_cm_s":   _f(row.get("PGV_cm_s")),
        "ceer_arias_m_s":  _f(row.get("AI_m_s")),
        "ceer_soil_class": _soil_clean(row.get("Soil_Class")),
        "ceer_sa_rotd50":  sa_rotd50 if sa_rotd50 else None,
    }


def _find_at2_pair(station_ceer: str) -> dict[str, Path]:
    """Busca <STATION>_{EW,NS}.AT2 en CALI/, MANIZALES/, PEREIRA/, SGC/.

    Devuelve dict{component: path} con las que existan. El código CEER se
    prueba tal cual y también vía ALIAS (p.ej. buscar MUCC bajo 'Cable_*.AT2')
    para absorber los archivos legacy ya presentes en el repo.
    """
    out: dict[str, Path] = {}
    legacy_name = ALIAS_CEER_TO_LEGACY.get(station_ceer)
    for region_dir in LIBRARY_DIR.iterdir():
        if not region_dir.is_dir():
            continue
        for comp in ("EW", "NS"):
            for candidate_name in (station_ceer, legacy_name):
                if candidate_name is None:
                    continue
                p = region_dir / f"{candidate_name}_{comp}.AT2"
                if p.exists():
                    out[comp] = p
                    break
    return out


def _station_canonical_name(station_ceer: str) -> str:
    """Nombre canónico en BD para una estación.

    - Si tiene legacy equivalente ya cargado (ej. MUCC → Cable), se conserva
      el legacy como canónico para no romper enlaces/UX previos.
    - Si no, se usa el código CEER.
    """
    return ALIAS_CEER_TO_LEGACY.get(station_ceer, station_ceer)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--apply", action="store_true", help="persiste cambios")
    ap.add_argument("--owner-email", default="vidalesfrankdaniel@gmail.com")
    args = ap.parse_args()

    if not args.apply and not args.dry_run:
        print("Debes pasar --apply o --dry-run")
        return 2
    dry = args.dry_run

    if not FLATFILE.exists():
        print(f"ERROR: no se encuentra el flatfile en {FLATFILE}")
        return 1

    db = SessionLocal()
    owner = db.query(User).filter(User.email == args.owner_email).first()
    if owner is None:
        owner = db.query(User).order_by(User.id).first()
        if owner is None:
            print("ERROR: no hay ningún User en la BD.")
            return 1
        print(f"[warn] owner {args.owner_email} no existe; uso {owner.email}")
    owner_id = owner.id

    # Índice de registros existentes por nombre canónico (pre-carga).
    # No podemos filtrar por JSON en SQLAlchemy genérico (modelo usa JSON, no
    # JSONB); cargamos todo y filtramos en Python.
    recs_by_name: dict[str, GroundMotionRecord] = {}
    for r in db.query(GroundMotionRecord).all():
        md = r.metadata_json or {}
        if md.get("campaign") == CAMPAIGN:
            recs_by_name[r.name] = r

    stats = {
        "flatfile_rows": 0,
        "enriched":      0,
        "created_at2":   0,
        "created_flatfile_only": 0,
        "no_change":     0,
        "errors":        [],
    }

    with FLATFILE.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            stations_ceer = (row.get("StationCode") or "").strip()
            if not stations_ceer:
                continue
            stats["flatfile_rows"] += 1

            lat = _f(row.get("Latitude_deg"))
            lon = _f(row.get("Longitude_deg"))
            if lat is None or lon is None:
                stats["errors"].append(f"{stations_ceer}: sin coords; omito.")
                continue

            canonical = _station_canonical_name(stations_ceer)
            enrichment = _ceer_enrichment(row)
            at2_pair = _find_at2_pair(stations_ceer)

            # Caso A: enriquece componentes existentes con nombre canónico.
            existing_components: set[str] = set()
            for comp in ("EW", "NS"):
                rec_name = f"{canonical}_{comp}"
                rec = recs_by_name.get(rec_name)
                if rec is None:
                    continue
                existing_components.add(comp)
                md = dict(rec.metadata_json or {})
                before = dict(md)
                md.update(enrichment)
                if stations_ceer != canonical:
                    md["station_code_ceer"] = stations_ceer
                if md != before:
                    rec.metadata_json = md
                    if not dry:
                        db.add(rec)
                    stats["enriched"] += 1

            # Caso B: hay AT2 disponibles para componentes que NO existen aún
            # (cubre estaciones nuevas Y pares incompletos como CPER5_NS).
            if at2_pair:
                region_guess = _infer_region(lat, lon)
                for comp, path in at2_pair.items():
                    if comp in existing_components:
                        continue
                    rec_name = f"{canonical}_{comp}"
                    if rec_name in recs_by_name:
                        continue
                    try:
                        dt_s, ag = parse_at2_ceer(path)
                    except Exception as e:  # noqa: BLE001
                        stats["errors"].append(f"{path}: parse_at2 {e}")
                        continue
                    n_samples = int(len(ag))
                    duration = round(n_samples * dt_s, 3)
                    md = {
                        "campaign":       CAMPAIGN,
                        "campaign_label": CAMPAIGN_LABEL,
                        "region":         region_guess,
                        "station":        canonical,
                        "component":      comp,
                        "soil_class":     _soil_clean(row.get("Soil_Class")),
                        "latitude":       lat,
                        "longitude":      lon,
                        "event_date":     EVENT_DATE,
                        "event_name":     EVENT_NAME,
                        "source_format":  "CEER",
                        **enrichment,
                    }
                    if stations_ceer != canonical:
                        md["station_code_ceer"] = stations_ceer
                    new_rec = GroundMotionRecord(
                        name=rec_name,
                        source_file=str(path),
                        raw_data_path=None,
                        dt=float(dt_s),
                        n_samples=n_samples,
                        duration=duration,
                        acc_unit_original="g",
                        metadata_json=md,
                        owner_id=owner_id,
                    )
                    if not dry:
                        db.add(new_rec)
                    recs_by_name[rec_name] = new_rec
                    stats["created_at2"] += 1

            # Caso C: NO existe (ningún componente) y no hay AT2 → flatfile-only.
            if not existing_components and not at2_pair:
                region_guess = _infer_region(lat, lon)
                rec_name = f"{canonical}_RotD50"  # No hay EW/NS; es RotD50 combinado.
                if rec_name in recs_by_name:
                    stats["no_change"] += 1
                else:
                    md = {
                        "campaign":       CAMPAIGN,
                        "campaign_label": CAMPAIGN_LABEL,
                        "region":         region_guess,
                        "station":        canonical,
                        "component":      "RotD50",
                        "soil_class":     _soil_clean(row.get("Soil_Class")),
                        "latitude":       lat,
                        "longitude":      lon,
                        "event_date":     EVENT_DATE,
                        "event_name":     EVENT_NAME,
                        "source_format":  "CEER_FLATFILE",
                        "flatfile_only":  True,
                        **enrichment,
                    }
                    if stations_ceer != canonical:
                        md["station_code_ceer"] = stations_ceer
                    new_rec = GroundMotionRecord(
                        name=rec_name,
                        source_file=None,
                        raw_data_path=None,
                        dt=None,
                        n_samples=None,
                        duration=None,
                        acc_unit_original=None,
                        metadata_json=md,
                        owner_id=owner_id,
                    )
                    if not dry:
                        db.add(new_rec)
                    recs_by_name[rec_name] = new_rec
                    stats["created_flatfile_only"] += 1

    if not dry:
        db.commit()
    db.close()

    print("=" * 60)
    print(f"Filas flatfile:                {stats['flatfile_rows']}")
    print(f"Registros enriquecidos:        {stats['enriched']}")
    print(f"Registros creados (con AT2):   {stats['created_at2']}")
    print(f"Registros creados (flatfile):  {stats['created_flatfile_only']}")
    print(f"Sin cambios:                   {stats['no_change']}")
    print(f"Errores:                       {len(stats['errors'])}")
    for e in stats["errors"][:20]:
        print(f"  - {e}")
    if len(stats["errors"]) > 20:
        print(f"  ... y {len(stats['errors']) - 20} más")
    print("=" * 60)
    if dry:
        print("** DRY RUN — nada persistido **")
    return 0


if __name__ == "__main__":
    sys.exit(main())
