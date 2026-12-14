"""Same-origin frontend serving, production authentication guards, and a hardened Ollama client."""
import asyncio
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import httpx
import pytest

from app.engines import ollama_client
from app.engines.ollama_client import OllamaBusy, OllamaError


BACKEND_DIR = Path(__file__).resolve().parents[1]


def _patch_transport(monkeypatch, handler):
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)

    monkeypatch.setattr(ollama_client.httpx, "AsyncClient", factory)


@pytest.fixture(autouse=True)
def _fast_sleep(monkeypatch):
    real_sleep = asyncio.sleep

    async def quick(_seconds, *a, **k):
        await real_sleep(0)

    monkeypatch.setattr(ollama_client.asyncio, "sleep", quick)
    monkeypatch.setattr(ollama_client, "_gate", None)


@pytest.mark.asyncio
async def test_chat_sends_bearer_token_and_keep_alive(monkeypatch):
    seen = {}

    def handler(request):
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = request.content.decode()
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "hi"}})

    monkeypatch.setattr(ollama_client, "OLLAMA_API_KEY", "hf_secret")
    _patch_transport(monkeypatch, handler)
    result = await ollama_client.ollama_chat([{"role": "user", "content": "x"}])
    assert result["message"]["content"] == "hi"
    assert seen["auth"] == "Bearer hf_secret"
    assert '"keep_alive"' in seen["body"]


@pytest.mark.asyncio
async def test_no_authorization_header_without_key(monkeypatch):
    seen = {}

    def handler(request):
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"message": {"content": "ok"}})

    monkeypatch.setattr(ollama_client, "OLLAMA_API_KEY", "")
    _patch_transport(monkeypatch, handler)
    await ollama_client.ollama_chat([{"role": "user", "content": "x"}])
    assert seen["auth"] is None


@pytest.mark.asyncio
async def test_cold_start_503_is_retried_once(monkeypatch):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503)
        return httpx.Response(200, json={"message": {"content": "awake"}})

    _patch_transport(monkeypatch, handler)
    result = await ollama_client.ollama_chat([{"role": "user", "content": "x"}])
    assert result["message"]["content"] == "awake"
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_persistent_503_gives_a_clear_error_after_one_retry(monkeypatch):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(503)

    _patch_transport(monkeypatch, handler)
    with pytest.raises(OllamaError, match="HTTP 503"):
        await ollama_client.ollama_chat([{"role": "user", "content": "x"}])
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_rejected_token_is_reported_without_retry(monkeypatch):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(401)

    _patch_transport(monkeypatch, handler)
    with pytest.raises(OllamaError, match="OLLAMA_API_KEY"):
        await ollama_client.ollama_chat([{"role": "user", "content": "x"}])
    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_unreachable_host_retries_once_then_fails_clearly(monkeypatch):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        raise httpx.ConnectError("down", request=request)

    _patch_transport(monkeypatch, handler)
    with pytest.raises(OllamaError, match="Cannot connect"):
        await ollama_client.ollama_chat([{"role": "user", "content": "x"}])
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_queue_gives_busy_error_instead_of_piling_up(monkeypatch):
    monkeypatch.setattr(ollama_client, "OLLAMA_QUEUE_WAIT", 0.05)
    monkeypatch.setattr(ollama_client, "_gate", asyncio.Semaphore(1))
    await ollama_client._gate.acquire()  # the only slot is taken
    with pytest.raises(OllamaBusy, match="busy"):
        await ollama_client.ollama_chat([{"role": "user", "content": "x"}])


@pytest.mark.asyncio
async def test_slot_is_released_after_a_failure(monkeypatch):
    def handler(request):
        return httpx.Response(401)

    _patch_transport(monkeypatch, handler)
    with pytest.raises(OllamaError):
        await ollama_client.ollama_chat([{"role": "user", "content": "x"}])
    assert ollama_client._get_gate()._value == ollama_client.OLLAMA_MAX_CONCURRENCY


@pytest.mark.asyncio
async def test_status_reports_rejected_token(monkeypatch):
    from app.routers import ollama as status_router

    def handler(request):
        return httpx.Response(403)

    real = httpx.AsyncClient
    monkeypatch.setattr(status_router.httpx, "AsyncClient",
                        lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(handler)}))
    result = await status_router._ollama_status()
    assert result["status"] == "misconfigured" and "OLLAMA_API_KEY" in result["message"]


def _run_app_probe(env_extra, body):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SG_INSIGHT_", "OLLAMA_", "CORS_", "RENDER"))}
    env.update({"PYTHONPATH": str(BACKEND_DIR), "SG_INSIGHT_RATE_LIMIT_ENABLED": "false", **env_extra})
    return subprocess.run([sys.executable, "-c", textwrap.dedent(body)], env=env, cwd=BACKEND_DIR,
                          capture_output=True, text=True, timeout=120)


def _static_dir(tmp_path):
    (tmp_path / "assets").mkdir(parents=True)
    (tmp_path / "index.html").write_text("<html>SG-INSIGHT-UI</html>")
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("nope")
    return tmp_path


def test_one_service_serves_ui_and_api_same_origin(tmp_path):
    static = _static_dir(tmp_path / "static")
    result = _run_app_probe({
        "ENVIRONMENT": "development", "SG_INSIGHT_SERVE_FRONTEND": "true",
        "SG_INSIGHT_STATIC_DIR": str(static), "RENDER_EXTERNAL_URL": "https://sg-insight.onrender.com",
        "SG_INSIGHT_DATA_DIR": str(tmp_path / "data"),
    }, """
        from fastapi.testclient import TestClient
        from app.main import app
        c = TestClient(app)
        assert "SG-INSIGHT-UI" in c.get("/").text
        assert "SG-INSIGHT-UI" in c.get("/some/deep/route").text           # SPA fallback
        assert c.get("/assets/app.js").headers["cache-control"].startswith("public")
        assert c.get("/api/healthz").json() == {"status": "ok"}
        r = c.get("/api/does-not-exist"); assert r.status_code == 404 and r.json()["detail"] == "Not found."
        assert "SG-INSIGHT-UI" in c.get("/..%2f..%2fetc/passwd").text       # traversal never leaves the static dir
        status = c.get("/api/auth/status").json()
        assert status["enabled"] is False and status["authenticated"] is True
        print("OK")
    """)
    assert result.returncode == 0 and "OK" in result.stdout, result.stderr[-1500:]


def test_production_rejects_public_demo_mode(tmp_path):
    result = _run_app_probe({
        "ENVIRONMENT": "production", "SG_INSIGHT_PUBLIC_DEMO": "true",
        "SG_INSIGHT_SESSION_SECRET": "test-production-signing-key-at-least-32-bytes",
        "CORS_ORIGINS": "https://sg-insight.onrender.com", "SG_INSIGHT_DATA_DIR": str(tmp_path / "data"),
    }, "import app.main")
    assert result.returncode != 0 and "disabled for production" in result.stderr


def test_missing_frontend_build_fails_loudly(tmp_path):
    result = _run_app_probe({
        "SG_INSIGHT_SERVE_FRONTEND": "true", "SG_INSIGHT_STATIC_DIR": str(tmp_path / "missing"),
        "SG_INSIGHT_DATA_DIR": str(tmp_path / "data"),
    }, "import app.main")
    assert result.returncode != 0 and "does not exist" in result.stderr


def test_login_mode_still_works_when_serving_frontend(tmp_path):
    static = _static_dir(tmp_path / "static")
    from app.core.auth import hash_password
    result = _run_app_probe({
        "ENVIRONMENT": "production", "SG_INSIGHT_SERVE_FRONTEND": "true", "SG_INSIGHT_STATIC_DIR": str(static),
        "RENDER_EXTERNAL_URL": "https://sg-insight.onrender.com", "SG_INSIGHT_DATA_DIR": str(tmp_path / "data"),
        "SG_INSIGHT_AUTH_PASSWORD_HASH": hash_password("correct horse battery"),
        "SG_INSIGHT_SESSION_SECRET": "x" * 48, "SG_INSIGHT_COOKIE_SECURE": "true",
    }, """
        from fastapi.testclient import TestClient
        from app.main import app
        c = TestClient(app, base_url="https://sg-insight.onrender.com")
        assert c.get("/api/dataset/samples").status_code == 401
        bad = c.post("/api/auth/login", json={"password": "wrong"}, headers={"origin": "https://evil.example"})
        assert bad.status_code in (401, 403)
        ok = c.post("/api/auth/login", json={"password": "correct horse battery"},
                    headers={"origin": "https://sg-insight.onrender.com"})
        assert ok.status_code == 200, ok.text
        assert c.get("/api/dataset/samples").status_code == 200
        print("OK")
    """)
    assert result.returncode == 0 and "OK" in result.stdout, result.stderr[-1500:]
