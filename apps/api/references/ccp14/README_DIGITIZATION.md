# Digitalización de los mapas CCP-14 — Guía operativa

Este documento describe el flujo para pasar de los **3 mapas del Apéndice A del
CCP-14** (Figuras 3.10.2.1-1/2/3) a una tabla `(municipio → PGA, Ss, S1)` para los
**1 117 municipios** del catálogo DANE/NSR-10.

Hasta que este flujo se complete, el motor CCP-14 opera con un **seed de 32
ciudades principales** (`ccp14_cities_seed.json`). El seed es suficiente para
validar el pipeline end-to-end, pero los sitios fuera del seed devuelven 404
y hay que usar el endpoint "from-params" con un estudio particular.

---

## Prerrequisitos

```bash
pip install matplotlib shapely pymupdf
```

## Archivos

```
apps/api/references/ccp14/
  fig_3_10_2_1_1_PGA.png   ← mapa PGA (300 DPI, extraido del PDF Sec 3)
  fig_3_10_2_1_2_Ss.png    ← mapa Ss
  fig_3_10_2_1_3_S1.png    ← mapa S1
  CCP14_seccion_310_normativa.md
  digitized/               ← salida de la herramienta (creado on-demand)
```

## Flujo

### Paso 1 — Digitalizar los 3 mapas (uno por uno)

```bash
python apps/api/scripts/ccp14_digitize_maps.py --map PGA
python apps/api/scripts/ccp14_digitize_maps.py --map Ss
python apps/api/scripts/ccp14_digitize_maps.py --map S1
```

Cada corrida es interactiva en matplotlib:

1. **Fase A — Georreferenciación.**
   La imagen aparece; haces click sobre al menos 4 intersecciones conocidas
   de la grilla lat/lon (las líneas verticales son longitud, las horizontales
   latitud, marcadas en los bordes). Para cada click, la consola pide
   `lon, lat` separados por coma (la **longitud en Colombia es negativa**).

   Esquinas típicas útiles como anchors (aproximadas):
   - `-80, 0` (SW, cerca de la frontera con Ecuador en la costa Pacífica)
   - `-66, 0` (SE, cerca de la Amazonía oriental)
   - `-80, 12` (NW, frente a Panamá)
   - `-66, 12` (NE, cerca de la Guajira)

   Cierra la ventana (⨯) cuando tengas ≥4 anchors.

2. **Fase B — Polígonos por zona.**
   Se abre una ventana por cada zona de la leyenda (11 para PGA, 13 para Ss,
   15 para S1). Trazas con el mouse el contorno de la región asociada a ese
   valor, y presionas **ENTER** para cerrarlo. Si una zona no existe (región
   sin cobertura), presiona ENTER sin clicks.

   **Pro tip**: el mapa tiene los valores escalados en milésimos de g en la
   figura (ver nota del Art. C3.10.2.1 del código), pero los valores asignados
   automáticamente en la herramienta ya están en fracción de g. No multipliques
   nada.

Al finalizar cada mapa queda guardado:
- `digitized/<MAP>_georef.json`   (affine pixel → lon/lat)
- `digitized/<MAP>_polygons.json` (los polígonos cerrados en lon/lat)

### Paso 2 — Combinar todo

Una vez digitalizados los 3:

```bash
python apps/api/scripts/ccp14_digitize_maps.py --merge
```

Esto:
1. Carga los 3 archivos de polígonos.
2. Carga los 1 117 municipios NSR-10 que tienen `lat/lon`.
3. Para cada municipio, hace point-in-polygon contra las 3 capas → asigna
   `(PGA, Ss, S1)`.
4. Escribe `packages/engine/src/engine/seismic/ccp14_cities_full.json`
   con el formato completo (misma estructura que el seed).

### Paso 3 — Activar el catálogo completo

Edita `packages/engine/src/engine/seismic/ccp14_data.py` y cambia la línea:

```python
_CITIES_JSON = Path(__file__).parent / "ccp14_cities_seed.json"
```

por:

```python
_CITIES_JSON = Path(__file__).parent / "ccp14_cities_full.json"
```

Corre los tests (`pytest tests/test_seismic_ccp14.py`) y rebuild del container:

```bash
docker compose -f docker-compose.prod.yml build worker api web
docker compose -f docker-compose.prod.yml up -d
```

Verifica la cardinalidad del nuevo catálogo:

```bash
curl -s http://localhost:7000/api/v1/seismic/ccp14/municipios/stats | jq .total
# → esperado ~1100
```

---

## Checklist de validación

Después del merge, comprobar manualmente contra el PDF que:

- [ ] **Bogotá D.C.** cae en una zona PGA ≈ 0.20
- [ ] **Cali** cae en una zona PGA ≈ 0.30 o 0.35
- [ ] **Bucaramanga** cae en una zona PGA ≈ 0.30 (Nido de B/manga)
- [ ] **Cúcuta** cae en una zona PGA ≈ 0.35–0.40
- [ ] **Leticia**, **Mitú**, **Inírida** caen en zona PGA = 0.05
- [ ] **Cartagena**, **Barranquilla**, **Santa Marta** caen en zona PGA ≈ 0.10
- [ ] **Quibdó** y pacífico chocoano caen en zona PGA ≈ 0.35

Si alguno no coincide, revisar la georreferenciación del mapa correspondiente
(archivo `digitized/<MAP>_georef.json`) y re-digitalizar.

---

## Alternativa: usar `--merge` incrementalmente

Si no completas los 3 mapas pero quieres un merge parcial, la herramienta
emite `no_cubiertos_fuera_poligono` en el `_meta` del JSON de salida, lo que
te deja ver cuáles municipios aún no están asignados. Puedes correr el merge
tantas veces como quieras mientras extiendes los polígonos de cada mapa.
