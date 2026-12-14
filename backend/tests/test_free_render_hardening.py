"""Free-Render stability and security hardening: memory limits and LRU unloading (H-1), global AI budget (M-2), sample-load rate
limit (M-3), Render blueprint and keep-warm gating (M-4), httpx URL logging (L-1), Cloudflare account id validation (L-2),
API docs off in production (L-3) and the unbound exception variable (L-5)."""
import asyncio
import io
import logging
import os
import subprocess
import sys
import textwrap
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
import pytest
import yaml
from fastapi.testclient import TestClient

from app.core import persistence, session_store as ss
from app.core.rate_limit import limiter
from app.core.session_store import DatasetCapacityError, DatasetResourceLimitError, SessionStore
from app.engines import ai_engine, cloudflare_client, llm_client
from app.engines.cloudflare_client import CloudflareError
from app.engines.llm_client import AIBudgetExceeded
from app.engines.ollama_client import OllamaError
from app.routers import samples as samples_router, upload as upload_router

REPO = Path(__file__).resolve().parents[2]
BACKEND = Path(__file__).resolve().parents[1]
GOOD_ID = "0123456789abcdef0123456789abcdef"


def frame(seed=0, rows=1500):
    rng = np.random.default_rng(seed)
    return pd.DataFrame({"n": rng.integers(0, 1000, rows), "x": rng.random(rows), "label": [f"row_{i}_{seed}" for i in range(rows)]})


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("SG_INSIGHT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(persistence, "DATA_DIR", tmp_path)
    monkeypatch.setattr(persistence, "DB_PATH", tmp_path / "sessions.db")
    monkeypatch.setattr(persistence, "VERSIONS_DIR", tmp_path / "versions")
    return SessionStore()


@pytest.fixture(autouse=True)
def _reset_budget(monkeypatch):
    monkeypatch.delenv("SG_INSIGHT_AI_BUDGET_REQUESTS", raising=False)
    monkeypatch.delenv("SG_INSIGHT_AI_BUDGET_WINDOW_HOURS", raising=False)
    llm_client.budget.reset()
    yield
    llm_client.budget.reset()


def csv_upload(df):
    return {"file": ("data.csv", df.to_csv(index=False).encode(), "text/csv")}


# ====================================================================== H-1: memory limits, LRU unloading, graceful rejection
class TestMemoryLimits:
    def test_a_dataset_over_the_session_limit_is_refused_before_anything_is_stored(self, isolated, monkeypatch):
        monkeypatch.setattr(ss, "MAX_SESSION_MEMORY_BYTES", ss._frame_bytes(frame()) - 1)
        with pytest.raises(DatasetResourceLimitError, match="too large for this server"):
            isolated.create("big.csv", frame())
        assert persistence.list_activity() == [] and isolated._sessions == {}

    def test_total_budget_unloads_the_least_recently_used_session_without_deleting_it(self, isolated, monkeypatch):
        size = ss._frame_bytes(frame())
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", int(size * 2.5))          # room for two datasets
        a, b = isolated.create("a.csv", frame(1)), isolated.create("b.csv", frame(2))
        c = isolated.create("c.csv", frame(3))
        assert set(isolated._sessions) == {b.dataset_id, c.dataset_id}              # a was the least recently used: unloaded...
        assert len(persistence.list_activity()) == 3                                 # ...but nothing was deleted
        reloaded = isolated.get(a.dataset_id)                                        # and it comes back from disk, intact
        pd.testing.assert_frame_equal(reloaded.current, frame(1))
        assert reloaded.filename == "a.csv" and len(isolated._sessions) == 2         # the reload made room by unloading b (LRU)
        assert b.dataset_id not in isolated._sessions and c.dataset_id in isolated._sessions
        pd.testing.assert_frame_equal(isolated.get(b.dataset_id).current, frame(2))

    def test_recent_use_protects_a_session_from_being_the_one_unloaded(self, isolated, monkeypatch):
        size = ss._frame_bytes(frame())
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", int(size * 2.5))
        a, b = isolated.create("a.csv", frame(1)), isolated.create("b.csv", frame(2))
        isolated._last_touch[a.dataset_id] = isolated._last_touch[b.dataset_id] + 5   # a was used after b was created
        c = isolated.create("c.csv", frame(3))
        assert set(isolated._sessions) == {a.dataset_id, c.dataset_id}

    def test_a_dataset_that_cannot_fit_the_budget_is_rejected_and_nothing_is_unloaded(self, isolated, monkeypatch):
        size = ss._frame_bytes(frame())
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", int(size * 1.5))
        keep = isolated.create("keep.csv", frame(1))
        with pytest.raises(DatasetResourceLimitError, match="memory budget"):
            isolated.create("huge.csv", frame(2, rows=6000))
        assert set(isolated._sessions) == {keep.dataset_id} and len(persistence.list_activity()) == 1

    def test_unloading_keeps_datasets_private_and_addressable_only_by_their_own_id(self, isolated, monkeypatch):
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", int(ss._frame_bytes(frame()) * 1.5))
        first, second = isolated.create("one.csv", frame(1)), isolated.create("two.csv", frame(2))
        assert isolated.get(first.dataset_id).filename == "one.csv" and isolated.get(second.dataset_id).filename == "two.csv"
        assert isolated.get("00000000-0000-4000-8000-000000000000") is None
        pd.testing.assert_frame_equal(isolated.get(first.dataset_id).current, frame(1))     # no cross-over after unload/reload cycles

    def test_concurrent_creates_never_exceed_the_memory_budget_or_lose_a_dataset(self, isolated, monkeypatch):
        size = ss._frame_bytes(frame())
        budget = int(size * 3.5)
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", budget)
        with ThreadPoolExecutor(max_workers=8) as pool:
            sessions = list(pool.map(lambda i: isolated.create(f"f{i}.csv", frame(i)), range(16)))
        assert sum(s.memory_bytes() for s in isolated._sessions.values()) <= budget
        assert len(persistence.list_activity()) == 16
        assert all(isolated.get(s.dataset_id) is not None for s in sessions)

    def test_session_cap_never_deletes_an_active_dataset_and_refuses_instead(self, isolated, monkeypatch):
        monkeypatch.setenv("SG_INSIGHT_MAX_SESSIONS", "2")
        a, b = isolated.create("a.csv", frame(1)), isolated.create("b.csv", frame(2))      # both used moments ago
        with pytest.raises(DatasetCapacityError, match="at capacity"):
            isolated.create("c.csv", frame(3))
        assert {d for d, _ in persistence.list_activity()} == {a.dataset_id, b.dataset_id}

    def test_session_cap_replaces_only_the_least_recently_used_idle_dataset(self, isolated, monkeypatch):
        monkeypatch.setenv("SG_INSIGHT_MAX_SESSIONS", "2")
        monkeypatch.setattr(ss, "EVICT_MIN_IDLE_SECONDS", -1)                                # everything counts as idle
        a, b = isolated.create("a.csv", frame(1)), isolated.create("b.csv", frame(2))
        c = isolated.create("c.csv", frame(3))
        assert {d for d, _ in persistence.list_activity()} == {b.dataset_id, c.dataset_id}   # oldest (a) was replaced
        assert persistence.load_session_data(a.dataset_id) is None and isolated.get(a.dataset_id) is None

    def test_no_new_limits_apply_until_an_operator_sets_them(self, isolated):
        assert ss.MAX_TOTAL_MEMORY_BYTES == 0 or os.getenv("SG_INSIGHT_MAX_TOTAL_MEMORY_MB")
        for i in range(8):
            isolated.create(f"f{i}.csv", frame(i, rows=50))
        assert len(persistence.list_activity()) == 8 and len(isolated._sessions) == 8


class TestUploadRejection:
    def test_over_the_dataframe_limit_is_a_clean_413_with_the_configured_size(self, monkeypatch):
        from app.main import app
        monkeypatch.setattr(upload_router, "MAX_DATAFRAME_MEMORY_BYTES", 1024 * 1024)
        client = TestClient(app, raise_server_exceptions=False)
        pre_parse = client.post("/api/dataset/upload", files=csv_upload(frame(rows=40000)))            # rows x columns estimate is over 1 MB
        assert pre_parse.status_code == 413 and pre_parse.json()["detail"] == "CSV dimensions exceed the 1MB in-memory processing limit."
        wide = frame(rows=6000)
        wide["label"] = "x" * 200                                                                       # estimate is under 1 MB, real memory is over
        post_parse = client.post("/api/dataset/upload", files=csv_upload(wide))
        assert post_parse.status_code == 413 and post_parse.json()["detail"] == "Dataset exceeds the 1MB in-memory processing limit."

    def test_session_limit_and_capacity_errors_map_to_413_and_503_not_500(self, isolated, monkeypatch):
        from app.main import app
        monkeypatch.setattr(upload_router, "store", isolated)
        monkeypatch.setattr(ss, "MAX_SESSION_MEMORY_BYTES", ss._frame_bytes(frame()) - 1)
        client = TestClient(app, raise_server_exceptions=False)
        too_big = client.post("/api/dataset/upload", files=csv_upload(frame()))
        assert too_big.status_code == 413 and "too large for this server" in too_big.json()["detail"]
        monkeypatch.setattr(ss, "MAX_SESSION_MEMORY_BYTES", 10 ** 9)
        monkeypatch.setenv("SG_INSIGHT_MAX_SESSIONS", "1")
        assert client.post("/api/dataset/upload", files=csv_upload(frame(1))).status_code == 200
        busy = client.post("/api/dataset/upload", files=csv_upload(frame(2)))
        assert busy.status_code == 503 and busy.headers["retry-after"] == "60" and "capacity" in busy.json()["detail"]
        assert len(persistence.list_activity()) == 1                                       # the active dataset survived

    def test_limits_come_from_the_environment_and_bad_values_fall_back(self, monkeypatch):
        for raw, expected in (("10", 10), ("7.9", 7), ("", 50), ("abc", 50), ("0", 50), ("-3", 50)):
            monkeypatch.setenv("SG_INSIGHT_MAX_UPLOAD_MB", raw)
            assert upload_router._limit_mb("SG_INSIGHT_MAX_UPLOAD_MB", 50) == expected
        monkeypatch.delenv("SG_INSIGHT_MAX_UPLOAD_MB")
        assert upload_router._limit_mb("SG_INSIGHT_MAX_UPLOAD_MB", 50) == 50

    def test_the_request_body_cap_follows_the_upload_limit(self, monkeypatch):
        from app.main import app
        monkeypatch.setattr(upload_router, "MAX_FILE_MB", 1)                                            # body cap becomes (1 + 2) MB
        client = TestClient(app, raise_server_exceptions=False)
        huge = client.post("/api/dataset/upload", files={"file": ("big.csv", b"a,b\n" + b"1,2\n" * 1_200_000, "text/csv")})   # ~4.8 MB
        assert huge.status_code == 413 and huge.json()["detail"] == "Request body exceeds the endpoint size limit."   # stopped by the middleware
        medium = client.post("/api/dataset/upload", files={"file": ("mid.csv", b"a,b\n" + b"1,2\n" * 600_000, "text/csv")})   # ~2.4 MB
        assert medium.status_code == 413 and medium.json()["detail"] == "File exceeds 1MB limit"       # passes the middleware, stopped by the route


# ====================================================================== M-2: global AI request budget
async def fake_provider(monkeypatch, calls):
    async def fake_ollama(messages, **kwargs):
        calls.append(1)
        return {"message": {"role": "assistant", "content": "ok"}}
    monkeypatch.setattr("app.engines.ollama_client.ollama_chat", fake_ollama)


@pytest.mark.asyncio
async def test_budget_is_off_by_default_and_for_invalid_values(monkeypatch):
    calls = []
    await fake_provider(monkeypatch, calls)
    for raw in (None, "", "0", "-5", "garbage"):
        monkeypatch.delenv("SG_INSIGHT_AI_BUDGET_REQUESTS", raising=False)
        if raw is not None:
            monkeypatch.setenv("SG_INSIGHT_AI_BUDGET_REQUESTS", raw)
        for _ in range(5):
            await llm_client.chat([{"role": "user", "content": "x"}])
    assert len(calls) == 25


@pytest.mark.asyncio
async def test_budget_refuses_requests_over_the_limit_without_calling_the_model(monkeypatch):
    calls = []
    await fake_provider(monkeypatch, calls)
    monkeypatch.setenv("SG_INSIGHT_AI_BUDGET_REQUESTS", "3")
    for _ in range(3):
        await llm_client.chat([{"role": "user", "content": "x"}])
    with pytest.raises(AIBudgetExceeded, match="used up.*resets in about \\d+ minutes") as caught:
        await llm_client.chat([{"role": "user", "content": "x"}])
    assert isinstance(caught.value, OllamaError) and len(calls) == 3                 # existing OllamaError handling applies


@pytest.mark.asyncio
async def test_budget_window_resets_after_the_configured_period(monkeypatch):
    calls = []
    await fake_provider(monkeypatch, calls)
    monkeypatch.setenv("SG_INSIGHT_AI_BUDGET_REQUESTS", "1")
    monkeypatch.setenv("SG_INSIGHT_AI_BUDGET_WINDOW_HOURS", "1")
    clock = {"t": 1000.0}
    monkeypatch.setattr(llm_client.time, "monotonic", lambda: clock["t"])
    await llm_client.chat([{"role": "user", "content": "x"}])
    with pytest.raises(AIBudgetExceeded):
        await llm_client.chat([{"role": "user", "content": "x"}])
    clock["t"] += 3601
    await llm_client.chat([{"role": "user", "content": "x"}])
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_concurrent_requests_cannot_overspend_the_budget(monkeypatch):
    calls = []
    await fake_provider(monkeypatch, calls)
    monkeypatch.setenv("SG_INSIGHT_AI_BUDGET_REQUESTS", "10")
    results = await asyncio.gather(*[llm_client.chat([{"role": "user", "content": "x"}]) for _ in range(60)], return_exceptions=True)
    assert sum(isinstance(r, dict) for r in results) == 10 == len(calls)
    assert sum(isinstance(r, AIBudgetExceeded) for r in results) == 50


def test_budget_is_thread_safe(monkeypatch):
    monkeypatch.setenv("SG_INSIGHT_AI_BUDGET_REQUESTS", "25")
    outcomes, barrier = [], threading.Barrier(40)

    def worker():
        barrier.wait()
        try:
            llm_client.budget.acquire()
            outcomes.append("ok")
        except AIBudgetExceeded:
            outcomes.append("refused")
    threads = [threading.Thread(target=worker) for _ in range(40)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert outcomes.count("ok") == 25 and outcomes.count("refused") == 15


@pytest.mark.asyncio
async def test_budget_also_counts_cloudflare_requests(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "cloudflare")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", GOOD_ID)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tkn")
    monkeypatch.setenv("SG_INSIGHT_AI_BUDGET_REQUESTS", "1")
    seen, real = [], httpx.AsyncClient

    def handler(request):
        seen.append(1)
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "hi"}, "finish_reason": "stop"}]})
    monkeypatch.setattr(cloudflare_client.httpx, "AsyncClient", lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(handler)}))
    await llm_client.chat([{"role": "user", "content": "x"}])
    with pytest.raises(AIBudgetExceeded):
        await llm_client.chat([{"role": "user", "content": "x"}])
    assert len(seen) == 1


def test_docs_state_the_budget_is_in_memory_and_not_a_billing_control():
    text = (REPO / "docs" / "FREE_DEPLOYMENT.md").read_text(encoding="utf-8").lower()
    assert "in memory" in text and "resets on every restart" in text and "not** a durable" in text and "billing control" in text


# ====================================================================== M-3: anonymous sample loading is rate-limited
def test_sample_loading_is_rate_limited_per_client(monkeypatch):
    from app.main import app
    monkeypatch.setattr(limiter, "enabled", True)
    limiter.reset()
    try:
        assert samples_router.SAMPLE_LOAD_LIMIT == "20/minute"
        client = TestClient(app, raise_server_exceptions=False)
        codes = [client.post("/api/dataset/samples/retail_sales/load").status_code for _ in range(23)]
        assert codes[:20] == [200] * 20 and codes[20:] == [429] * 3
        assert client.get("/api/dataset/samples").status_code == 200                    # listing is not affected
    finally:
        limiter.reset()


def test_sample_load_maps_capacity_errors_to_503(isolated, monkeypatch):
    from app.main import app
    monkeypatch.setattr(samples_router, "store", isolated)
    monkeypatch.setenv("SG_INSIGHT_MAX_SESSIONS", "1")
    client = TestClient(app, raise_server_exceptions=False)
    assert client.post("/api/dataset/samples/retail_sales/load").status_code == 200
    busy = client.post("/api/dataset/samples/retail_sales/load")
    assert busy.status_code == 503 and busy.headers["retry-after"] == "60"


# ====================================================================== M-4: Render blueprint and keep-warm gating
def test_render_blueprint_has_cloudflare_settings_without_any_secret_value():
    text = (REPO / "render.yaml").read_text(encoding="utf-8")
    env = {e["key"]: e for e in yaml.safe_load(text)["services"][0]["envVars"]}
    for key in ("AI_PROVIDER", "CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN", "CLOUDFLARE_AI_MODEL", "OLLAMA_BASE_URL", "OLLAMA_API_KEY"):
        assert env[key].get("sync") is False and "value" not in env[key], key          # set in the dashboard, never committed
    assert env["CLOUDFLARE_AI_TIMEOUT"]["value"] == "30" and "hf_" not in text and "Bearer" not in text


def test_render_blueprint_requires_persistent_single_instance_storage():
    service = yaml.safe_load((REPO / "render.yaml").read_text(encoding="utf-8"))["services"][0]
    env = {e["key"]: e.get("value") for e in service["envVars"]}
    assert int(env["SG_INSIGHT_MAX_UPLOAD_MB"]) <= 10 and int(env["SG_INSIGHT_MAX_DATAFRAME_MB"]) <= 100
    assert int(env["SG_INSIGHT_MAX_SESSION_MEMORY_MB"]) <= 150 and int(env["SG_INSIGHT_MAX_TOTAL_MEMORY_MB"]) <= 256
    assert int(env["SG_INSIGHT_MAX_SESSION_MEMORY_MB"]) <= int(env["SG_INSIGHT_MAX_TOTAL_MEMORY_MB"])
    assert int(env["SG_INSIGHT_AI_BUDGET_REQUESTS"]) > 0
    assert service["plan"] == "starter"
    assert service["disk"]["mountPath"] == "/app/data" and service["disk"]["sizeGB"] >= 1
    assert "SG_INSIGHT_MAX_SESSIONS" not in env and "SG_INSIGHT_SESSION_TTL_HOURS" not in env


def _run_keepwarm(monkeypatch, provider, pings):
    import app.main as main
    monkeypatch.setenv("SG_INSIGHT_OLLAMA_KEEPWARM_MINUTES", "1")
    if provider is None:
        monkeypatch.delenv("AI_PROVIDER", raising=False)
    else:
        monkeypatch.setenv("AI_PROVIDER", provider)
    real = httpx.AsyncClient

    def handler(request):
        pings.append(str(request.url))
        return httpx.Response(200, json={"models": []})
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(handler)}))

    async def run():
        task = asyncio.ensure_future(main._ollama_keepwarm_loop())
        await asyncio.sleep(0.3)
        finished = task.done()
        task.cancel()
        return finished
    return asyncio.run(run())


def test_keepwarm_does_nothing_when_cloudflare_is_the_provider(monkeypatch):
    pings = []
    assert _run_keepwarm(monkeypatch, "cloudflare", pings) is True and pings == []       # returned at once, no request made


@pytest.mark.parametrize("provider", [None, "ollama", "OLLAMA"])
def test_keepwarm_still_pings_ollama_when_ollama_is_active(monkeypatch, provider):
    pings = []
    assert _run_keepwarm(monkeypatch, provider, pings) is False and len(pings) == 1 and pings[0].endswith("/api/tags")


def test_keepwarm_is_off_for_an_invalid_provider_setting(monkeypatch):
    pings = []
    assert _run_keepwarm(monkeypatch, "openai", pings) is True and pings == []


# ====================================================================== L-1: httpx request URLs are not logged
def test_httpx_request_lines_are_suppressed_but_warnings_and_app_errors_still_log(monkeypatch, caplog):
    import app.main  # noqa: F401  (applies the logging configuration)
    assert logging.getLogger("httpx").level == logging.WARNING and logging.getLogger("httpcore").level == logging.WARNING
    monkeypatch.setenv("AI_PROVIDER", "cloudflare")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", GOOD_ID)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tkn")
    real = httpx.AsyncClient
    monkeypatch.setattr(cloudflare_client.httpx, "AsyncClient", lambda *a, **k: real(
        *a, **{**k, "transport": httpx.MockTransport(lambda r: httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}]}))}))
    with caplog.at_level(logging.INFO):
        asyncio.run(cloudflare_client.cloudflare_chat([{"role": "user", "content": "x"}]))
        logging.getLogger("httpx").warning("httpx warning still visible")
        logging.getLogger("sg_insight").error("application error still visible")
    assert GOOD_ID not in caplog.text and "api.cloudflare.com" not in caplog.text
    assert "httpx warning still visible" in caplog.text and "application error still visible" in caplog.text


def _probe(env, code):
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("SG_INSIGHT_", "OLLAMA_", "CORS_", "RENDER", "ENVIRONMENT", "CLOUDFLARE_", "AI_"))}
    clean.update({"PYTHONPATH": str(BACKEND), "SG_INSIGHT_RATE_LIMIT_ENABLED": "false", **env})
    return subprocess.run([sys.executable, "-c", textwrap.dedent(code)], env=clean, cwd=BACKEND, capture_output=True, text=True, timeout=120)


def test_http_log_level_can_be_raised_for_debugging(tmp_path):
    out = _probe({"SG_INSIGHT_DATA_DIR": str(tmp_path), "SG_INSIGHT_HTTP_LOG_LEVEL": "info"},
                 "import logging, app.main; print(logging.getLogger('httpx').level == logging.INFO)")
    assert out.returncode == 0 and out.stdout.strip() == "True", out.stderr[-800:]


# ====================================================================== L-2: Cloudflare account id format
@pytest.mark.parametrize("value", [GOOD_ID, GOOD_ID.upper(), "a" * 32])
def test_valid_account_ids_are_accepted(monkeypatch, value):
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", value)
    assert cloudflare_client.account_id_valid()


@pytest.mark.parametrize("value", ["", "acct123", GOOD_ID[:-1], GOOD_ID + "0", "g" * 32, GOOD_ID[:-1] + "/", "abc/../../user/tokens/verify?x=",
                                   GOOD_ID[:30] + "?x", GOOD_ID[:30] + "..", " " + GOOD_ID[:31], GOOD_ID[:16] + "\n" + GOOD_ID[:15]])
@pytest.mark.asyncio
async def test_malformed_account_ids_are_refused_before_any_request_and_never_echoed(monkeypatch, value):
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", value)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tkn-secret")
    seen, real = [], httpx.AsyncClient
    monkeypatch.setattr(cloudflare_client.httpx, "AsyncClient",
                        lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(lambda r: (seen.append(r), httpx.Response(200))[1])}))
    if value.strip():                                   # a blank id is "not configured", the other message
        with pytest.raises(CloudflareError, match="32-character hexadecimal") as caught:
            await cloudflare_client.cloudflare_chat([{"role": "user", "content": "x"}])
        assert value not in str(caught.value) and "tkn-secret" not in str(caught.value)
        status = cloudflare_client.status()
        assert status["status"] == "misconfigured" and "32-character" in status["message"] and value not in str(status)
    else:
        with pytest.raises(CloudflareError, match="not configured"):
            await cloudflare_client.cloudflare_chat([{"role": "user", "content": "x"}])
    assert seen == []


# ====================================================================== L-3: API docs are off in production, on for development
# Regression guard only: main.py already removes the /docs, /redoc and /openapi.json routes in production (the earlier audit
# note that they were exposed was a false positive: the 200 it saw was the SPA index.html). These tests lock that in.
PROD_PROBE = """
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app, raise_server_exceptions=False)
    for path in ("/docs", "/redoc", "/openapi.json"):
        r = c.get(path)
        print(path, r.status_code, "swagger" in r.text.lower() or '"openapi"' in r.text or "redoc" in r.text.lower())
    print("api", c.get("/api/healthz").status_code)
"""


@pytest.mark.parametrize("env", [{"ENVIRONMENT": "production", "CORS_ORIGINS": "https://app.example.com"},
                                 {"RENDER": "true", "CORS_ORIGINS": "https://app.example.com"}])
def test_swagger_redoc_and_openapi_are_not_served_in_production(tmp_path, env):
    out = _probe({**env, "SG_INSIGHT_SESSION_SECRET": "production-test-signing-key-at-least-32-bytes",
                  "SG_INSIGHT_BOOTSTRAP_TOKEN": "one-time-test-bootstrap-token-at-least-32-bytes",
                  "SG_INSIGHT_DATA_DIR": str(tmp_path)}, PROD_PROBE)
    assert out.returncode == 0, out.stderr[-800:]
    lines = out.stdout.strip().splitlines()
    assert lines[:3] == ["/docs 404 False", "/redoc 404 False", "/openapi.json 404 False"] and lines[3] == "api 200"


def test_docs_stay_available_for_local_development(tmp_path):
    out = _probe({"SG_INSIGHT_DATA_DIR": str(tmp_path)}, PROD_PROBE)
    assert out.returncode == 0, out.stderr[-800:]
    assert out.stdout.strip().splitlines()[:3] == ["/docs 200 True", "/redoc 200 True", "/openapi.json 200 True"]


def test_production_with_the_frontend_served_still_never_shows_the_api_docs(tmp_path):
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<html>SG-INSIGHT-UI</html>")
    out = _probe({"ENVIRONMENT": "production", "SG_INSIGHT_SERVE_FRONTEND": "true", "SG_INSIGHT_STATIC_DIR": str(static),
                  "SG_INSIGHT_SESSION_SECRET": "production-test-signing-key-at-least-32-bytes",
                  "SG_INSIGHT_BOOTSTRAP_TOKEN": "one-time-test-bootstrap-token-at-least-32-bytes",
                  "RENDER_EXTERNAL_URL": "https://x.onrender.com", "SG_INSIGHT_DATA_DIR": str(tmp_path / "data")}, PROD_PROBE)
    assert out.returncode == 0, out.stderr[-800:]
    assert out.stdout.strip().splitlines()[:3] == ["/docs 200 False", "/redoc 200 False", "/openapi.json 200 False"]   # SPA page, no API docs


# ====================================================================== L-5: unexpected errors in AI Engine no longer crash with an unbound variable
@pytest.mark.asyncio
async def test_unexpected_model_failure_raises_the_intended_error_not_unboundlocalerror(monkeypatch):
    async def boom(*args, **kwargs):
        raise ValueError("unexpected failure that is not an OllamaError")
    monkeypatch.setattr(ai_engine, "ollama_chat", boom)
    with pytest.raises(RuntimeError, match="unexpected response") as caught:
        await ai_engine.generate_insight("correlation", ["a"], {}, "summary", None)
    assert not isinstance(caught.value, UnboundLocalError) and isinstance(caught.value.__cause__, ValueError)


# ====================================================================== H-1 (version growth): push_version honours the memory budgets
from app.core.session_store import ActionLogEntry  # noqa: E402


def entry(note="step"):
    return ActionLogEntry(step=note, action="a", column="n", reason="r", confidence=0.9, params={}, rows_affected=1, result_summary="x")


def grown(df, k):
    return df.assign(n=df["n"] + k)                     # same shape and memory, different values


def persisted_versions(session_id):
    fresh = SessionStore().get(session_id)              # a brand-new store: nothing cached, everything read back from disk
    return fresh.versions if fresh is not None else None


class TestVersionGrowth:
    def test_per_session_limit_refuses_growth_and_keeps_history_and_undo_intact(self, isolated, monkeypatch):
        base = frame()
        monkeypatch.setattr(ss, "MAX_SESSION_MEMORY_BYTES", int(ss._frame_bytes(base) * 3.3))
        session = isolated.create("a.csv", base)
        session.push_version(grown(base, 1), entry("v2"))
        session.push_version(grown(base, 2), entry("v3"))
        with pytest.raises(DatasetResourceLimitError, match="version history exceeds the"):
            session.push_version(grown(base, 3), entry("v4"))
        assert session.version_number == 3 and [e.step for e in session.log] == ["v2", "v3"]
        pd.testing.assert_frame_equal(session.current, grown(base, 2))
        assert [len(v) for v in persisted_versions(session.dataset_id)] == [len(base)] * 3          # disk matches memory
        assert session.undo() is True and session.version_number == 2                                # rollback still works
        session.push_version(grown(base, 9), entry("v3b"))                                           # and so does growing again
        assert session.version_number == 3 and len(persisted_versions(session.dataset_id)) == 3

    def test_global_budget_refuses_a_version_that_cannot_fit_even_alone(self, isolated, monkeypatch):
        base = frame()
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", int(ss._frame_bytes(base) * 2.5))
        session = isolated.create("a.csv", base)
        session.push_version(grown(base, 1), entry("v2"))                                            # 2 versions fit
        with pytest.raises(DatasetResourceLimitError, match="server memory budget"):
            session.push_version(grown(base, 2), entry("v3"))
        assert session.version_number == 2 and len(session.log) == 1
        pd.testing.assert_frame_equal(session.current, grown(base, 1))
        assert isolated._sessions[session.dataset_id] is session                                      # still loaded, never evicted
        assert len(persisted_versions(session.dataset_id)) == 2

    def test_growth_unloads_other_sessions_never_the_growing_one(self, isolated, monkeypatch):
        base = frame()
        size = ss._frame_bytes(base)
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", int(size * 3.5))
        a, b = isolated.create("a.csv", frame(1)), isolated.create("b.csv", frame(2))
        a.push_version(grown(frame(1), 1), entry())                                                    # 3 datasets' worth: still fits
        assert set(isolated._sessions) == {a.dataset_id, b.dataset_id}
        a.push_version(grown(frame(1), 2), entry())                                                    # would be 4: b has to go from RAM
        assert set(isolated._sessions) == {a.dataset_id} and a.version_number == 3
        assert len(persisted_versions(b.dataset_id)) == 1                                              # b was unloaded, NOT deleted
        pd.testing.assert_frame_equal(isolated.get(b.dataset_id).current, frame(2))
        assert persistence.load_session_data(a.dataset_id) is not None

    def test_the_growing_dataset_is_protected_even_when_it_is_the_least_recently_used(self, isolated, monkeypatch):
        base = frame()
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", int(ss._frame_bytes(base) * 2.5))
        a, b = isolated.create("a.csv", frame(1)), isolated.create("b.csv", frame(2))
        isolated._last_touch[a.dataset_id] = -1e9                                                      # a is the oldest by far
        a.push_version(grown(frame(1), 1), entry())
        assert a.dataset_id in isolated._sessions and a.version_number == 2                           # a survived, b made room
        assert b.dataset_id not in isolated._sessions and persistence.load_session_data(b.dataset_id) is not None

    def test_a_refused_version_unloads_nobody_and_changes_nothing(self, isolated, monkeypatch):
        base = frame()
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", int(ss._frame_bytes(base) * 3.5))
        a, b, c = isolated.create("a.csv", frame(1)), isolated.create("b.csv", frame(2)), isolated.create("c.csv", frame(3))
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", int(ss._frame_bytes(base) * 1.8))             # now a 2-version history can't fit even alone
        with pytest.raises(DatasetResourceLimitError, match="server memory budget"):
            a.push_version(grown(frame(1), 1), entry())
        assert set(isolated._sessions) == {a.dataset_id, b.dataset_id, c.dataset_id} and a.version_number == 1

    def test_a_session_unloaded_mid_request_is_still_accounted_for_when_it_grows(self, isolated, monkeypatch):
        base = frame()
        size = ss._frame_bytes(base)
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", int(size * 2.5))
        a, b = isolated.create("a.csv", frame(1)), isolated.create("b.csv", frame(2))
        isolated._sessions.pop(a.dataset_id)                                                           # a request still holds `a`, the registry dropped it
        a.push_version(grown(frame(1), 1), entry())                                                    # a=2 + b=1 would be 3 > 2.5
        assert b.dataset_id not in isolated._sessions and a.version_number == 2

    def test_a_failed_write_rolls_the_new_version_back_and_the_budget_stays_consistent(self, isolated, monkeypatch):
        base = frame()
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", int(ss._frame_bytes(base) * 3.5))
        session = isolated.create("a.csv", base)
        real = session._persist

        def broken(*args, **kwargs):
            raise persistence.StorageCapacityError("disk full")
        monkeypatch.setattr(session, "_persist", broken)
        with pytest.raises(persistence.StorageCapacityError):
            session.push_version(grown(base, 1), entry())
        assert session.version_number == 1 and session.log == [] and session.memory_bytes() == ss._frame_bytes(base)
        monkeypatch.setattr(session, "_persist", real)
        session.push_version(grown(base, 2), entry())                                                  # the failure left no residue
        assert session.version_number == 2 and len(persisted_versions(session.dataset_id)) == 2

    def test_a_standalone_session_keeps_the_per_session_rules_only(self, isolated, monkeypatch):
        session = isolated.create("a.csv", frame())
        del session._owner                                                                              # not registered with any store
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", 1)                                            # would refuse everything if consulted
        session.push_version(grown(frame(), 1), entry())
        assert session.version_number == 2


class TestRepeatedCleaningThroughTheApi:
    def test_repeated_cleaning_stops_cleanly_at_the_budget_and_resumes_after_undo(self, isolated, monkeypatch):
        from app.main import app
        from app.routers import cleaning as cleaning_router
        df = pd.DataFrame({"a": [1.0, None, 3.0, None] * 400, "b": ["x", "y", None, "z"] * 400})
        monkeypatch.setattr(cleaning_router, "store", isolated)
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", int(ss._frame_bytes(df) * 3.4))
        session = isolated.create("t.csv", df)
        client = TestClient(app, raise_server_exceptions=False)

        def apply(value):
            return client.post("/api/dataset/apply-action", json={
                "dataset_id": session.dataset_id, "step": "missing_value_center", "action": "impute_constant",
                "column": "a", "params": {"value": value}, "reason": "t", "confidence": 0.9})
        assert [apply(i).status_code for i in range(2)] == [200, 200]                                   # versions 2 and 3
        refused = apply(99)
        assert refused.status_code == 413 and "server memory budget" in refused.json()["detail"]        # clean error, not a 500
        assert isolated.get(session.dataset_id).version_number == 3                                     # nothing was lost or half-written
        assert len(persisted_versions(session.dataset_id)) == 3
        assert session.undo() is True
        assert apply(5).status_code == 200 and isolated.get(session.dataset_id).version_number == 3     # undo freed room; work continues


class TestConcurrentVersionUpdates:
    def test_concurrent_growth_across_datasets_respects_the_budget_and_never_corrupts_history(self, isolated, monkeypatch):
        base = frame()
        size = ss._frame_bytes(base)
        budget = int(size * 4.5)                                                                         # 4 versions fit alone, a 5th never does
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", budget)
        sessions = [isolated.create(f"d{i}.csv", frame(i)) for i in range(6)]
        results = {s.dataset_id: [0, 0] for s in sessions}                                              # [committed, refused]

        def work(session):
            for k in range(1, 5):
                try:
                    session.push_version(grown(frame(int(session.filename[1])), k), entry(f"{session.filename}-{k}"))
                    results[session.dataset_id][0] += 1
                except DatasetResourceLimitError:
                    results[session.dataset_id][1] += 1
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(work, sessions))
        assert sum(s.memory_bytes() for s in isolated._sessions.values()) <= budget                      # the registry never overspends
        for session in sessions:
            committed, refused = results[session.dataset_id]
            assert committed + refused == 4 and session.version_number == 1 + committed and len(session.log) == committed
            assert len(persisted_versions(session.dataset_id)) == session.version_number                  # disk == memory for everyone
        assert all(committed == 3 and refused == 1 for committed, refused in results.values())            # 1 + 3 versions fit, the 5th is refused

    def test_concurrent_pushes_to_one_dataset_lose_no_versions(self, isolated):
        session = isolated.create("a.csv", frame())
        with ThreadPoolExecutor(max_workers=12) as pool:
            list(pool.map(lambda k: session.push_version(grown(frame(), k), entry(f"s{k}")), range(1, 13)))
        assert session.version_number == 13 and len(session.log) == 12 and len({e.step for e in session.log}) == 12
        assert len(persisted_versions(session.dataset_id)) == 13

    def test_the_version_count_cap_holds_under_concurrency(self, isolated, monkeypatch):
        monkeypatch.setattr(ss, "MAX_SESSION_VERSIONS", 6)
        session = isolated.create("a.csv", frame())
        outcomes = []

        def push(k):
            try:
                session.push_version(grown(frame(), k), entry())
                outcomes.append("ok")
            except DatasetResourceLimitError:
                outcomes.append("refused")
        with ThreadPoolExecutor(max_workers=12) as pool:
            list(pool.map(push, range(1, 13)))
        assert outcomes.count("ok") == 5 and outcomes.count("refused") == 7 and session.version_number == 6


# ====================================================================== H-1 (reload): a saved dataset that can never fit is refused, untouched
import hashlib  # noqa: E402


def persisted_snapshot():
    """Everything persisted for every dataset: hashes of all saved version files plus the activity (last-touch) records."""
    files = {str(p.relative_to(persistence.VERSIONS_DIR)): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted(persistence.VERSIONS_DIR.rglob("*")) if p.is_file()}
    assert files, "the snapshot helper must see saved files"
    return files, persistence.list_activity()


def save_three_versions(store, seed=1):
    base = frame(seed)
    session = store.create(f"saved{seed}.csv", base)
    session.push_version(grown(base, 1), entry("v2"))
    session.push_version(grown(base, 2), entry("v3"))
    return session.dataset_id, [base, grown(base, 1), grown(base, 2)]


def needed_bytes(dataset_id):
    return sum(ss._frame_bytes(v) for v in persistence.load_session_data(dataset_id)["versions"])


class TestOversizedReload:
    def test_a_saved_history_over_the_budget_is_refused_and_nothing_is_registered(self, isolated, monkeypatch):
        dataset_id, _ = save_three_versions(isolated)
        fresh = SessionStore()                                                                          # as after a restart: empty cache
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", needed_bytes(dataset_id) - 1)
        with pytest.raises(DatasetResourceLimitError, match=r"saved history needs about \d+MB, more than the \d+MB server memory budget"):
            fresh.get(dataset_id)
        with pytest.raises(DatasetResourceLimitError):                                                  # repeatable, same answer
            fresh.require(dataset_id)
        assert fresh._sessions == {} and fresh._last_touch == {}                                        # no partially registered session

    def test_rejection_leaves_the_persisted_data_byte_for_byte_unchanged(self, isolated, monkeypatch):
        dataset_id, frames = save_three_versions(isolated)
        before = persisted_snapshot()
        fresh = SessionStore()
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", needed_bytes(dataset_id) - 1)
        for _ in range(3):
            with pytest.raises(DatasetResourceLimitError):
                fresh.get(dataset_id)
        assert persisted_snapshot() == before                                                           # files AND last-touch records
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", needed_bytes(dataset_id) * 2)                 # operator raises the budget...
        session = fresh.get(dataset_id)                                                                 # ...and the data is all still there
        assert session.version_number == 3
        for stored, original in zip(session.versions, frames):
            pd.testing.assert_frame_equal(stored, original)

    def test_the_exact_boundary_fits_and_one_byte_less_does_not(self, isolated, monkeypatch):
        dataset_id, _ = save_three_versions(isolated)
        exact = needed_bytes(dataset_id)
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", exact - 1)
        with pytest.raises(DatasetResourceLimitError):
            SessionStore().get(dataset_id)
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", exact)
        assert SessionStore().get(dataset_id).version_number == 3

    def test_a_dataset_that_fits_reloads_normally(self, isolated, monkeypatch):
        dataset_id, frames = save_three_versions(isolated)
        fresh = SessionStore()
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", needed_bytes(dataset_id) * 2)
        session = fresh.get(dataset_id)
        assert fresh._sessions[dataset_id] is session and session._owner is fresh and dataset_id in fresh._last_touch
        assert session.filename == "saved1.csv" and [e.step for e in session.log] == ["v2", "v3"]
        for stored, original in zip(session.versions, frames):
            pd.testing.assert_frame_equal(stored, original)
        assert fresh.get(dataset_id) is session                                                         # cached after the first reload

    def test_with_no_budget_configured_reload_behaves_as_before(self, isolated, monkeypatch):
        dataset_id, _ = save_three_versions(isolated)
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", 0)
        assert SessionStore().get(dataset_id).version_number == 3

    def test_lru_unloading_still_works_for_sessions_that_fit(self, isolated, monkeypatch):
        big_id, _ = save_three_versions(isolated, seed=1)
        small_id = isolated.create("small.csv", frame(2)).dataset_id
        size = ss._frame_bytes(frame())
        fresh = SessionStore()
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", int(size * 3.5))
        fresh.get(small_id)
        fresh.get(big_id)                                                                               # 3 + 1 > 3.5: small is unloaded
        assert set(fresh._sessions) == {big_id}
        assert fresh.get(small_id).filename == "small.csv" and set(fresh._sessions) == {small_id}        # and the big one yields in turn
        assert persistence.load_session_data(big_id) is not None                                        # nothing was deleted

    def test_a_refused_reload_does_not_unload_the_sessions_that_are_loaded(self, isolated, monkeypatch):
        huge_id, _ = save_three_versions(isolated, seed=1)
        small_id = isolated.create("small.csv", frame(2)).dataset_id
        fresh = SessionStore()
        fresh.get(small_id)
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", int(ss._frame_bytes(frame()) * 2.5))
        with pytest.raises(DatasetResourceLimitError):
            fresh.get(huge_id)
        assert set(fresh._sessions) == {small_id}

    def test_the_owner_can_still_delete_a_dataset_that_is_too_big_to_open(self, isolated, monkeypatch):
        dataset_id, _ = save_three_versions(isolated)
        fresh = SessionStore()
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", needed_bytes(dataset_id) - 1)
        assert fresh.delete(dataset_id) is True
        assert persistence.load_session_data(dataset_id) is None and fresh._sessions == {}
        assert fresh.delete(dataset_id) is False                                                        # and a missing id is still just "not found"

    def test_concurrent_attempts_register_nothing_and_change_nothing(self, isolated, monkeypatch):
        dataset_id, _ = save_three_versions(isolated)
        fresh = SessionStore()
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", needed_bytes(dataset_id) - 1)
        before = persisted_snapshot()

        def attempt(_):
            try:
                fresh.get(dataset_id)
                return "opened"
            except DatasetResourceLimitError:
                return "refused"
        with ThreadPoolExecutor(max_workers=10) as pool:
            outcomes = list(pool.map(attempt, range(20)))
        assert set(outcomes) == {"refused"} and fresh._sessions == {} and persisted_snapshot() == before

    def test_the_api_answers_413_with_the_reason_instead_of_500_and_recovers_when_the_budget_allows(self, isolated, monkeypatch):
        from app.main import app
        from app.routers import versioning
        dataset_id, _ = save_three_versions(isolated)
        fresh = SessionStore()
        monkeypatch.setattr(versioning, "store", fresh)
        client = TestClient(app, raise_server_exceptions=False)
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", needed_bytes(dataset_id) - 1)
        refused = client.get(f"/api/dataset/{dataset_id}/versions")
        assert refused.status_code == 413 and "cannot be opened" in refused.json()["detail"] and fresh._sessions == {}
        monkeypatch.setattr(ss, "MAX_TOTAL_MEMORY_BYTES", needed_bytes(dataset_id) * 2)
        assert client.get(f"/api/dataset/{dataset_id}/versions").status_code == 200
