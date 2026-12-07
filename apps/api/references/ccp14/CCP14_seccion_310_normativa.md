# CCP-14 Sección 3.10 — Efectos Sísmicos (EQ)

Referencia normativa extraída del **Código Colombiano de Diseño de Puentes CCP-14**
(INVIAS / AIS, 2014) · Sección 3 "Cargas y Factores de Carga".

---

## 3.10.1 Generalidades

- **Sismo de diseño**: 7% de probabilidad de excedencia en 75 años ≈ **1 000 años**
  de periodo de retorno promedio.
- **Nivel de desempeño**: baja probabilidad de colapso, se admite daño significativo
  e interrupción del servicio.
- (NSR-10 usa 475 años → CCP-14 es ~2× más severo para la misma ubicación/suelo.)

## 3.10.2.1 Procedimiento General — Amenaza Sísmica

Tres parámetros obtenidos de mapas nacionales (Apéndice del Código):

| Parámetro | Fig. | Significado |
|-----------|------|-------------|
| `PGA`     | 3.10.2.1-1 | Aceleración pico horizontal del terreno (en roca B) |
| `Ss`      | 3.10.2.1-2 | Aceleración espectral horizontal para T = 0.2 s, ξ=5% |
| `S1`      | 3.10.2.1-3 | Aceleración espectral horizontal para T = 1.0 s, ξ=5% |

Los tres mapas son por **zonas discretas** (no isolíneas continuas) numeradas con
una tabla de equivalencia en la leyenda:

**Mapa PGA — 11 zonas:**
```
1→0.05  2→0.10  3→0.15  4→0.20  5→0.25  6→0.30
7→0.35  8→0.40  9→0.45  10→0.50 11→0.55
```

**Mapa Ss — 13 zonas:**
```
1→0.10  2→0.20  3→0.30  4→0.40  5→0.50  6→0.60  7→0.70
8→0.80  9→0.90  10→1.00 11→1.10 12→1.20 13→1.30
```

**Mapa S1 — 15 zonas:**
```
1→0.05  2→0.10  3→0.15  4→0.20  5→0.25  6→0.30  7→0.35  8→0.40
9→0.45  10→0.50 11→0.55 12→0.60 13→0.65 14→0.70 15→0.75
```

Los valores son **fracciones de g**. Interpolación lineal sólo entre líneas de
contorno (aquí no aplica: las zonas son uniformes por región).

## 3.10.3.1 Tipos de Perfil de Suelo

Idéntico a NSR-10 Tabla A.2.4-1, con la única excepción que en Perfil E (espesor
> 3 m) el límite para `su` es 50 kPa (NSR-10 lo fija también en 50 kPa, nota al pie).

| Tipo | Criterio principal (`vs,30`) |
|------|------------------------------|
| A    | > 1500 m/s (roca competente) |
| B    | 760 ≤ vs < 1500 m/s (roca blanda — referencia) |
| C    | 360 ≤ vs < 760 m/s (suelo denso / roca blanda) |
| D    | 180 ≤ vs < 360 m/s (suelo rígido) |
| E    | < 180 m/s |
| F    | Requiere estudio particular (licuable, turba, arcilla alta plasticidad, etc.) |

## 3.10.3.2 Factores de Sitio

### Tabla 3.10.3.2-1 — `Fpga` (periodo cero)

| Perfil | PGA≤0.10 | 0.20 | 0.30 | 0.40 | ≥0.50 |
|--------|---------:|-----:|-----:|-----:|------:|
| A      | 0.8      | 0.8  | 0.8  | 0.8  | 0.8   |
| B      | 1.0      | 1.0  | 1.0  | 1.0  | 1.0   |
| C      | 1.2      | 1.2  | 1.1  | 1.0  | 1.0   |
| D      | 1.6      | 1.4  | 1.2  | 1.1  | 1.0   |
| E      | 2.5      | 1.7  | 1.2  | 0.9  | 0.9   |
| F      | Estudio particular (análisis amplificación de onda)       |

### Tabla 3.10.3.2-2 — `Fa` (periodos cortos, T≈0.2s)

| Perfil | Ss≤0.25 | 0.50 | 0.75 | 1.00 | ≥1.25 |
|--------|--------:|-----:|-----:|-----:|------:|
| A      | 0.8     | 0.8  | 0.8  | 0.8  | 0.8   |
| B      | 1.0     | 1.0  | 1.0  | 1.0  | 1.0   |
| C      | 1.2     | 1.2  | 1.1  | 1.0  | 1.0   |
| D      | 1.6     | 1.4  | 1.2  | 1.1  | 1.0   |
| E      | 2.5     | 1.7  | 1.2  | 0.9  | 0.9   |

### Tabla 3.10.3.2-3 — `Fv` (periodos largos, T≈1.0s)

| Perfil | S1≤0.10 | 0.20 | 0.30 | 0.40 | ≥0.50 |
|--------|--------:|-----:|-----:|-----:|------:|
| A      | 0.8     | 0.8  | 0.8  | 0.8  | 0.8   |
| B      | 1.0     | 1.0  | 1.0  | 1.0  | 1.0   |
| C      | 1.7     | 1.6  | 1.5  | 1.4  | 1.3   |
| D      | 2.4     | 2.0  | 1.8  | 1.6  | 1.5   |
| E      | 3.5     | 3.2  | 2.8  | 2.4  | 2.4   |

## 3.10.4 Caracterización de la Amenaza Sísmica

### 3.10.4.2 Coeficiente Elástico de Respuesta Sísmica `Csm`

Parámetros derivados:

```
As  = Fpga · PGA                      (ec. 3.10.4.2-2)
SDs = Fa   · Ss                       (ec. 3.10.4.2-3)
SD1 = Fv   · S1                       (ec. 3.10.4.2-6)
Ts  = SD1 / SDs
T0  = 0.2 · Ts
```

Espectro de 3 ramas:

```
T ≤ T0        :   Csm = As + (SDs − As) · (T / T0)      (ec. 3.10.4.2-1)
T0 < T ≤ Ts   :   Csm = SDs                             (ec. 3.10.4.2-4)
T  > Ts       :   Csm = SD1 / T                         (ec. 3.10.4.2-5)
```

Diferencias clave vs NSR-10:
- **Rama ascendente**: arranca en `As` (no 0.4·SDs) y crece hasta `SDs` en `T0`.
- **Rama descendente**: `SD1/T` (igual que NSR-10 entre Ts y TL), pero **sin
  cortoe en TL** — la hipérbola continúa indefinidamente (comentario C3.10.4.1
  advierte que para T > ~3 s el espectro puede ser conservador).
- **Sin factor de importancia I que multiplique directamente** el espectro
  (como sí hace NSR-10 A.2.5). La clasificación operacional afecta vía **R**
  (factor de modificación de respuesta), no vía amplitud del espectro.

## 3.10.5 Clasificación Operacional

| Categoría   | Descripción |
|-------------|-------------|
| Crítico     | Debe permanecer operativo tras un sismo severo (defensa, emergencia) |
| Esencial    | Debe estar operativo tras el sismo de diseño (rutas vitales) |
| Otros       | Puentes regulares |

## 3.10.6 Zonas de Desempeño Sísmico (Tabla 3.10.6-1)

Según `SD1`:

| Zona | Rango `SD1` |
|------|-------------|
| 1    | SD1 < 0.15 |
| 2    | 0.15 ≤ SD1 < 0.30 |
| 3    | 0.30 ≤ SD1 < 0.50 |
| 4    | 0.50 ≤ SD1 |

## 3.10.7.1 Factores de Modificación de Respuesta `R` — Subestructuras

| Subestructura | Crítica | Esencial | Otra |
|---------------|--------:|---------:|-----:|
| Pilares tipo muro (dimensión mayor)       | 1.5 | 1.5 | 2.0 |
| Pórticos RC — pilas verticales            | 1.5 | 2.0 | 3.0 |
| Pórticos RC — con pilas inclinadas        | 1.5 | 1.5 | 2.0 |
| Columnas solas                            | 1.5 | 2.0 | 3.0 |
| Pórticos acero/compuesto — pilas vert.    | 1.5 | 3.5 | 5.0 |
| Pórticos acero/compuesto — pilas inclin.  | 1.5 | 2.0 | 3.0 |
| Pórticos con múltiples columnas           | 1.5 | 3.5 | 5.0 |

## 3.10.7.1-2 Factores `R` para Conexiones (todas las categorías)

| Conexión | R |
|----------|---|
| Superestructura a estribo                      | 0.8 |
| Juntas de expansión en vano                    | 0.8 |
| Columnas/pilares/pilas a viga o superestructura| 1.0 |
| Columnas o pilares a la cimentación            | 1.0 |
