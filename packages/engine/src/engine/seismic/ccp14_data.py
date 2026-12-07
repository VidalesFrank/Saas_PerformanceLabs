"""Datos CCP-14: Coeficientes sismicos por municipio, factores de sitio y
factores de modificacion de respuesta R, segun el Codigo Colombiano de Diseno
de Puentes CCP-14 (INVIAS / AIS, 2014) — Seccion 3.10.

Diferencias clave vs NSR-10 (Reglamento de Edificaciones):
  - Periodo de retorno: 1000 anos (vs 475 anos NSR-10) — 7% excedencia en 75 anos.
  - Tres parametros espectrales: PGA, Ss, S1 (vs Aa, Av NSR-10).
  - Mapas por zonas discretas (11 PGA, 13 Ss, 15 S1) — no isolineas continuas.
  - Clasificacion operacional (Critico/Esencial/Otro) afecta via R, no via I.
  - Sin cortoe TL (la rama descendente es SD1/T hasta T_max).

Fuente: CCP-14 Seccion 3.10, Figuras 3.10.2.1-1/2/3 y Tablas 3.10.3.1-1,
3.10.3.2-1/2/3, 3.10.6-1, 3.10.7.1-1/2.

Unidades: PGA, Ss, S1 en fraccion de g (adimensional).
Coordenadas: lat/lon WGS-84 (centroide del municipio).
"""

from __future__ import annotations

import json
from pathlib import Path


# ---------------------------------------------------------------------------
# Tipos de perfil de suelo (CCP-14 Tabla 3.10.3.1-1 — identico a NSR-10 A.2.4-1
# con unica diferencia que E con H>3m usa su<=50 kPa [NSR-10 tambien usa 50]).
# ---------------------------------------------------------------------------
SOIL_TYPES: dict[str, dict[str, str]] = {
    "A": {"nombre": "Perfil A — Roca competente",
          "descripcion": "Vs > 1500 m/s."},
    "B": {"nombre": "Perfil B — Roca (referencia)",
          "descripcion": "760 m/s < Vs ≤ 1500 m/s. Es la condicion de referencia de los mapas."},
    "C": {"nombre": "Perfil C — Suelo muy denso / roca blanda",
          "descripcion": "360 m/s < Vs ≤ 760 m/s, N > 50 o su > 100 kPa."},
    "D": {"nombre": "Perfil D — Suelo rigido",
          "descripcion": "180 m/s ≤ Vs ≤ 360 m/s, 15 ≤ N ≤ 50 o 50 ≤ su ≤ 100 kPa."},
    "E": {"nombre": "Perfil E — Suelo blando",
          "descripcion": "Vs < 180 m/s, N < 15 o su < 50 kPa. Incluye arcillas blandas."},
    "F": {"nombre": "Perfil F — Suelos especiales",
          "descripcion": "Requiere estudio particular de sitio (3.10.2.2)."},
}


# ---------------------------------------------------------------------------
# Tablas de factores de sitio CCP-14 Art. 3.10.3.2
# Breaks en los puntos de la tabla; interpolacion lineal; clamping fuera.
# ---------------------------------------------------------------------------

# Tabla 3.10.3.2-1 — Fpga (periodo cero)
_PGA_BREAKS: list[float] = [0.10, 0.20, 0.30, 0.40, 0.50]
FPGA_TABLE: dict[str, list[float]] = {
    "A": [0.8, 0.8, 0.8, 0.8, 0.8],
    "B": [1.0, 1.0, 1.0, 1.0, 1.0],
    "C": [1.2, 1.2, 1.1, 1.0, 1.0],
    "D": [1.6, 1.4, 1.2, 1.1, 1.0],
    "E": [2.5, 1.7, 1.2, 0.9, 0.9],
}

# Tabla 3.10.3.2-2 — Fa (periodo corto, Ss)
_SS_BREAKS: list[float] = [0.25, 0.50, 0.75, 1.00, 1.25]
FA_TABLE: dict[str, list[float]] = {
    "A": [0.8, 0.8, 0.8, 0.8, 0.8],
    "B": [1.0, 1.0, 1.0, 1.0, 1.0],
    "C": [1.2, 1.2, 1.1, 1.0, 1.0],
    "D": [1.6, 1.4, 1.2, 1.1, 1.0],
    "E": [2.5, 1.7, 1.2, 0.9, 0.9],
}

# Tabla 3.10.3.2-3 — Fv (periodo largo, S1)
_S1_BREAKS: list[float] = [0.10, 0.20, 0.30, 0.40, 0.50]
FV_TABLE: dict[str, list[float]] = {
    "A": [0.8, 0.8, 0.8, 0.8, 0.8],
    "B": [1.0, 1.0, 1.0, 1.0, 1.0],
    "C": [1.7, 1.6, 1.5, 1.4, 1.3],
    "D": [2.4, 2.0, 1.8, 1.6, 1.5],
    "E": [3.5, 3.2, 2.8, 2.4, 2.4],
}


# ---------------------------------------------------------------------------
# Clasificacion operacional del puente (Art. 3.10.5)
# ---------------------------------------------------------------------------
OPERATIONAL_CATEGORIES: dict[str, str] = {
    "critico":  "Critico — debe permanecer operativo tras sismo severo (defensa, emergencia)",
    "esencial": "Esencial — debe operar tras sismo de diseno (rutas vitales)",
    "otro":     "Otros puentes (regulares)",
}


# ---------------------------------------------------------------------------
# Tabla 3.10.7.1-1 — Factores R para SUBESTRUCTURAS
# Filas: tipo de subestructura. Columnas: categoria operacional.
# ---------------------------------------------------------------------------
R_SUBSTRUCTURE_TABLE: dict[str, dict[str, float]] = {
    "pilar_muro_dim_mayor":            {"critico": 1.5, "esencial": 1.5, "otro": 2.0},
    "portico_rc_pilas_verticales":     {"critico": 1.5, "esencial": 2.0, "otro": 3.0},
    "portico_rc_pilas_inclinadas":     {"critico": 1.5, "esencial": 1.5, "otro": 2.0},
    "columnas_solas":                  {"critico": 1.5, "esencial": 2.0, "otro": 3.0},
    "portico_acero_pilas_verticales":  {"critico": 1.5, "esencial": 3.5, "otro": 5.0},
    "portico_acero_pilas_inclinadas":  {"critico": 1.5, "esencial": 2.0, "otro": 3.0},
    "portico_multicolumnas":           {"critico": 1.5, "esencial": 3.5, "otro": 5.0},
}

R_SUBSTRUCTURE_LABELS: dict[str, str] = {
    "pilar_muro_dim_mayor":           "Pilares tipo muro — dimension mayor",
    "portico_rc_pilas_verticales":    "Portico RC — pilas verticales unicamente",
    "portico_rc_pilas_inclinadas":    "Portico RC — con pilas inclinadas",
    "columnas_solas":                 "Columnas solas",
    "portico_acero_pilas_verticales": "Portico acero/compuesto — pilas verticales",
    "portico_acero_pilas_inclinadas": "Portico acero/compuesto — con pilas inclinadas",
    "portico_multicolumnas":          "Portico con multiples columnas",
}


# ---------------------------------------------------------------------------
# Tabla 3.10.7.1-2 — Factores R para CONEXIONES (independientes de la categoria)
# ---------------------------------------------------------------------------
R_CONNECTION_TABLE: dict[str, float] = {
    "superestructura_a_estribo":                0.8,
    "juntas_expansion_en_vano":                 0.8,
    "columnas_pilares_a_viga_superestructura":  1.0,
    "columnas_o_pilares_a_cimentacion":         1.0,
}


# ---------------------------------------------------------------------------
# Base de datos de municipios CCP-14 (PGA, Ss, S1).
# Se carga desde ccp14_cities_seed.json para que F2 (digitalizacion completa)
# extienda el dataset sin tocar este archivo.
# ---------------------------------------------------------------------------
_CITIES_JSON = Path(__file__).parent / "ccp14_cities_seed.json"

def _load_municipios() -> dict[str, dict]:
    with open(_CITIES_JSON, encoding="utf-8") as f:
        payload = json.load(f)
    return payload["municipios"]

MUNICIPIOS: dict[str, dict] = _load_municipios()


def buscar_municipios(query: str, limit: int = 20) -> list[dict]:
    """Busca municipios por nombre/departamento (case-insensitive, acentos ignorados)."""
    import unicodedata
    def _norm(s: str) -> str:
        n = unicodedata.normalize("NFD", s)
        return "".join(c for c in n if unicodedata.category(c) != "Mn").lower()
    q = _norm(query.strip())
    if not q:
        return []
    hits: list[tuple[int, dict]] = []
    for key, m in MUNICIPIOS.items():
        hay = _norm(m["nombre"] + " " + m.get("departamento", ""))
        if q in hay:
            score = 0 if hay.startswith(q) else 1
            hits.append((score, {"key": key, **m}))
    hits.sort(key=lambda x: (x[0], x[1]["nombre"]))
    return [h[1] for h in hits[:limit]]


# ---------------------------------------------------------------------------
# Zonas de desempeno sismico (Tabla 3.10.6-1) — se calculan desde SD1.
# ---------------------------------------------------------------------------
def seismic_performance_zone(SD1: float) -> int:
    """Devuelve la zona de desempeno sismico (1-4) segun CCP-14 Tabla 3.10.6-1."""
    if SD1 < 0.15:
        return 1
    if SD1 < 0.30:
        return 2
    if SD1 < 0.50:
        return 3
    return 4


ZONA_DESCRIPCION: dict[int, str] = {
    1: "Zona 1 — Amenaza sismica baja (no requiere analisis sismico general)",
    2: "Zona 2 — Amenaza sismica intermedia (analisis minimo + R/2 en cimentaciones)",
    3: "Zona 3 — Amenaza sismica alta (detallado completo, Seccion 5.10)",
    4: "Zona 4 — Amenaza sismica muy alta (detallado completo + consideraciones adicionales)",
}
