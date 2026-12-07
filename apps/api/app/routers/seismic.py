"""Endpoints del modulo de espectros sismicos NSR-10 y CCP-14."""

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from engine.seismic import buscar_municipios, compute_spectrum, compute_spectrum_from_params, get_microzonificacion, zona_sismica
from engine.seismic.nsr10_data import MICROZONIFICACION, MUNICIPIOS, SOIL_TYPES
from engine.seismic.spectrum import USE_GROUP_I, USE_GROUP_LABEL

# CCP-14 (puentes)
from engine.seismic.ccp14_data import (
    MUNICIPIOS as CCP14_MUNICIPIOS,
    SOIL_TYPES as CCP14_SOIL_TYPES,
    OPERATIONAL_CATEGORIES as CCP14_OPERATIONAL_CATEGORIES,
    R_SUBSTRUCTURE_TABLE as CCP14_R_SUB_TABLE,
    R_SUBSTRUCTURE_LABELS as CCP14_R_SUB_LABELS,
    R_CONNECTION_TABLE as CCP14_R_CONN_TABLE,
    ZONA_DESCRIPCION as CCP14_ZONA_DESC,
    seismic_performance_zone as ccp14_seismic_performance_zone,
    buscar_municipios as ccp14_buscar_municipios,
)
from engine.seismic.ccp14_spectrum import (
    compute_spectrum as ccp14_compute_spectrum,
    compute_spectrum_from_params as ccp14_compute_spectrum_from_params,
)

router = APIRouter(prefix="/api/v1/seismic", tags=["seismic"])


class MunicipioOut(BaseModel):
    id: str
    nombre: str
    departamento: str
    Aa: float
    Av: float
    lat: float | None = None
    lon: float | None = None
    zona_sismica: str
    code_dane: int | None = None
    zona: str | None = None  # "ALTA" / "INTERMEDIA" / "BAJA" (del Excel oficial)


class AllMunicipiosOut(BaseModel):
    municipios: list[MunicipioOut]


class MunicipiosStats(BaseModel):
    total: int
    con_coordenadas: int
    por_zona: dict[str, int]
    por_departamento: dict[str, int]


class SoilTypeInfo(BaseModel):
    id: str
    nombre: str
    descripcion: str


class EspectroRequest(BaseModel):
    municipio_id: str = Field(..., description="ID del municipio (ej: 'bogota')")
    soil_type: str = Field(..., description="Tipo de suelo NSR-10: A, B, C, D, E")
    T_max: float = Field(default=4.0, ge=1.0, le=10.0, description="Periodo maximo del espectro (s)")
    use_group: str = Field(default="I", description="Grupo de uso NSR-10 A.2.5: I, II, III, IV")


class PuntoEspectro(BaseModel):
    T: float
    Sa: float
    Sd: float
    Sv: float


class ParametrosEspectro(BaseModel):
    Aa: float
    Av: float
    Fa: float
    Fv: float
    SDs: float
    SD1: float
    T0: float
    Ts: float
    TL: float
    I: float = 1.0
    use_group: str = "I"


class EspectroOut(BaseModel):
    municipio: MunicipioOut
    soil_type: str
    params: ParametrosEspectro
    puntos: list[PuntoEspectro]
    zona_sismica: str


class UseGroupInfo(BaseModel):
    id: str
    nombre: str
    I: float


@router.get("/municipios", response_model=list[MunicipioOut])
def search_municipios(
    q: str = Query(default="", description="Texto de busqueda (nombre o departamento)"),
    limit: int = Query(default=20, ge=1, le=100),
) -> list[dict]:
    """Busca municipios por nombre o departamento."""
    if not q.strip():
        return []
    return buscar_municipios(q, limit=limit)


@router.get("/municipios/all", response_model=list[MunicipioOut])
def all_municipios() -> list[dict]:
    """Retorna todos los municipios de la base de datos (para poblar el mapa)."""
    return [
        {"id": mid, **data, "zona_sismica": zona_sismica(data["Aa"])}
        for mid, data in MUNICIPIOS.items()
    ]


@router.get("/municipios/stats", response_model=MunicipiosStats)
def municipios_stats() -> dict:
    """Estadísticos globales del catálogo: totales por zona y departamento."""
    por_zona: dict[str, int] = {}
    por_departamento: dict[str, int] = {}
    con_coords = 0
    for data in MUNICIPIOS.values():
        z = zona_sismica(data["Aa"])
        por_zona[z] = por_zona.get(z, 0) + 1
        dep = data.get("departamento") or "N/D"
        por_departamento[dep] = por_departamento.get(dep, 0) + 1
        if data.get("lat") is not None and data.get("lon") is not None:
            con_coords += 1
    return {
        "total": len(MUNICIPIOS),
        "con_coordenadas": con_coords,
        "por_zona": por_zona,
        "por_departamento": dict(sorted(por_departamento.items(), key=lambda t: -t[1])),
    }


@router.get("/soil-types", response_model=list[SoilTypeInfo])
def get_soil_types() -> list[dict]:
    """Lista los tipos de perfil de suelo NSR-10 con sus descripciones."""
    return [
        {"id": k, "nombre": v["nombre"], "descripcion": v["descripcion"]}
        for k, v in SOIL_TYPES.items()
    ]


@router.get("/use-groups", response_model=list[UseGroupInfo])
def get_use_groups() -> list[dict]:
    """Lista los grupos de uso NSR-10 A.2.5 con el coeficiente de importancia I."""
    return [
        {"id": k, "nombre": USE_GROUP_LABEL[k], "I": USE_GROUP_I[k]}
        for k in ("I", "II", "III", "IV")
    ]


@router.post("/espectro", response_model=EspectroOut)
def calcular_espectro(body: EspectroRequest) -> dict:
    """Calcula el espectro elastico de diseno NSR-10 para un municipio y tipo de suelo."""
    mun = MUNICIPIOS.get(body.municipio_id)
    if mun is None:
        raise HTTPException(status_code=404, detail=f"Municipio '{body.municipio_id}' no encontrado.")

    try:
        result = compute_spectrum(
            Aa=mun["Aa"],
            Av=mun["Av"],
            soil_type=body.soil_type,
            T_max=body.T_max,
            use_group=body.use_group,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    params_raw = result["params"]
    return {
        "municipio": {
            "id": body.municipio_id,
            **mun,
            "zona_sismica": result["zona_sismica"],
        },
        "soil_type": body.soil_type,
        "params": {
            "Aa": mun["Aa"],
            "Av": mun["Av"],
            "Fa": params_raw["Fa"],
            "Fv": params_raw["Fv"],
            "SDs": params_raw["SDs"],
            "SD1": params_raw["SD1"],
            "T0": params_raw["T0"],
            "Ts": params_raw["Ts"],
            "TL": params_raw["TL"],
            "I":  params_raw["I"],
            "use_group": params_raw["use_group"],
        },
        "puntos": result["puntos"],
        "zona_sismica": result["zona_sismica"],
    }


# ---------------------------------------------------------------------------
# Microzonificación
# ---------------------------------------------------------------------------

class MicrozonificacionZonaOut(BaseModel):
    id: str
    nombre: str
    descripcion: str
    color: str
    Fa_eff: float
    Fv_eff: float
    SDs: float
    SD1: float
    T0: float
    Ts: float
    TL: float


class MicrozonificacionOut(BaseModel):
    nombre: str
    estudio: str
    Aa_base: float
    Av_base: float
    nota: str
    zonas: list[MicrozonificacionZonaOut]


class EspectroMicrozonificacionRequest(BaseModel):
    municipio_id: str = Field(..., description="ID del municipio con microzonificacion (ej: 'bogota')")
    zona_id: str = Field(..., description="ID de la zona de microzonificacion (ej: 'cerros')")
    T_max: float = Field(default=4.0, ge=1.0, le=10.0)
    use_group: str = Field(default="I", description="Grupo de uso NSR-10 A.2.5: I, II, III, IV")


class EspectroMicrozonificacionOut(BaseModel):
    municipio_id: str
    zona_id: str
    zona_nombre: str
    params: dict
    puntos: list[PuntoEspectro]


@router.get("/microzonificacion/{municipio_id}", response_model=MicrozonificacionOut)
def get_microzonificacion_municipio(municipio_id: str) -> dict:
    """Retorna los datos de microzonificacion sismica para un municipio (si existe estudio oficial)."""
    data = get_microzonificacion(municipio_id)
    if data is None:
        raise HTTPException(
            status_code=404,
            detail=f"No hay estudio de microzonificacion para '{municipio_id}'.",
        )
    return data


@router.get("/microzonificacion", response_model=list[str])
def list_municipios_con_microzonificacion() -> list[str]:
    """Lista los IDs de municipios que tienen estudio de microzonificacion disponible."""
    return list(MICROZONIFICACION.keys())


@router.post("/espectro/microzonificacion", response_model=EspectroMicrozonificacionOut)
def calcular_espectro_microzonificacion(body: EspectroMicrozonificacionRequest) -> dict:
    """Calcula el espectro elastico para una zona especifica de microzonificacion."""
    micro = get_microzonificacion(body.municipio_id)
    if micro is None:
        raise HTTPException(
            status_code=404,
            detail=f"No hay microzonificacion para '{body.municipio_id}'.",
        )

    zona = next((z for z in micro["zonas"] if z["id"] == body.zona_id), None)
    if zona is None:
        raise HTTPException(
            status_code=404,
            detail=f"Zona '{body.zona_id}' no encontrada en la microzonificacion de '{body.municipio_id}'.",
        )

    result = compute_spectrum_from_params(
        SDs=zona["SDs"],
        SD1=zona["SD1"],
        T0=zona["T0"],
        Ts=zona["Ts"],
        TL=zona["TL"],
        T_max=body.T_max,
        use_group=body.use_group,
    )

    return {
        "municipio_id": body.municipio_id,
        "zona_id": body.zona_id,
        "zona_nombre": zona["nombre"],
        "params": result["params"],
        "puntos": result["puntos"],
    }


# ===========================================================================
# CCP-14 (Codigo Colombiano de Puentes) — Seccion 3.10
# Prefijo: /api/v1/seismic/ccp14/...
# ===========================================================================

class CCP14MunicipioOut(BaseModel):
    id: str
    nombre: str
    departamento: str
    PGA: float
    Ss:  float
    S1:  float
    lat: float | None = None
    lon: float | None = None
    code_dane: int | None = None


class CCP14SoilTypeOut(BaseModel):
    id: str
    nombre: str
    descripcion: str


class CCP14OperationalCategoryOut(BaseModel):
    id: str
    descripcion: str


class CCP14RSubstructureRowOut(BaseModel):
    id: str
    nombre: str
    critico:  float
    esencial: float
    otro:     float


class CCP14RFactorsOut(BaseModel):
    subestructuras: list[CCP14RSubstructureRowOut]
    conexiones:     dict[str, float]


class CCP14EspectroRequest(BaseModel):
    municipio_id: str = Field(..., description="ID del municipio (ej: 'bogota')")
    soil_type:    str = Field(..., description="Perfil de suelo: A, B, C, D, E")
    T_max:        float = Field(default=4.0, ge=1.0, le=10.0)
    operational_category: str = Field(default="otro", description="critico, esencial, otro")


class CCP14EspectroFromParamsRequest(BaseModel):
    """Para microzonificaciones particulares (Art. 3.10.2.2)."""
    model_config = {"populate_by_name": True}

    As_:  float = Field(..., alias="As", description="As = Fpga·PGA")
    SDs:  float = Field(..., description="SDs = Fa·Ss")
    SD1:  float = Field(..., description="SD1 = Fv·S1")
    T_max: float = Field(default=4.0, ge=1.0, le=10.0)
    operational_category: str = Field(default="otro")


class CCP14PuntoEspectro(BaseModel):
    T:  float
    Sa: float
    Sd: float
    Sv: float


class CCP14ParamsOut(BaseModel):
    As: float
    SDs: float
    SD1: float
    Ts:  float
    T0:  float
    Fpga: float | None = None
    Fa:   float | None = None
    Fv:   float | None = None
    PGA:  float | None = None
    Ss:   float | None = None
    S1:   float | None = None
    zona_desempeno:       int
    zona_desempeno_label: str
    operational_category: str
    soil_type: str | None = None
    periodo_retorno_anos: int | None = None
    amortiguamiento:      float | None = None


class CCP14EspectroOut(BaseModel):
    municipio: CCP14MunicipioOut | None = None
    params:    CCP14ParamsOut
    puntos:    list[CCP14PuntoEspectro]


class CCP14MunicipiosStats(BaseModel):
    total: int
    con_coordenadas: int
    por_zona_desempeno: dict[int, int]
    por_departamento:   dict[str, int]


# ---------------- endpoints ----------------

@router.get("/ccp14/municipios", response_model=list[CCP14MunicipioOut])
def ccp14_search_municipios(
    q: str = Query(default="", description="Texto de busqueda"),
    limit: int = Query(default=20, ge=1, le=100),
) -> list[dict]:
    if not q.strip():
        return []
    # ccp14_buscar_municipios devuelve {"key": ..., ...}; renombra a "id".
    return [{"id": r.pop("key"), **r} for r in ccp14_buscar_municipios(q, limit=limit)]


@router.get("/ccp14/municipios/all", response_model=list[CCP14MunicipioOut])
def ccp14_all_municipios() -> list[dict]:
    return [{"id": mid, **data} for mid, data in CCP14_MUNICIPIOS.items()]


@router.get("/ccp14/municipios/stats", response_model=CCP14MunicipiosStats)
def ccp14_municipios_stats() -> dict:
    por_zona: dict[int, int] = {}
    por_dep: dict[str, int]  = {}
    con_coords = 0
    for data in CCP14_MUNICIPIOS.values():
        # zona de desempeno aproximada con suelo B (referencia) para estadistica
        SD1 = 1.0 * data["S1"]  # Fv=1.0 en B
        z = ccp14_seismic_performance_zone(SD1)
        por_zona[z] = por_zona.get(z, 0) + 1
        dep = data.get("departamento") or "N/D"
        por_dep[dep] = por_dep.get(dep, 0) + 1
        if data.get("lat") is not None and data.get("lon") is not None:
            con_coords += 1
    return {
        "total": len(CCP14_MUNICIPIOS),
        "con_coordenadas": con_coords,
        "por_zona_desempeno": por_zona,
        "por_departamento": dict(sorted(por_dep.items(), key=lambda t: -t[1])),
    }


@router.get("/ccp14/soil-types", response_model=list[CCP14SoilTypeOut])
def ccp14_get_soil_types() -> list[dict]:
    return [
        {"id": k, "nombre": v["nombre"], "descripcion": v["descripcion"]}
        for k, v in CCP14_SOIL_TYPES.items()
    ]


@router.get("/ccp14/operational-categories", response_model=list[CCP14OperationalCategoryOut])
def ccp14_get_operational_categories() -> list[dict]:
    return [
        {"id": k, "descripcion": v}
        for k, v in CCP14_OPERATIONAL_CATEGORIES.items()
    ]


@router.get("/ccp14/r-factors", response_model=CCP14RFactorsOut)
def ccp14_get_r_factors() -> dict:
    """Tablas 3.10.7.1-1 (subestructuras) y 3.10.7.1-2 (conexiones)."""
    subs = [
        {
            "id": key,
            "nombre":   CCP14_R_SUB_LABELS[key],
            "critico":  row["critico"],
            "esencial": row["esencial"],
            "otro":     row["otro"],
        }
        for key, row in CCP14_R_SUB_TABLE.items()
    ]
    return {"subestructuras": subs, "conexiones": CCP14_R_CONN_TABLE}


def _ccp14_params_full(raw: dict) -> dict:
    """Agrega la etiqueta de zona de desempeno al dict de params."""
    zona = raw.get("zona_desempeno", 1)
    return {**raw, "zona_desempeno_label": CCP14_ZONA_DESC.get(zona, "")}


@router.post("/ccp14/espectro", response_model=CCP14EspectroOut)
def ccp14_calcular_espectro(body: CCP14EspectroRequest) -> dict:
    mun = CCP14_MUNICIPIOS.get(body.municipio_id)
    if mun is None:
        raise HTTPException(
            status_code=404,
            detail=f"Municipio CCP-14 '{body.municipio_id}' no encontrado. "
                   f"Nota: el seed inicial cubre 32 ciudades principales; los 1117 municipios "
                   f"se incorporan en la fase de georreferenciacion completa.",
        )
    try:
        result = ccp14_compute_spectrum(
            PGA=mun["PGA"], Ss=mun["Ss"], S1=mun["S1"],
            soil_type=body.soil_type,
            T_max=body.T_max,
            operational_category=body.operational_category,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return {
        "municipio": {"id": body.municipio_id, **mun},
        "params":    _ccp14_params_full(result["params"]),
        "puntos":    result["puntos"],
    }


@router.post("/ccp14/espectro/from-params", response_model=CCP14EspectroOut)
def ccp14_calcular_espectro_from_params(body: CCP14EspectroFromParamsRequest) -> dict:
    """Espectro CCP-14 directo desde (As, SDs, SD1) — para microzonificacion particular."""
    try:
        result = ccp14_compute_spectrum_from_params(
            As=body.As_, SDs=body.SDs, SD1=body.SD1,
            T_max=body.T_max,
            operational_category=body.operational_category,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "municipio": None,
        "params":    _ccp14_params_full(result["params"]),
        "puntos":    result["puntos"],
    }
