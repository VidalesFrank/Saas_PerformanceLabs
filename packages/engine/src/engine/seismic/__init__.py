"""Modulo sismico: espectros de diseno y parametros sismicos para Colombia.

Normas soportadas:
  - NSR-10 (Reglamento de Edificaciones, Titulo A) — periodo retorno 475 anos
  - CCP-14 (Codigo Colombiano de Puentes, Seccion 3.10) — periodo retorno 1000 anos
"""

# NSR-10 (edificaciones)
from .nsr10_data import MUNICIPIOS, MICROZONIFICACION, SOIL_TYPES, buscar_municipios, get_microzonificacion, zona_sismica
from .spectrum import compute_spectrum, compute_spectrum_from_params, get_site_factors, spectral_parameters

# CCP-14 (puentes) — importados con prefijo para evitar colision de nombres
from . import ccp14_data as ccp14_data
from . import ccp14_spectrum as ccp14_spectrum

__all__ = [
    # NSR-10
    "MUNICIPIOS",
    "MICROZONIFICACION",
    "SOIL_TYPES",
    "buscar_municipios",
    "get_microzonificacion",
    "zona_sismica",
    "get_site_factors",
    "spectral_parameters",
    "compute_spectrum",
    "compute_spectrum_from_params",
    # CCP-14
    "ccp14_data",
    "ccp14_spectrum",
]
