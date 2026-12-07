"""Tests del motor CCP-14: factores de sitio, espectro de diseno y factores R.

Casos de referencia (CCP-14 Art. 3.10.4.2):
  As  = Fpga · PGA
  SDs = Fa   · Ss
  SD1 = Fv   · S1
  Ts  = SD1 / SDs
  T0  = 0.2 · Ts

Caso 1 — Bogota, suelo D (seed del catalogo):
  PGA=0.20, Ss=0.40, S1=0.20  →
  Fpga = 1.4 (interp PGA=0.20 directo en break)
  Fa   = 1.4 (interp Ss=0.40 entre 0.25->1.6 y 0.50->1.4)  = 1.6 + (1.4-1.6)*(0.40-0.25)/(0.50-0.25) = 1.48
  Fv   = 2.0 (break directo)
  As   = 1.4 * 0.20 = 0.28
  SDs  = 1.48 * 0.40 = 0.592
  SD1  = 2.0 * 0.20 = 0.40
  Ts   = 0.40/0.592 = 0.6757
  T0   = 0.1351
"""
from __future__ import annotations

import math
import pytest

from engine.seismic.ccp14_spectrum import (
    get_site_factors,
    spectral_parameters,
    compute_spectrum,
    compute_spectrum_from_params,
    response_modification_factor,
    connection_modification_factor,
)
from engine.seismic.ccp14_data import (
    MUNICIPIOS,
    SOIL_TYPES,
    OPERATIONAL_CATEGORIES,
    seismic_performance_zone,
    buscar_municipios,
)


# ---------------------------------------------------------------------------
# Factores de sitio
# ---------------------------------------------------------------------------
def test_site_factors_suelo_B_identicos():
    """Perfil B = roca de referencia: Fpga=Fa=Fv=1.0."""
    Fpga, Fa, Fv = get_site_factors(PGA=0.20, Ss=0.50, S1=0.20, soil_type="B")
    assert Fpga == 1.0
    assert Fa   == 1.0
    assert Fv   == 1.0


def test_site_factors_suelo_A_todos_0_8():
    for PGA in (0.05, 0.20, 0.50):
        Fpga, Fa, Fv = get_site_factors(PGA, PGA * 2, PGA, "A")
        assert Fpga == pytest.approx(0.8)
        assert Fa   == pytest.approx(0.8)
        assert Fv   == pytest.approx(0.8)


def test_site_factors_suelo_D_bogota_seed():
    """Para PGA=0.20, Ss=0.40, S1=0.20, suelo D (Bogota seed)."""
    Fpga, Fa, Fv = get_site_factors(0.20, 0.40, 0.20, "D")
    # Fpga @ PGA=0.20 break -> 1.4
    assert Fpga == pytest.approx(1.4)
    # Fa @ Ss=0.40: interp entre (0.25,1.6) y (0.50,1.4) -> 1.48
    expected_Fa = 1.6 + (1.4 - 1.6) * (0.40 - 0.25) / (0.50 - 0.25)
    assert Fa == pytest.approx(expected_Fa)
    # Fv @ S1=0.20 break -> 2.0
    assert Fv == pytest.approx(2.0)


def test_site_factors_suelo_F_raises():
    with pytest.raises(ValueError, match="estudio particular"):
        get_site_factors(0.20, 0.40, 0.20, "F")


def test_site_factors_tipo_invalido_raises():
    with pytest.raises(ValueError, match="no valido"):
        get_site_factors(0.20, 0.40, 0.20, "Z")


def test_site_factors_clamping_altos_valores():
    """PGA > 0.50 se clampea al ultimo valor de la tabla (suelo E: 0.9)."""
    Fpga, _, _ = get_site_factors(PGA=0.80, Ss=1.50, S1=0.60, soil_type="E")
    assert Fpga == pytest.approx(0.9)


# ---------------------------------------------------------------------------
# Parametros espectrales
# ---------------------------------------------------------------------------
def test_spectral_parameters_bogota_suelo_D():
    Fpga, Fa, Fv = get_site_factors(0.20, 0.40, 0.20, "D")
    p = spectral_parameters(0.20, 0.40, 0.20, Fpga, Fa, Fv)
    assert p["As"]  == pytest.approx(Fpga * 0.20, abs=1e-4)
    assert p["SDs"] == pytest.approx(Fa * 0.40,   abs=1e-4)
    assert p["SD1"] == pytest.approx(Fv * 0.20,   abs=1e-4)
    assert p["Ts"]  == pytest.approx(p["SD1"] / p["SDs"], abs=1e-4)
    assert p["T0"]  == pytest.approx(0.2 * p["Ts"],       abs=1e-4)


def test_spectral_parameters_SDs_cero_raises():
    with pytest.raises(ValueError, match="SDs = 0"):
        spectral_parameters(0.0, 0.0, 0.0, 1.0, 1.0, 1.0)


# ---------------------------------------------------------------------------
# Espectro completo
# ---------------------------------------------------------------------------
def test_compute_spectrum_bogota_D_structure():
    """Todos los puntos del espectro deben tener T, Sa, Sd, Sv."""
    r = compute_spectrum(PGA=0.20, Ss=0.40, S1=0.20, soil_type="D")
    assert "params" in r
    assert "puntos" in r
    assert len(r["puntos"]) > 200
    for k in ["As", "SDs", "SD1", "Ts", "T0", "Fpga", "Fa", "Fv", "zona_desempeno"]:
        assert k in r["params"]
    for pt in r["puntos"][:5]:
        assert set(pt.keys()) >= {"T", "Sa", "Sd", "Sv"}


def test_spectrum_meseta_vale_SDs():
    """En T0 < T <= Ts el Sa debe ser constante = SDs."""
    r = compute_spectrum(0.20, 0.40, 0.20, "D")
    SDs, T0, Ts = r["params"]["SDs"], r["params"]["T0"], r["params"]["Ts"]
    T_mid = (T0 + Ts) / 2
    pt = min(r["puntos"], key=lambda x: abs(x["T"] - T_mid))
    assert pt["Sa"] == pytest.approx(SDs, abs=0.002)


def test_spectrum_rama_ascendente_arranca_en_As():
    """En T=0 el Sa debe ser As (no 0.4*SDs como en NSR-10)."""
    r = compute_spectrum(0.20, 0.40, 0.20, "D")
    As = r["params"]["As"]
    pt0 = min(r["puntos"], key=lambda x: x["T"])
    assert pt0["T"] == pytest.approx(0.0)
    assert pt0["Sa"] == pytest.approx(As, abs=0.002)


def test_spectrum_rama_descendente_hiperbolica():
    """Para T > Ts, Sa ~ SD1 / T."""
    r = compute_spectrum(0.25, 0.50, 0.25, "C", T_max=4.0)
    SD1 = r["params"]["SD1"]
    Ts  = r["params"]["Ts"]
    for pt in r["puntos"]:
        if pt["T"] > Ts + 0.1:
            assert pt["Sa"] == pytest.approx(SD1 / pt["T"], rel=0.01)


def test_spectrum_no_TL_cutoff():
    """CCP-14 no tiene corte TL — el espectro sigue 1/T hasta T_max."""
    r = compute_spectrum(0.20, 0.40, 0.20, "D", T_max=6.0)
    SD1 = r["params"]["SD1"]
    pt_final = max(r["puntos"], key=lambda x: x["T"])
    # No cae como 1/T^2
    assert pt_final["Sa"] == pytest.approx(SD1 / pt_final["T"], rel=0.02)


def test_spectrum_continuidad_en_T0():
    """La rampa y la meseta coinciden en T=T0: Csm(T0) = SDs."""
    r = compute_spectrum(0.25, 0.50, 0.25, "D")
    T0, SDs = r["params"]["T0"], r["params"]["SDs"]
    # key_Ts garantiza que T0 este en los puntos
    pt_en_T0 = min(r["puntos"], key=lambda x: abs(x["T"] - T0))
    assert pt_en_T0["T"] == pytest.approx(T0, abs=1e-4)
    assert pt_en_T0["Sa"] == pytest.approx(SDs, abs=1e-3)


def test_spectrum_monotonia_rama_descendente():
    r = compute_spectrum(0.30, 0.60, 0.30, "C")
    Ts = r["params"]["Ts"]
    desc = [p for p in r["puntos"] if p["T"] > Ts + 0.01]
    for i in range(1, len(desc)):
        assert desc[i]["Sa"] <= desc[i - 1]["Sa"] + 1e-8


def test_spectrum_sd_sv_consistencia_fisica():
    g = 980.665
    r = compute_spectrum(0.25, 0.50, 0.25, "D")
    for pt in r["puntos"]:
        if pt["T"] > 0:
            Sd_exp = pt["Sa"] * g * pt["T"] ** 2 / (4 * math.pi ** 2)
            Sv_exp = pt["Sa"] * g * pt["T"] / (2 * math.pi)
            assert pt["Sd"] == pytest.approx(Sd_exp, abs=0.02)
            assert pt["Sv"] == pytest.approx(Sv_exp, abs=0.02)


# ---------------------------------------------------------------------------
# Zonas de desempeno (Tabla 3.10.6-1)
# ---------------------------------------------------------------------------
def test_seismic_zone_classification():
    assert seismic_performance_zone(0.10) == 1
    assert seismic_performance_zone(0.149) == 1
    assert seismic_performance_zone(0.15) == 2
    assert seismic_performance_zone(0.29) == 2
    assert seismic_performance_zone(0.30) == 3
    assert seismic_performance_zone(0.49) == 3
    assert seismic_performance_zone(0.50) == 4
    assert seismic_performance_zone(0.80) == 4


# ---------------------------------------------------------------------------
# Factor R (3.10.7.1)
# ---------------------------------------------------------------------------
def test_R_columnas_solas_por_categoria():
    assert response_modification_factor("columnas_solas", "critico")  == 1.5
    assert response_modification_factor("columnas_solas", "esencial") == 2.0
    assert response_modification_factor("columnas_solas", "otro")     == 3.0


def test_R_portico_acero_pilas_verticales():
    assert response_modification_factor("portico_acero_pilas_verticales", "otro") == 5.0


def test_R_tipo_invalido():
    with pytest.raises(ValueError):
        response_modification_factor("marciano_de_juguete", "otro")


def test_R_categoria_invalida():
    with pytest.raises(ValueError):
        response_modification_factor("columnas_solas", "ultra_critico")


def test_R_conexion():
    assert connection_modification_factor("superestructura_a_estribo") == 0.8
    assert connection_modification_factor("columnas_o_pilares_a_cimentacion") == 1.0


# ---------------------------------------------------------------------------
# Catalogo de municipios seed
# ---------------------------------------------------------------------------
def test_catalog_municipios_minimo():
    assert len(MUNICIPIOS) >= 30
    for key, m in MUNICIPIOS.items():
        assert "PGA" in m and "Ss" in m and "S1" in m
        assert 0.0 < m["PGA"] <= 0.60
        assert 0.0 < m["Ss"]  <= 1.50
        assert 0.0 < m["S1"]  <= 0.80


def test_catalog_ciudades_principales_presentes():
    for key in ["bogota", "medellin", "cali", "barranquilla", "bucaramanga",
                "cucuta", "cartagena", "manizales"]:
        assert key in MUNICIPIOS, f"Falta ciudad clave: {key}"


def test_buscar_municipios_por_nombre():
    hits = buscar_municipios("bogo")
    assert any(h["key"] == "bogota" for h in hits)


def test_buscar_municipios_sin_acentos():
    hits = buscar_municipios("medellin")
    assert any(h["key"] == "medellin" for h in hits)


# ---------------------------------------------------------------------------
# compute_spectrum_from_params (microzonificacion particular)
# ---------------------------------------------------------------------------
def test_compute_from_params_microzonificacion():
    r = compute_spectrum_from_params(As=0.30, SDs=0.70, SD1=0.35)
    assert r["params"]["Ts"] == pytest.approx(0.5, abs=1e-4)
    assert r["params"]["T0"] == pytest.approx(0.1, abs=1e-4)
    # Meseta
    pt_m = min(r["puntos"], key=lambda x: abs(x["T"] - 0.30))
    assert pt_m["Sa"] == pytest.approx(0.70, abs=0.01)


# ---------------------------------------------------------------------------
# Ciudades principales — zona de desempeno esperada
# ---------------------------------------------------------------------------
def test_cali_zona_alta():
    """Cali esta en zona de alta amenaza — zona 3 o 4 con suelo D."""
    m = MUNICIPIOS["cali"]
    r = compute_spectrum(m["PGA"], m["Ss"], m["S1"], "D")
    assert r["params"]["zona_desempeno"] >= 3


def test_bogota_zona_alta():
    """Bogota en suelo D cae en zona 3-4 con los valores CCP-14 calibrados
    (PGA=0.25, Ss=0.60, S1=0.30 — regiones 5/6/6 segun mapa oficial)."""
    m = MUNICIPIOS["bogota"]
    r = compute_spectrum(m["PGA"], m["Ss"], m["S1"], "D")
    assert r["params"]["zona_desempeno"] in (3, 4)


def test_leticia_zona_baja():
    m = MUNICIPIOS["leticia"]
    r = compute_spectrum(m["PGA"], m["Ss"], m["S1"], "D")
    assert r["params"]["zona_desempeno"] == 1
