"""v1.1 security audit regression tests: authorization coverage, hostile input, export safety, CORS."""
import io
import re

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.core.auth import hash_password
from app.main import app

PASSWORD = "Correct-horse-battery-42!"
PUBLIC = {"/", "/api/auth/status", "/api/auth/login", "/api/auth/bootstrap", "/api/healthz", "/api/readyz"}


@pytest.fixture
def secured(monkeypatch):
    monkeypatch.setenv("SG_INSIGHT_AUTH_PASSWORD_HASH", hash_password(PASSWORD))
    monkeypatch.setenv("SG_INSIGHT_SESSION_SECRET", "test-only-session-secret-00000000000000000000000000000000")
    monkeypatch.setenv("SG_INSIGHT_RATE_LIMIT_ENABLED", "false")


def _login(client):
    assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200


def _upload(client, csv: bytes, name="d.csv"):
    r = client.post("/api/dataset/upload", files={"file": (name, csv, "text/csv")})
    assert r.status_code == 200, r.text
    return r.json()["dataset_id"]


def test_every_documented_endpoint_requires_login_except_the_public_allowlist(secured):
    spec = app.openapi()["paths"]
    assert len(spec) > 50                                               # guard: the enumeration really covers the API
    with TestClient(app, raise_server_exceptions=False) as client:
        unprotected = []
        for path, ops in spec.items():
            url = re.sub(r"\{[^}]+\}", "00000000-0000-0000-0000-000000000000", path)
            for method in ops:
                if method.upper() in ("GET", "POST", "PUT", "PATCH", "DELETE") and url not in PUBLIC:
                    r = client.request(method.upper(), url, json={} if method != "get" else None)
                    if r.status_code != 401:
                        unprotected.append((method, path, r.status_code))
        assert unprotected == []


def test_interactive_docs_and_schema_are_operator_only_when_login_is_enabled(secured):
    with TestClient(app) as client:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert client.get(path).status_code == 401
        _login(client)
        assert client.get("/openapi.json").status_code == 200


@pytest.mark.parametrize("bad_id", ["../../etc/passwd", "..%2f..%2fetc%2fpasswd", "a/../b", "%00", "x" * 300, "' OR 1=1 --"])
def test_hostile_dataset_ids_never_reach_the_filesystem_or_database(secured, bad_id):
    with TestClient(app, raise_server_exceptions=False) as client:
        _login(client)
        for method, url in (("get", f"/api/dataset/{bad_id}/profile"), ("delete", f"/api/dataset/{bad_id}"),
                            ("get", f"/api/dataset/{bad_id}/versions/1/export")):
            r = getattr(client, method)(url)
            assert r.status_code in (400, 404, 405, 422), (url, r.status_code)


@pytest.mark.parametrize("name,payload", [
    ("exe.csv", b"MZ\x90\x00" + b"\x00" * 64), ("empty.csv", b""), ("notes.txt", b"a,b\n1,2"),
    ("fake.xlsx", b"not a zip"), ("fake.xls", b"\xd0\xcf\x11\xe0garbage"),
])
def test_hostile_uploads_are_rejected_cleanly_not_with_a_server_error(secured, name, payload):
    with TestClient(app, raise_server_exceptions=False) as client:
        _login(client)
        r = client.post("/api/dataset/upload", files={"file": (name, payload, "application/octet-stream")})
        assert 400 <= r.status_code < 500, r.text


def test_upload_filename_is_never_used_as_a_path(secured, tmp_path):
    with TestClient(app) as client:
        _login(client)
        did = _upload(client, b"a,b\n1,2\n3,4\n", "../../evil name.csv")
        r = client.get(f"/api/dataset/{did}/versions/1/export?format=csv")
        assert r.status_code == 200
        disposition = r.headers["content-disposition"]
        assert ".." not in disposition and "/" not in disposition


def test_evil_origin_is_blocked_for_state_changes_and_gets_no_cors_grant(secured):
    with TestClient(app) as client:
        _login(client)
        did = _upload(client, b"a,b\n1,2\n3,4\n")
        preflight = client.options("/api/dataset/upload", headers={"Origin": "https://evil.example",
                                                                   "Access-Control-Request-Method": "POST"})
        assert "access-control-allow-origin" not in preflight.headers
        assert client.delete(f"/api/dataset/{did}", headers={"Origin": "https://evil.example"}).status_code == 403
        assert client.get(f"/api/dataset/{did}/profile").status_code == 200       # still there


def test_security_headers_present_on_api_responses():
    with TestClient(app) as client:
        h = client.get("/api/healthz").headers
        assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY"
        assert h["cache-control"] == "no-store" and "referrer-policy" in h


# ------------------------------------------------------------------ export safety (formula injection)
EVIL = ["=HYPERLINK(\"http://evil\",\"x\")", "@SUM(1+1)", "+cmd|' /C calc'!A0", "-2+3+cmd", "\t=1+1", "+1 555 0100", "-12", "plain"]


def _evil_csv():
    return pd.DataFrame({"txt": EVIL, "n": range(len(EVIL))}).to_csv(index=False).encode()


def test_dataset_exports_do_not_contain_live_formulas_and_keep_legitimate_values(secured):
    with TestClient(app) as client:
        _login(client)
        did = _upload(client, _evil_csv())
        csv = client.get(f"/api/dataset/{did}/versions/1/export?format=csv").text
        assert "'=HYPERLINK" in csv and "'@SUM" in csv and "'+cmd" in csv and "'-2+3+cmd" in csv
        assert "+1 555 0100" in csv and "'+1 555" not in csv and ",-12" not in csv.replace("'-12", "")  # phone/number untouched
        x = client.get(f"/api/dataset/{did}/versions/1/export?format=xlsx")
        assert x.status_code == 200
        ws = load_workbook(io.BytesIO(x.content)).active
        assert [c.data_type for row in ws.iter_rows() for c in row if c.data_type == "f"] == []      # no formula cells


def test_ml_xlsx_report_cannot_carry_formulas_from_category_labels(secured):
    rows = []
    for i in range(120):
        rows.append({"x": float(i % 17), "seg": "=1+1" if i % 2 else "@evil", "label": "yes" if i % 3 else "no"})
    with TestClient(app) as client:
        _login(client)
        did = _upload(client, pd.DataFrame(rows).to_csv(index=False).encode())
        body = {"dataset_id": did, "task": "classification", "target": "label", "features": ["x", "seg"],
                "model_type": "random_forest", "format": "xlsx"}
        r = client.post("/api/dataset/ml/report", json=body)
        assert r.status_code == 200, r.text
        wb = load_workbook(io.BytesIO(r.content))
        assert [c.coordinate for ws in wb for row in ws.iter_rows() for c in row if c.data_type == "f"] == []


def test_html_reports_escape_hostile_column_names_and_values(secured):
    with TestClient(app) as client:
        _login(client)
        did = _upload(client, b"<img src=x onerror=alert(1)>,b\n<script>alert(2)</script>,1\nq,2\nr,3\n")
        r = client.post("/api/dataset/report", json={"dataset_id": did, "format": "html"})
        assert r.status_code == 200, r.text
        assert "<script>alert(2)" not in r.text and "<img src=x onerror" not in r.text


@pytest.mark.parametrize("fmt,marker", [("markdown", b""), ("pdf", b"%PDF"), ("notebook", b"nbformat")])
def test_other_report_formats_survive_hostile_names_without_server_errors(secured, fmt, marker):
    with TestClient(app, raise_server_exceptions=False) as client:
        _login(client)
        did = _upload(client, b"<img src=file:///etc/passwd>,<b>x</b> & y\n<script>1</script>,1\nq,2\nr,3\n")
        r = client.post("/api/dataset/report", json={"dataset_id": did, "format": fmt})
        assert r.status_code == 200, r.text[:300]
        assert marker in r.content


def test_html_report_keeps_legitimate_ampersands_readable(secured):
    with TestClient(app) as client:
        _login(client)
        did = _upload(client, b"R&D,value\nA & B,1\nq,2\nr,3\n")
        html = client.post("/api/dataset/report", json={"dataset_id": did, "format": "html"}).text
        assert "R&amp;D" in html and "R&amp;amp;D" not in html
