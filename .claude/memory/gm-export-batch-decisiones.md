---
name: gm-export-batch-decisiones
description: Exportación múltiple de registros sísmicos (Excel/TXT) — decisiones no obvias sobre RotD50, unidades, nombres y límites (2026-12-10)
metadata:
  type: project
---

Desde /ground-motion, "Exportar registros" descarga varios registros a la vez en Excel o TXT
(`io/batch_export.py`, endpoint `POST /records/export-batch`). Decisiones a respetar:

- **RotD50 no se calcula**: es el espectro tabulado del flatfile CEER, un dato de la estación.
  NS y EW comparten curva, por eso el comparativo y el botón "RotD50 (1 por estación)" no los repiten.
- **Señales en "counts"** se exportan como counts, nunca divididas por g.
- **Nombres únicos sin distinguir mayúsculas**: Niza y NIZA son estaciones distintas, pero Excel y
  Windows las consideran iguales; al repetido se le agrega `_2`.
- **Límites**: 500 registros, o 20 si se incluye la señal (~100 000 filas por registro). El 20 está
  duplicado en el router (`_MAX_EXPORT_SIGNALS`) y en `ground-motion/page.tsx`.

**Why:** dividir counts por g o repetir el RotD50 por componente daría resultados engañosos.
**How to apply:** al tocar la exportación, correr `tests/test_gm_batch_export.py`; ver
[[env-tests-api-httpx2]] para poder ejecutarlo y [[project-ground-motion-module]] para el módulo.
