"""Calibrador CLI de las ciudades seed CCP-14.

Workflow:
  - Para cada ciudad del seed, pide al usuario la REGION (#) donde cae en cada
    uno de los 3 mapas (PGA, Ss, S1).
  - Hace lookup automatico region -> valor via la tabla ZONE_VALUES del codigo.
  - Marca la ciudad como _calibrado=true y guarda las regiones elegidas.
  - Permite saltar ciudades (ENTER sin datos) o salir (q) en cualquier momento.

Uso:
    python apps/api/scripts/ccp14_calibrate_cities.py            # modo interactivo
    python apps/api/scripts/ccp14_calibrate_cities.py --city medellin   # solo una
    python apps/api/scripts/ccp14_calibrate_cities.py --only-pending    # salta las ya calibradas
    python apps/api/scripts/ccp14_calibrate_cities.py --report          # muestra estado actual sin pedir inputs
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

SEED_PATH = (Path(__file__).resolve().parents[3]
             / "packages" / "engine" / "src" / "engine" / "seismic"
             / "ccp14_cities_seed.json")

# Valores de cada region, por mapa (CCP-14 Figs 3.10.2.1-1/2/3).
ZONE_VALUES: dict[str, list[float]] = {
    # indice 0 corresponde a region 1, indice 1 a region 2, etc.
    "PGA": [0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50, 0.55],
    "Ss":  [0.10, 0.20, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.90, 1.00, 1.10, 1.20, 1.30],
    "S1":  [0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60, 0.65, 0.70, 0.75],
}
MAP_RANGE: dict[str, tuple[int, int]] = {
    "PGA": (1, 11),
    "Ss":  (1, 13),
    "S1":  (1, 15),
}


def _value_from_region(map_name: str, region: int) -> float:
    lo, hi = MAP_RANGE[map_name]
    if not (lo <= region <= hi):
        raise ValueError(f"Region {region} fuera de rango valido [{lo},{hi}] para mapa {map_name}")
    return ZONE_VALUES[map_name][region - 1]


def _load() -> dict:
    with open(SEED_PATH, encoding="utf-8") as f:
        return json.load(f)


def _save(payload: dict) -> None:
    with open(SEED_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)


def _report(payload: dict) -> None:
    muns = payload["municipios"]
    calibradas = [k for k, m in muns.items() if m.get("_calibrado")]
    pendientes = [k for k, m in muns.items() if not m.get("_calibrado")]
    print(f"\n=== REPORTE DE CALIBRACION ===")
    print(f"  Calibradas: {len(calibradas)} / {len(muns)}")
    print(f"  Pendientes: {len(pendientes)}\n")

    print(f"{'Ciudad':<22}{'Dep':<18}{'PGA':>6}{'Ss':>6}{'S1':>6}  {'Regs(PGA/Ss/S1)':<16}  Calib")
    print("-" * 95)
    for key, m in muns.items():
        regs = m.get("_regiones", {})
        regs_str = (f"{regs.get('PGA','-')}/{regs.get('Ss','-')}/{regs.get('S1','-')}"
                    if regs else "-/-/-")
        mark = "SI" if m.get("_calibrado") else "- "
        print(f"{m['nombre']:<22}{m['departamento'][:17]:<18}"
              f"{m['PGA']:>6.2f}{m['Ss']:>6.2f}{m['S1']:>6.2f}  {regs_str:<16}  {mark}")


def _ask_region(map_name: str, current_region: int | None) -> int | None:
    lo, hi = MAP_RANGE[map_name]
    cur = f" [actual: {current_region}]" if current_region is not None else ""
    prompt = f"  Region en mapa {map_name} ({lo}-{hi}){cur}: "
    while True:
        raw = input(prompt).strip()
        if raw == "":
            return current_region
        if raw.lower() in ("q", "quit", "exit"):
            return None
        try:
            n = int(raw)
            if lo <= n <= hi:
                return n
            print(f"    fuera de rango [{lo},{hi}], intenta de nuevo.")
        except ValueError:
            print("    valor invalido (debe ser entero), intenta de nuevo.")


def calibrate_city(key: str, mun: dict) -> bool:
    """Calibra una ciudad. Retorna True si se guardo cambio, False si skip/quit."""
    print(f"\n--- {mun['nombre']} ({mun['departamento']}) ---")
    print(f"    coord (lat, lon) = ({mun['lat']}, {mun['lon']})")
    print(f"    valores actuales: PGA={mun['PGA']}  Ss={mun['Ss']}  S1={mun['S1']}")
    cur_regs = mun.get("_regiones", {})
    regs: dict[str, int] = {}
    for mp in ("PGA", "Ss", "S1"):
        r = _ask_region(mp, cur_regs.get(mp))
        if r is None:
            print("  (saltada o quit)")
            return False
        regs[mp] = r
    # calcular valores
    mun["PGA"] = _value_from_region("PGA", regs["PGA"])
    mun["Ss"]  = _value_from_region("Ss",  regs["Ss"])
    mun["S1"]  = _value_from_region("S1",  regs["S1"])
    mun["_regiones"]  = regs
    mun["_calibrado"] = True
    print(f"    => PGA={mun['PGA']}  Ss={mun['Ss']}  S1={mun['S1']}  (regs {regs['PGA']}/{regs['Ss']}/{regs['S1']})")
    return True


def interactive(only_pending: bool, only_city: str | None) -> None:
    payload = _load()
    muns = payload["municipios"]

    keys = [only_city] if only_city else list(muns.keys())
    if only_city and only_city not in muns:
        raise SystemExit(f"Ciudad '{only_city}' no existe en el seed.")

    print("\n*** CALIBRADOR CCP-14 — llena la region de cada ciudad en cada mapa ***")
    print("    ENTER sin dato = mantiene el valor actual")
    print("    'q' en cualquier campo = sale y guarda lo hecho hasta aqui\n")
    print("    Tabla de regiones -> valores:")
    for m, vals in ZONE_VALUES.items():
        rng = ", ".join(f"{i+1}->{v}" for i, v in enumerate(vals))
        print(f"      {m}: {rng}")

    cambios = 0
    for key in keys:
        mun = muns[key]
        if only_pending and mun.get("_calibrado"):
            continue
        if not calibrate_city(key, mun):
            # quit o skip
            if input("  continuar con la siguiente? [Y/n] ").strip().lower() == "n":
                break
            continue
        cambios += 1
        # autosave cada ciudad para no perder trabajo
        _save(payload)

    _save(payload)
    print(f"\n{cambios} ciudades calibradas y guardadas en:\n  {SEED_PATH}")
    calibradas = sum(1 for m in muns.values() if m.get("_calibrado"))
    print(f"\nEstado: {calibradas} / {len(muns)} ciudades con _calibrado=true.")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--city", help="Calibrar una ciudad especifica por su key")
    p.add_argument("--only-pending", action="store_true", help="Saltar ciudades ya calibradas")
    p.add_argument("--report", action="store_true", help="Solo mostrar estado actual")
    args = p.parse_args()

    payload = _load()
    if args.report:
        _report(payload)
    else:
        interactive(args.only_pending, args.city)
        _report(_load())


if __name__ == "__main__":
    main()
