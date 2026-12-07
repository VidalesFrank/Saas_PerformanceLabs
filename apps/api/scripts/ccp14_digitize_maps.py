"""Herramienta interactiva para digitalizar los mapas de zonificación CCP-14.

Workflow (por cada mapa — PGA, Ss, S1):
  1. Carga la imagen PNG del mapa (extraida del CCP-14 Seccion 3.10).
  2. Pide 4 clicks sobre intersecciones de la grilla lat/lon -> calcula
     la transformacion affine pixel -> (lat, lon) via minimos cuadrados.
  3. Entra en modo "digitalizar polígono": para cada zona (1, 2, 3, ...)
     el usuario traza el contorno de la region con clicks, cerrando con
     la tecla ENTER. Guarda como GeoJSON polygon.
  4. Cruza cada municipio del catalogo NSR-10 (con lat/lon) contra los
     polígonos -> asigna el valor de PGA/Ss/S1 correspondiente.
  5. Exporta un JSON extendido para ccp14_cities_seed.json.

Uso:
    python apps/api/scripts/ccp14_digitize_maps.py --map PGA
    python apps/api/scripts/ccp14_digitize_maps.py --map Ss
    python apps/api/scripts/ccp14_digitize_maps.py --map S1
    python apps/api/scripts/ccp14_digitize_maps.py --merge   # combinar los 3 outputs en seed JSON

Requisitos:
    pip install matplotlib shapely numpy
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

# Rutas por defecto
REF_DIR  = Path(__file__).resolve().parents[1] / "references" / "ccp14"
ENGINE_DIR = Path(__file__).resolve().parents[2] / "packages" / "engine" / "src" / "engine" / "seismic"
MAP_FILES = {
    "PGA": REF_DIR / "fig_3_10_2_1_1_PGA.png",
    "Ss":  REF_DIR / "fig_3_10_2_1_2_Ss.png",
    "S1":  REF_DIR / "fig_3_10_2_1_3_S1.png",
}
OUT_DIR = REF_DIR / "digitized"
OUT_DIR.mkdir(exist_ok=True)

# Valores de las zonas segun la leyenda de cada mapa (Fig 3.10.2.1-1/2/3)
ZONE_VALUES: dict[str, list[tuple[int, float]]] = {
    "PGA": [
        (1, 0.05), (2, 0.10), (3, 0.15), (4, 0.20), (5, 0.25), (6, 0.30),
        (7, 0.35), (8, 0.40), (9, 0.45), (10, 0.50), (11, 0.55),
    ],
    "Ss": [
        (1, 0.10), (2, 0.20), (3, 0.30), (4, 0.40), (5, 0.50), (6, 0.60), (7, 0.70),
        (8, 0.80), (9, 0.90), (10, 1.00), (11, 1.10), (12, 1.20), (13, 1.30),
    ],
    "S1": [
        (1, 0.05), (2, 0.10), (3, 0.15), (4, 0.20), (5, 0.25), (6, 0.30), (7, 0.35),
        (8, 0.40), (9, 0.45), (10, 0.50), (11, 0.55), (12, 0.60), (13, 0.65),
        (14, 0.70), (15, 0.75),
    ],
}


def _affine_from_anchors(
    anchors_px: list[tuple[float, float]],
    anchors_ll: list[tuple[float, float]],
) -> np.ndarray:
    """Minimos cuadrados para hallar [a b c; d e f] tal que
    (lon, lat)^T = A·(x, y, 1)^T donde (x,y) son coordenadas en pixeles."""
    n = len(anchors_px)
    assert n >= 3, "Se requieren al menos 3 anchors georreferencia."
    A = np.zeros((2 * n, 6))
    b = np.zeros(2 * n)
    for i, ((x, y), (lon, lat)) in enumerate(zip(anchors_px, anchors_ll)):
        A[2 * i]     = [x, y, 1, 0, 0, 0]
        A[2 * i + 1] = [0, 0, 0, x, y, 1]
        b[2 * i]     = lon
        b[2 * i + 1] = lat
    coef, *_ = np.linalg.lstsq(A, b, rcond=None)
    return coef.reshape(2, 3)


def _apply_affine(M: np.ndarray, pts_px: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Aplica la transformada pixel -> (lon, lat)."""
    out = []
    for x, y in pts_px:
        lon = M[0, 0] * x + M[0, 1] * y + M[0, 2]
        lat = M[1, 0] * x + M[1, 1] * y + M[1, 2]
        out.append((lon, lat))
    return out


def digitize_map(map_name: str) -> None:
    """Interfaz interactiva con matplotlib para digitalizar un mapa."""
    try:
        import matplotlib.pyplot as plt
        from matplotlib.image import imread
    except ImportError as exc:
        raise SystemExit("matplotlib no instalado. Ejecuta: pip install matplotlib shapely") from exc

    img_path = MAP_FILES[map_name]
    if not img_path.exists():
        raise SystemExit(f"No encuentro {img_path}. Extrae los PNG con ccp14_extract_pdf_figures.py.")

    img = imread(img_path)
    zones = ZONE_VALUES[map_name]

    # ----- Fase 1: georreferenciacion ---------------------------------------
    print("\n=== GEORREFERENCIACION ===")
    print(f"Mapa: {map_name}  |  Imagen: {img_path.name}  ({img.shape[1]}×{img.shape[0]} px)")
    print("\nClick sobre AL MENOS 4 intersecciones conocidas de la grilla lat/lon,")
    print("luego para cada click ingresa (lon, lat) en la consola.")
    print("Recuerda: las longitudes en Colombia son NEGATIVAS (W).")
    print("Ejemplo clasico para Colombia:")
    print("  - esquina SW: (-80, 0)  |  esquina SE: (-66, 0)")
    print("  - esquina NW: (-80, 12) |  esquina NE: (-66, 12)")
    print("Cierra la ventana para continuar al Fase 2.\n")

    fig, ax = plt.subplots(figsize=(10, 12))
    ax.imshow(img)
    ax.set_title(f"[{map_name}] Click sobre intersecciones de grilla (>=4)")
    anchors_px: list[tuple[float, float]] = []
    anchors_ll: list[tuple[float, float]] = []

    def on_click_anchor(event):
        if event.inaxes != ax or event.button != 1:
            return
        x, y = event.xdata, event.ydata
        try:
            raw = input(f"\nClick ({x:.0f}, {y:.0f}) -> ingresa (lon, lat) separados por coma: ")
            lon_str, lat_str = raw.split(",")
            lon, lat = float(lon_str), float(lat_str)
        except Exception as e:
            print(f"  skip: {e}")
            return
        anchors_px.append((x, y))
        anchors_ll.append((lon, lat))
        ax.plot(x, y, "r+", markersize=15, mew=2)
        ax.annotate(f"({lon:.1f},{lat:.1f})", (x, y), xytext=(8, 8),
                    textcoords="offset points", color="red", fontsize=9)
        fig.canvas.draw()

    cid = fig.canvas.mpl_connect("button_press_event", on_click_anchor)
    plt.show()
    fig.canvas.mpl_disconnect(cid)

    if len(anchors_px) < 3:
        print("ABORT: no hay suficientes anchors."); return

    M = _affine_from_anchors(anchors_px, anchors_ll)
    print(f"\nAffine pixel->(lon,lat) resuelta con {len(anchors_px)} anchors.")

    # Guarda la georreferenciacion para no repetirla
    georef_file = OUT_DIR / f"{map_name}_georef.json"
    with open(georef_file, "w", encoding="utf-8") as f:
        json.dump({
            "map": map_name,
            "img_px_wh": [int(img.shape[1]), int(img.shape[0])],
            "affine_pixel_to_lonlat": M.tolist(),
            "anchors": [
                {"pixel": [ax_, ay], "lonlat": [lo, la]}
                for (ax_, ay), (lo, la) in zip(anchors_px, anchors_ll)
            ],
        }, f, indent=2)
    print(f"  georef guardada: {georef_file}")

    # ----- Fase 2: digitalizar polígonos por zona ---------------------------
    print("\n=== DIGITALIZACION DE POLIGONOS ===")
    print(f"Zonas a digitalizar: {len(zones)}  (regiones {zones[0][0]} a {zones[-1][0]})")
    print("Para cada zona: clickea los vertices del poligono y presiona ENTER para cerrar.")
    print("Si una zona no existe en el mapa (region desierta), presiona ENTER sin clicks.\n")

    polygons: list[dict] = []
    for region_id, value in zones:
        fig2, ax2 = plt.subplots(figsize=(10, 12))
        ax2.imshow(img)
        ax2.set_title(f"[{map_name}] Zona {region_id} -> {value:.3f} — ENTER para cerrar poligono")
        # dibuja poligonos ya hechos (translucidos)
        for prev in polygons:
            xs = [p[0] for p in prev["pixel_ring"]]
            ys = [p[1] for p in prev["pixel_ring"]]
            ax2.fill(xs, ys, alpha=0.15, label=f"Z{prev['region_id']}={prev['value']:.2f}")

        verts_px: list[tuple[float, float]] = []

        def on_click_vertex(event, verts=verts_px, ax_=ax2, fig_=fig2):
            if event.inaxes != ax_ or event.button != 1:
                return
            verts.append((event.xdata, event.ydata))
            ax_.plot(event.xdata, event.ydata, "bo", markersize=5)
            if len(verts) >= 2:
                xs = [v[0] for v in verts]
                ys = [v[1] for v in verts]
                ax_.plot(xs, ys, "b-", linewidth=1)
            fig_.canvas.draw()

        def on_key(event, verts=verts_px, fig_=fig2):
            if event.key == "enter":
                plt.close(fig_)

        cid1 = fig2.canvas.mpl_connect("button_press_event", on_click_vertex)
        cid2 = fig2.canvas.mpl_connect("key_press_event",    on_key)
        plt.show()
        fig2.canvas.mpl_disconnect(cid1)
        fig2.canvas.mpl_disconnect(cid2)

        if len(verts_px) < 3:
            print(f"  zona {region_id}: vacía — saltada.")
            continue
        # cerrar anillo
        if verts_px[0] != verts_px[-1]:
            verts_px.append(verts_px[0])
        ring_ll = _apply_affine(M, verts_px)
        polygons.append({
            "region_id":   region_id,
            "value":       value,
            "pixel_ring":  verts_px,
            "lonlat_ring": ring_ll,
        })
        print(f"  zona {region_id} ({value:.3f}): {len(verts_px)-1} vertices.")

    # Guarda los polygons
    out_file = OUT_DIR / f"{map_name}_polygons.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({"map": map_name, "polygons": polygons}, f, indent=2)
    print(f"\n{len(polygons)} poligonos guardados en {out_file}")


def _load_nsr10_municipios() -> dict[str, dict]:
    """Importa los municipios con lat/lon del catalogo NSR-10."""
    import sys
    sys.path.insert(0, str(ENGINE_DIR.parents[1]))
    from engine.seismic.nsr10_data import MUNICIPIOS
    return MUNICIPIOS


def merge_and_assign() -> None:
    """Cruza polígonos digitalizados × municipios NSR-10 -> JSON CCP-14 extendido."""
    try:
        from shapely.geometry import Polygon, Point
    except ImportError as exc:
        raise SystemExit("shapely no instalado. Ejecuta: pip install shapely") from exc

    poly_data: dict[str, list[dict]] = {}
    for m in ("PGA", "Ss", "S1"):
        fp = OUT_DIR / f"{m}_polygons.json"
        if not fp.exists():
            raise SystemExit(f"Falta {fp.name}. Digitaliza primero con --map {m}.")
        with open(fp, encoding="utf-8") as f:
            poly_data[m] = json.load(f)["polygons"]

    # Construye polygons shapely
    def _to_shapely(polys: list[dict]) -> list[tuple[float, Polygon]]:
        return [(p["value"], Polygon(p["lonlat_ring"])) for p in polys]

    shp_polys: dict[str, list[tuple[float, Polygon]]] = {
        m: _to_shapely(poly_data[m]) for m in ("PGA", "Ss", "S1")
    }

    muns = _load_nsr10_municipios()
    assigned: dict[str, dict] = {}
    missing_coords = 0
    missing_polygon = 0

    for key, m in muns.items():
        lat, lon = m.get("lat"), m.get("lon")
        if lat is None or lon is None:
            missing_coords += 1
            continue
        pt = Point(lon, lat)
        vals: dict[str, float] = {}
        for which in ("PGA", "Ss", "S1"):
            for value, poly in shp_polys[which]:
                if poly.contains(pt):
                    vals[which] = value
                    break
        if len(vals) != 3:
            missing_polygon += 1
            continue
        assigned[key] = {
            "nombre":       m["nombre"],
            "departamento": m.get("departamento", ""),
            "code_dane":    m.get("code_dane"),
            "lat":          lat,
            "lon":          lon,
            "PGA":          vals["PGA"],
            "Ss":           vals["Ss"],
            "S1":           vals["S1"],
        }

    out = {
        "_meta": {
            "fuente":                 "CCP-14 Figs 3.10.2.1-1/2/3 — digitalizado manualmente",
            "periodo_retorno_anos":   1000,
            "probabilidad_excedencia_75a": 0.07,
            "unidades":               "PGA, Ss, S1 en fraccion de g (adimensional)",
            "estado":                 f"COMPLETO: {len(assigned)} municipios georreferenciados",
            "no_cubiertos_sin_coords": missing_coords,
            "no_cubiertos_fuera_poligono": missing_polygon,
        },
        "municipios": assigned,
    }

    out_file = ENGINE_DIR / "ccp14_cities_full.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)

    print(f"\n[OK] {len(assigned)} municipios con (PGA, Ss, S1) escritos en:")
    print(f"     {out_file}")
    if missing_coords:
        print(f"     ({missing_coords} municipios sin lat/lon en nsr10_data.py — ampliar)")
    if missing_polygon:
        print(f"     ({missing_polygon} municipios caen fuera de los poligonos digitalizados — revisar)")
    print("\nPara activar en runtime: edita ccp14_data.py y cambia")
    print("  _CITIES_JSON = Path(__file__).parent / 'ccp14_cities_seed.json'")
    print("por")
    print("  _CITIES_JSON = Path(__file__).parent / 'ccp14_cities_full.json'")


def main() -> None:
    p = argparse.ArgumentParser(description="Digitalizador de mapas CCP-14")
    p.add_argument("--map", choices=list(MAP_FILES), help="Digitalizar un mapa")
    p.add_argument("--merge", action="store_true",
                   help="Combinar los 3 polygons digitalizados + municipios NSR-10 -> JSON final")
    args = p.parse_args()
    if args.merge:
        merge_and_assign()
    elif args.map:
        digitize_map(args.map)
    else:
        p.print_help()


if __name__ == "__main__":
    main()
