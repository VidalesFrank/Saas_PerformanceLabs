"""Exportación de varios registros sísmicos (POST /ground-motion/records/export-batch)."""
import io
import zipfile

import numpy as np
import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.engine.ground_motion.io.batch_export import unique_names
from app.main import app
from app.models import GroundMotionRecord, User

client = TestClient(app)
URL = "/api/v1/ground-motion/records/export-batch"
SA = [[0.02, 0.1], [0.5, 0.25], [1.0, 0.05]]
ACC = np.array([0.0, 0.1, -0.2, 0.05, 0.0])


@pytest.fixture(scope="module")
def ctx(tmp_path_factory):
    cred = {"email": "batch@example.com", "password": "supersecret1"}
    client.post("/api/v1/auth/register", json={**cred, "full_name": "Batch"})
    token = client.post("/api/v1/auth/login", json=cred).json()["access_token"]
    at2 = tmp_path_factory.mktemp("at2") / "Niza_EW.AT2"
    at2.write_text("CEER\nEV, NIZA, EW\nUNITS OF G\nNPTS= 5, DT= 0.0100 SEC,\n" + " ".join(map(str, ACC)))

    def rec(name, station, comp, sa=None, src=None, **md):
        return GroundMotionRecord(
            name=name, source_file=src, owner_id=uid, dt=0.01 if src else None,
            metadata_json={"campaign": "c", "region": "R", "station": station, "component": comp,
                           "source_format": "CEER", "ceer_sa_rotd50": sa, **md})

    with SessionLocal() as db:
        uid = db.query(User).filter(User.email == cred["email"]).one().id
        rows = [
            rec("Niza_EW", "Niza", "EW", SA, str(at2)),
            rec("Niza_NS", "Niza", "NS", SA, str(at2)),
            rec("NIZA_EW", "NIZA", "EW"),
            rec("=MADOS_RotD50", "MADOS", "RotD50", [[0.5, 0.3]], flatfile_only=True),
        ]
        db.add_all(rows)
        db.commit()
        ids = [r.id for r in rows]
    yield {"Authorization": f"Bearer {token}"}, ids
    with SessionLocal() as db:
        db.query(GroundMotionRecord).filter(GroundMotionRecord.id.in_(ids)).delete()
        db.commit()


def test_unique_names_ignores_case_and_length():
    out = unique_names(["Niza_EW", "NIZA_EW", "a" * 40, "a" * 40, "Resumen", "x/y:z"], 31, ("Resumen",))
    assert len({n.lower() for n in out}) == 6
    assert all(len(n) <= 31 for n in out)
    assert out[0] == "Niza_EW" and "resumen" not in [n.lower() for n in out]


def test_xlsx_one_sheet_per_record_and_comparison(ctx):
    headers, ids = ctx
    r = client.post(URL, json={"record_ids": ids}, headers=headers)
    assert r.status_code == 200, r.text
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Resumen", "RotD50", "Niza_EW", "Niza_NS", "NIZA_EW_2", "MADOS_RotD50"]
    rows = list(wb["RotD50"].values)
    assert rows[0] == ("T (s)", "Niza (g)", "MADOS (g)")       # NS/EW no se repiten
    assert rows[2] == (0.5, 0.25, 0.3) and rows[1] == (0.02, 0.1, None)
    cells = [row[:2] for row in wb["Niza_EW"].values]
    i = cells.index(("T (s)", "Sa RotD50 (g)"))
    assert cells[i + 1:i + 4] == [tuple(p) for p in SA]
    assert any("Sin espectro RotD50" in str(row[0]) for row in wb["NIZA_EW_2"].values)
    assert wb["MADOS_RotD50"]["A1"].value == "=MADOS_RotD50" and wb["MADOS_RotD50"]["A1"].data_type != "f"


def test_xlsx_signal_in_g_and_missing_signal_is_explained(ctx):
    headers, ids = ctx
    r = client.post(URL, json={"record_ids": [ids[0], ids[3]], "include_signal": True}, headers=headers)
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    cols = [row[3:5] for row in wb["Niza_EW"].values]
    i = cols.index(("t (s)", "acc_EW (g)"))
    data = np.array(cols[i + 1:i + 6], dtype=float)
    np.testing.assert_allclose(data[:, 0], np.arange(5) * 0.01)
    np.testing.assert_allclose(data[:, 1], ACC, atol=1e-12)
    assert any("solo tiene espectro tabulado" in str(row[0]) for row in wb["MADOS_RotD50"].values)


def test_txt_single_and_zip(ctx):
    headers, ids = ctx
    r = client.post(URL, json={"record_ids": ids[:1], "format": "txt"}, headers=headers)
    assert r.headers["content-type"].startswith("text/plain")
    np.testing.assert_allclose(np.loadtxt(io.StringIO(r.text)), SA)

    r = client.post(URL, json={"record_ids": ids, "format": "txt", "include_signal": True}, headers=headers)
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    assert {"Niza_EW_RotD50.txt", "Niza_EW_senal.txt", "Resumen.txt", "RotD50_comparativo.txt"} <= set(names)
    assert len({n.lower() for n in names}) == len(names)
    np.testing.assert_allclose(np.loadtxt(io.StringIO(z.read("Niza_EW_senal.txt").decode()))[:, 1], ACC, atol=1e-9)


def test_rejections(ctx):
    headers, ids = ctx
    assert client.post(URL, json={"record_ids": ids}).status_code == 401
    assert client.post(URL, json={"record_ids": []}, headers=headers).status_code == 422
    assert client.post(URL, json={"record_ids": ["nope"]}, headers=headers).status_code == 404
    assert client.post(URL, json={"record_ids": ids, "include_rotd50": False}, headers=headers).status_code == 422
    many = [str(i) for i in range(21)]
    assert client.post(URL, json={"record_ids": many, "include_signal": True}, headers=headers).status_code == 422
