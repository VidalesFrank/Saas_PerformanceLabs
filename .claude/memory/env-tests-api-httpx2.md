---
name: env-tests-api-httpx2
description: Los tests de API con TestClient no arrancan en el venv local porque falta httpx2, que tampoco está en requirements.txt
metadata:
  type: project
---

Al 2026-12-10, starlette 1.6.0 exige `httpx2` para `fastapi.testclient`. No está instalado en `.venv`
ni declarado en `apps/api/requirements.txt`: pytest falla al recolectar con `RuntimeError: ... requires
the httpx2 package`.

**Why:** parece un fallo del código, pero es solo el entorno.
**How to apply:** instalar `httpx2` en una carpeta temporal con `pip install --target <dir>` y correr
pytest con `PYTHONPATH=<dir>`, o proponer declararlo como dependencia de desarrollo.
Relacionado: [[env-openseespy-windows-python312]].
