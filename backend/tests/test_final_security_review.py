"""Final security review: every protected route requires login, isolation between datasets, cleanup defaults, production guards."""
import asyncio
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.core import persistence
from app.core.auth import COOKIE_NAME, hash_password
from app.core.session_store import store
from app.main import app

PASSWORD = "Correct-horse-battery-42!"
SECRET = "test-only-secret-00000000000000000000000000000000"
BACKEND = Path(__file__).resolve().parents[1]
# Bootstrap is intentionally reachable without a session only while the
# one-time setup secret is configured; its route-level tests verify that gate.
PUBLIC = {"/api/auth/status", "/api/auth/login", "/api/auth/bootstrap", "/api/healthz", "/api/readyz"}
NON_API = {"/", "/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}


@pytest.fixture
def auth_env(monkeypatch, tmp_path):
    monkeypatch.setenv("SG_INSIGHT_AUTH_PASSWORD_HASH", hash_password(PASSWORD))
    monkeypatch.setenv("SG_INSIGHT_SESSION_SECRET", SECRET)
    monkeypatch.setattr(persistence, "DATA_DIR", tmp_path)
    monkeypatch.setattr(persistence, "DB_PATH", tmp_path / "sessions.db")
    monkeypatch.setattr(persistence, "VERSIONS_DIR", tmp_path / "versions")
    persistence.init_db()
    store._sessions.clear()
    return tmp_path


def _upload(client):
    df = pd.DataFrame({"a": range(30), "b": [i % 3 for i in range(30)]})
    return client.post("/api/dataset/upload", files={"file": ("d.csv", df.to_csv(index=False).encode(), "text/csv")}).json()["dataset_id"]


def _routes():
    """Every (method, path) the application exposes, from the OpenAPI schema (reliable across FastAPI versions)."""
    out = []
    for path, item in app.openapi()["paths"].items():
        if path.startswith("/api/") and path not in PUBLIC:
            out += [(m.upper(), path) for m in item if m.upper() in {"GET", "POST", "PUT", "PATCH", "DELETE"}]
    return out


def test_every_non_public_api_route_requires_login(auth_env):
    routes = _routes()
    assert len(routes) > 40 and ("DELETE", "/api/dataset/{dataset_id}") in routes     # sanity: enumeration is real
    anonymous = TestClient(app)
    leaked = []
    for method, path in routes:
        url = re.sub(r"\{[^}]+\}", str(uuid.uuid4()), path)
        r = anonymous.request(method, url, json={})
        if r.status_code != 401:
            leaked.append((method, path, r.status_code))
    assert leaked == []                                                                # includes delete, exports, reports, ML, filters


def test_only_expected_routes_exist_outside_api():
    schema_paths = set(app.openapi()["paths"])
    assert {p for p in schema_paths if not p.startswith("/api/")} <= {"/"}
    top_level = {getattr(r, "path", None) for r in app.routes} - {None}
    assert {p for p in top_level if not p.startswith("/api/")} <= NON_API


def test_forged_and_malformed_session_cookies_are_rejected_everywhere(auth_env):
    c = TestClient(app)
    for cookie in ("forged.token.value", "", "a" * 500, "..%2f..%2fetc%2fpasswd"):
        c.cookies.set(COOKIE_NAME, cookie)
        assert c.get("/api/dataset/samples").status_code == 401
        assert c.delete(f"/api/dataset/{uuid.uuid4()}").status_code == 401


def test_bootstrap_is_unavailable_without_the_one_time_setup_secret(auth_env):
    response = TestClient(app).post("/api/auth/bootstrap", json={
        "username": "firstadmin",
        "password": PASSWORD,
        "bootstrap_token": "not-a-valid-bootstrap-token-1234567890",
    })
    assert response.status_code == 404


# ------------------------------------------------------------------ isolation between datasets
def test_deleting_one_dataset_never_touches_another(auth_env):
    with TestClient(app) as c:
        assert c.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        a, b = _upload(c), _upload(c)
        with persistence._connect() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS recommendation_status (dataset_id TEXT, rec_key TEXT)")
            conn.executemany("INSERT INTO recommendation_status VALUES (?, 'k')", [(a,), (b,)])
        b_files = sorted(p.name for p in (persistence.VERSIONS_DIR / b).iterdir())
        assert c.delete(f"/api/dataset/{a}").status_code == 200
        assert sorted(p.name for p in (persistence.VERSIONS_DIR / b).iterdir()) == b_files
        with persistence._connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM recommendation_status WHERE dataset_id=?", (b,)).fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM sessions WHERE dataset_id=?", (b,)).fetchone()[0] == 1
        assert c.get(f"/api/dataset/{b}/profile").status_code == 200


@pytest.mark.parametrize("bad_id", ["..", "../versions", "..%2fsessions.db", "%2e%2e", "a/../../x", "/etc", "..\\x", "*", "' OR 1=1 --"])
def test_traversal_style_dataset_ids_cannot_delete_anything(auth_env, bad_id):
    sentinel = auth_env / "sentinel.txt"
    sentinel.write_text("keep")
    with TestClient(app) as c:
        assert c.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        keep = _upload(c)
        assert c.delete(f"/api/dataset/{bad_id}").status_code in (404, 405)
        with pytest.raises(ValueError):
            persistence.delete_session(bad_id)                                          # the storage layer refuses too
        assert sentinel.read_text() == "keep" and (persistence.VERSIONS_DIR / keep).exists()
        assert (auth_env / "sessions.db").exists()


# ------------------------------------------------------------------ cleanup can never run unexpectedly
def _run_one_purge_iteration(monkeypatch, calls):
    import app.main as main
    from app.core import persistence

    class Stop(BaseException):
        pass

    async def stop_after_first(_seconds):
        raise Stop()

    monkeypatch.setattr(main.asyncio, "sleep", stop_after_first)
    # These loop tests must not inspect the packaged project data directory.
    monkeypatch.setattr(persistence, "list_owner_ids", lambda: [])
    monkeypatch.setattr(store, "purge", lambda ttl, cap: calls.append((ttl, cap)) or 0)
    with pytest.raises(Stop):
        asyncio.run(main._purge_loop())


def test_cleanup_loop_does_nothing_unless_an_operator_opts_in(monkeypatch):
    for name in ("SG_INSIGHT_SESSION_TTL_HOURS", "SG_INSIGHT_MAX_SESSIONS"):
        monkeypatch.delenv(name, raising=False)
    calls = []
    _run_one_purge_iteration(monkeypatch, calls)
    assert calls == []
    for bad in ("0", "-3", "abc", ""):
        monkeypatch.setenv("SG_INSIGHT_SESSION_TTL_HOURS", bad)
        monkeypatch.setenv("SG_INSIGHT_MAX_SESSIONS", bad)
        _run_one_purge_iteration(monkeypatch, calls)
    assert calls == []                                                                  # invalid or zero values never enable it


def test_cleanup_runs_only_with_explicit_positive_settings(monkeypatch):
    monkeypatch.setenv("SG_INSIGHT_SESSION_TTL_HOURS", "72")
    monkeypatch.setenv("SG_INSIGHT_MAX_SESSIONS", "300")
    calls = []
    _run_one_purge_iteration(monkeypatch, calls)
    assert calls == [(72.0, 300)]


def test_shipped_deployment_files_do_not_enable_cleanup():
    import yaml
    root = BACKEND.parent
    compose = (root / "docker-compose.yml").read_text()
    assert "SG_INSIGHT_SESSION_TTL_HOURS=${SG_INSIGHT_SESSION_TTL_HOURS:-0}" in compose
    assert "SG_INSIGHT_MAX_SESSIONS=${SG_INSIGHT_MAX_SESSIONS:-0}" in compose
    for name in ("backend/Dockerfile", "Dockerfile.render"):
        text = (root / name).read_text()
        assert "SESSION_TTL_HOURS" not in text and "MAX_SESSIONS" not in text, name
    # The free Render blueprint may enable idle cleanup ONLY because it has no persistent disk (nothing durable to lose).
    service = yaml.safe_load((root / "render.yaml").read_text())["services"][0]
    if any("SESSION_TTL_HOURS" in e["key"] or "MAX_SESSIONS" in e["key"] for e in service["envVars"]):
        assert service["plan"] == "free" and "disk" not in service


# ------------------------------------------------------------------ production startup guards (real subprocesses)
def _boot(_code=None, **env):
    base = {k: v for k, v in os.environ.items() if not k.startswith(("SG_INSIGHT", "CORS", "ENVIRONMENT", "RENDER"))}
    base.update({"SG_INSIGHT_DATA_DIR": "/tmp/sg-final-review", "ENVIRONMENT": "production", "CORS_ORIGINS": "https://app.example.com"})
    base.update(env)
    code = _code or ("import app.main as m; print(sorted(getattr(r, 'path', '') for r in m.app.routes if getattr(r, 'path', '') in "
                     "('/docs', '/redoc', '/openapi.json')))")
    return subprocess.run([sys.executable, "-c", code], cwd=BACKEND, env=base, capture_output=True, text=True, timeout=90)


def test_production_requires_authentication_configuration():
    assert "Production startup requires" in _boot().stderr


def test_production_rejects_a_short_signing_secret():
    r = _boot(SG_INSIGHT_AUTH_PASSWORD_HASH=hash_password(PASSWORD), SG_INSIGHT_SESSION_SECRET="too-short")
    assert r.returncode != 0 and "at least 32 bytes" in r.stderr


def test_misconfigured_production_is_rejected_before_the_analytics_stack_is_imported():
    """Startup validation must not depend on importing pandas/scikit-learn/scipy/matplotlib (via the routers): a rejected
    production start fails immediately instead of after the full import, which is slow on a cold Windows machine."""
    code = ("import sys\n"
            "try:\n    import app.main\nexcept RuntimeError as exc:\n    print('REJECTED:', exc)\n"
            "print('ANALYTICS_STACK_LOADED:', any(m in sys.modules for m in ('sklearn', 'scipy', 'matplotlib')))")
    r = _boot(_code=code, SG_INSIGHT_AUTH_PASSWORD_HASH=hash_password(PASSWORD), SG_INSIGHT_SESSION_SECRET="too-short")
    assert "REJECTED: SG_INSIGHT_SESSION_SECRET must contain at least 32 bytes" in r.stdout, r.stderr
    assert "ANALYTICS_STACK_LOADED: False" in r.stdout


@pytest.mark.parametrize("origins,message", [("*", "exact"), ("https://app.example.com/", "trailing"), ("http://app.example.com", "HTTPS")])
def test_production_rejects_unsafe_cors_origins(origins, message):
    r = _boot(CORS_ORIGINS=origins, SG_INSIGHT_AUTH_PASSWORD_HASH=hash_password(PASSWORD), SG_INSIGHT_SESSION_SECRET=SECRET)
    assert r.returncode != 0 and message in r.stderr


def test_valid_production_config_boots_and_hides_api_docs():
    r = _boot(SG_INSIGHT_AUTH_PASSWORD_HASH=hash_password(PASSWORD), SG_INSIGHT_SESSION_SECRET=SECRET)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "[]"                                                     # /docs, /redoc, /openapi.json removed


# ------------------------------------------------------------------ Render blueprint: persistent single service, same origin
def test_render_blueprint_is_a_persistent_single_service_same_origin_design():
    import yaml
    text = (BACKEND.parent / "render.yaml").read_text()
    doc = yaml.safe_load(text)
    assert len(doc["services"]) == 1
    svc = doc["services"][0]
    assert svc["plan"] == "starter" and svc["disk"]["mountPath"] == "/app/data"
    assert svc["disk"]["sizeGB"] >= 1
    assert svc["dockerfilePath"] == "./Dockerfile.render" and svc["dockerContext"] == "."
    env = {e["key"]: e for e in svc["envVars"]}
    assert env["ENVIRONMENT"]["value"] == "production" and env["SG_INSIGHT_COOKIE_SECURE"]["value"] == "true"
    assert env["SG_INSIGHT_SERVE_FRONTEND"]["value"] == "true"                          # UI + API share one origin
    assert env["CORS_ORIGINS"].get("sync") is False and "VITE_API_URL" not in env          # UI + API share one origin
    for secret in ("OLLAMA_API_KEY", "OLLAMA_BASE_URL"):
        assert env[secret].get("sync") is False and "value" not in env[secret]           # set in the dashboard, never committed
    assert env["SG_INSIGHT_SESSION_SECRET"].get("generateValue") is True
    assert "hf_" not in text and "scrypt$" not in text                                   # no committed tokens or hashes
