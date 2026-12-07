"""Calculo del espectro de diseno CCP-14 (Codigo Colombiano de Puentes 2014).

Implementa el Art. 3.10.4 del CCP-14 — coeficiente elastico de respuesta
sismica Csm(T) para 5% de amortiguamiento y 7% de excedencia en 75 anos
(~1000 anos de periodo de retorno), mas los espectros derivados Sd(T) y Sv(T).

Convenio de unidades publico:
  PGA, Ss, S1  → adimensional (fraccion de g)
  Sa (Csm)     → adimensional (fraccion de g)
  Sd           → cm
  Sv           → cm/s
  T            → segundos

Formulas (3.10.4.2):
  As  = Fpga · PGA
  SDs = Fa   · Ss
  SD1 = Fv   · S1
  Ts  = SD1 / SDs
  T0  = 0.2 · Ts

  T ≤ T0        :  Csm = As + (SDs - As) · T / T0
  T0 < T ≤ Ts   :  Csm = SDs
  T > Ts        :  Csm = SD1 / T              (sin cortoe TL)
"""

from __future__ import annotations

import numpy as np

from .ccp14_data import (
    FPGA_TABLE, FA_TABLE, FV_TABLE,
    _PGA_BREAKS, _SS_BREAKS, _S1_BREAKS,
    R_SUBSTRUCTURE_TABLE, R_CONNECTION_TABLE,
    seismic_performance_zone,
)

_G_CM_S2 = 980.665  # cm/s^2


def get_site_factors(
    PGA: float, Ss: float, S1: float, soil_type: str
) -> tuple[float, float, float]:
    """Interpola Fpga, Fa, Fv de las Tablas 3.10.3.2-1/2/3 del CCP-14.

    Para suelo F lanza ValueError (requiere estudio de sitio).
    Fuera del rango de la tabla aplica clamping (interp usa los extremos).
    """
    if soil_type == "F":
        raise ValueError(
            "Perfil tipo F requiere estudio particular de sitio (CCP-14 Art. 3.10.2.2 "
            "y 3.10.3.2). No se puede calcular el espectro con las tablas estandar."
        )
    if soil_type not in FPGA_TABLE:
        raise ValueError(f"Tipo de suelo '{soil_type}' no valido. Use A, B, C, D, E o F.")
    Fpga = float(np.interp(PGA, _PGA_BREAKS, FPGA_TABLE[soil_type]))
    Fa   = float(np.interp(Ss,  _SS_BREAKS,  FA_TABLE[soil_type]))
    Fv   = float(np.interp(S1,  _S1_BREAKS,  FV_TABLE[soil_type]))
    return Fpga, Fa, Fv


def spectral_parameters(
    PGA: float, Ss: float, S1: float,
    Fpga: float, Fa: float, Fv: float,
) -> dict[str, float]:
    """Parametros del espectro de diseno CCP-14 Art. 3.10.4.2.

    Retorna: As, SDs, SD1, Ts, T0 (todos adimensionales o en segundos).
    """
    As  = Fpga * PGA
    SDs = Fa   * Ss
    SD1 = Fv   * S1
    if SDs <= 0:
        raise ValueError("SDs = 0: revise los coeficientes Ss y Fa.")
    Ts = SD1 / SDs
    T0 = 0.2 * Ts
    return {
        "As":  round(As,  4),
        "SDs": round(SDs, 4),
        "SD1": round(SD1, 4),
        "Ts":  round(Ts,  4),
        "T0":  round(T0,  4),
    }


def _csm_at_T(
    T: float, As: float, SDs: float, SD1: float, T0: float, Ts: float,
) -> float:
    """Csm(T) en fraccion de g, segun CCP-14 Art. 3.10.4.2."""
    if T <= 0:
        return As
    if T <= T0:
        return As + (SDs - As) * (T / T0)
    if T <= Ts:
        return SDs
    return SD1 / T


def compute_spectrum(
    PGA: float, Ss: float, S1: float,
    soil_type: str,
    T_max: float = 4.0,
    n_points: int = 300,
    operational_category: str = "otro",
) -> dict:
    """Calcula el espectro de diseno CCP-14 completo.

    El CCP-14 NO aplica un factor de importancia I al espectro (la categoria
    operacional afecta via R en el diseno). Se devuelve la categoria por
    conveniencia del frontend para decidir R.

    Retorna un dict con:
      - params: As, SDs, SD1, Ts, T0, Fpga, Fa, Fv, PGA, Ss, S1,
                zona_desempeno (1-4), operational_category.
      - puntos: lista de {T, Sa, Sd, Sv}.
    """
    Fpga, Fa, Fv = get_site_factors(PGA, Ss, S1, soil_type)
    params = spectral_parameters(PGA, Ss, S1, Fpga, Fa, Fv)
    As, SDs, SD1 = params["As"], params["SDs"], params["SD1"]
    Ts, T0 = params["Ts"], params["T0"]

    # Puntos T: densos en los quiebres + uniformes hasta T_max.
    key_Ts = [0.0, T0 * 0.5, T0, (T0 + Ts) / 2, Ts, Ts * 1.5, Ts * 2.0, T_max]
    key_Ts = [t for t in key_Ts if 0.0 <= t <= T_max]
    T_uniform = np.linspace(0.0, T_max, n_points).tolist()
    T_all = sorted({round(t, 6) for t in T_uniform + key_Ts})

    puntos = []
    for T in T_all:
        Sa = _csm_at_T(T, As, SDs, SD1, T0, Ts)
        Sd = Sa * _G_CM_S2 * T * T / (4 * np.pi * np.pi) if T > 0 else 0.0
        Sv = Sa * _G_CM_S2 * T / (2 * np.pi) if T > 0 else 0.0
        puntos.append({
            "T":  round(T,  5),
            "Sa": round(Sa, 6),
            "Sd": round(Sd, 4),
            "Sv": round(Sv, 4),
        })

    zona = seismic_performance_zone(SD1)
    return {
        "params": {
            **params,
            "Fpga": round(Fpga, 4),
            "Fa":   round(Fa,   4),
            "Fv":   round(Fv,   4),
            "PGA":  round(PGA,  4),
            "Ss":   round(Ss,   4),
            "S1":   round(S1,   4),
            "zona_desempeno":        zona,
            "operational_category":  operational_category,
            "soil_type":             soil_type,
            "periodo_retorno_anos":  1000,
            "amortiguamiento":       0.05,
        },
        "puntos": puntos,
    }


def compute_spectrum_from_params(
    As: float, SDs: float, SD1: float,
    T_max: float = 4.0,
    n_points: int = 300,
    operational_category: str = "otro",
) -> dict:
    """Calcula el espectro CCP-14 directamente desde parametros espectrales,
    util para microzonificaciones particulares (Art. 3.10.2.2).
    """
    if SDs <= 0:
        raise ValueError("SDs = 0: revise los parametros de entrada.")
    Ts = SD1 / SDs
    T0 = 0.2 * Ts

    key_Ts = [0.0, T0 * 0.5, T0, (T0 + Ts) / 2, Ts, Ts * 1.5, Ts * 2.0, T_max]
    key_Ts = [t for t in key_Ts if 0.0 <= t <= T_max]
    T_uniform = np.linspace(0.0, T_max, n_points).tolist()
    T_all = sorted({round(t, 6) for t in T_uniform + key_Ts})

    puntos = []
    for T in T_all:
        Sa = _csm_at_T(T, As, SDs, SD1, T0, Ts)
        Sd = Sa * _G_CM_S2 * T * T / (4 * np.pi * np.pi) if T > 0 else 0.0
        Sv = Sa * _G_CM_S2 * T / (2 * np.pi) if T > 0 else 0.0
        puntos.append({
            "T":  round(T,  5),
            "Sa": round(Sa, 6),
            "Sd": round(Sd, 4),
            "Sv": round(Sv, 4),
        })

    return {
        "params": {
            "As":                   round(As,  4),
            "SDs":                  round(SDs, 4),
            "SD1":                  round(SD1, 4),
            "Ts":                   round(Ts,  4),
            "T0":                   round(T0,  4),
            "zona_desempeno":       seismic_performance_zone(SD1),
            "operational_category": operational_category,
        },
        "puntos": puntos,
    }


# ---------------------------------------------------------------------------
# Helpers de diseno — factores R (3.10.7.1)
# ---------------------------------------------------------------------------
def response_modification_factor(
    subestructura_tipo: str,
    operational_category: str,
) -> float:
    """Devuelve R para subestructura segun Tabla 3.10.7.1-1."""
    if subestructura_tipo not in R_SUBSTRUCTURE_TABLE:
        raise ValueError(f"Tipo de subestructura '{subestructura_tipo}' no valido.")
    row = R_SUBSTRUCTURE_TABLE[subestructura_tipo]
    if operational_category not in row:
        raise ValueError(
            f"Categoria operacional '{operational_category}' no valida. "
            f"Use critico, esencial u otro."
        )
    return row[operational_category]


def connection_modification_factor(conexion_tipo: str) -> float:
    """Devuelve R para conexion segun Tabla 3.10.7.1-2."""
    if conexion_tipo not in R_CONNECTION_TABLE:
        raise ValueError(f"Tipo de conexion '{conexion_tipo}' no valido.")
    return R_CONNECTION_TABLE[conexion_tipo]
