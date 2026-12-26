import pytest
from fastapi.testclient import TestClient

from app.core.auth import COOKIE_NAME, hash_password, valid_session
from app.main import app


@pytest.fixture
def configured_auth(monkeypatch, tmp_path):
    from app.core import persistence

    monkeypatch.setenv("SG_INSIGHT_AUTH_PASSWORD_HASH", hash_password("Correct-horse-battery-42!"))
    monkeypatch.setenv("SG_INSIGHT_SESSION_SECRET", "test-only-session-secret-00000000000000000000000000000000")
    monkeypatch.delenv("SG_INSIGHT_COOKIE_SECURE", raising=False)
    monkeypatch.setattr(persistence, "DATA_DIR", tmp_path)
    monkeypatch.setattr(persistence, "DB_PATH", tmp_path / "sessions.db")
    monkeypatch.setattr(persistence, "VERSIONS_DIR", tmp_path / "versions")
    persistence.init_db()


@pytest.fixture
def configured_multi_user(monkeypatch, tmp_path):
    from app.core import persistence

    monkeypatch.delenv("SG_INSIGHT_AUTH_PASSWORD_HASH", raising=False)
    monkeypatch.setenv("SG_INSIGHT_SESSION_SECRET", "multi-user-test-signing-key-at-least-32-bytes")
    monkeypatch.delenv("SG_INSIGHT_COOKIE_SECURE", raising=False)
    monkeypatch.setattr(persistence, "DATA_DIR", tmp_path)
    monkeypatch.setattr(persistence, "DB_PATH", tmp_path / "sessions.db")
    monkeypatch.setattr(persistence, "VERSIONS_DIR", tmp_path / "versions")
    persistence.init_db()
    alice = persistence.create_user("alice", hash_password("Alice-secure-password-2026!"))
    bob = persistence.create_user("bob", hash_password("Bob-secure-password-2026!"))
    return {"alice": alice, "bob": bob}


@pytest.fixture
def configured_bootstrap(monkeypatch, tmp_path):
    from app.core import persistence

    monkeypatch.delenv("SG_INSIGHT_AUTH_PASSWORD_HASH", raising=False)
    monkeypatch.setenv("SG_INSIGHT_SESSION_SECRET", "bootstrap-test-signing-key-with-at-least-32-bytes")
    monkeypatch.setenv("SG_INSIGHT_BOOTSTRAP_TOKEN", "one-time-bootstrap-token-keep-private-1234567890")
    monkeypatch.delenv("SG_INSIGHT_COOKIE_SECURE", raising=False)
    monkeypatch.setattr(persistence, "DATA_DIR", tmp_path)
    monkeypatch.setattr(persistence, "DB_PATH", tmp_path / "sessions.db")
    monkeypatch.setattr(persistence, "VERSIONS_DIR", tmp_path / "versions")
    return persistence


def _login_account(client, username, password):
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response


def _upload_csv(client, name="sales.csv"):
    response = client.post("/api/dataset/upload", files={"file": (name, b"region,revenue\nnorth,10\nsouth,20\n", "text/csv")})
    assert response.status_code == 200, response.text
    return response.json()["dataset_id"]


def test_api_requires_login_and_cookie_is_httponly(configured_auth):
    with TestClient(app) as client:
        assert client.get("/api/dataset/samples").status_code == 401
        denied = client.post("/api/auth/login", json={"password": "wrong"})
        assert denied.status_code == 401
        response = client.post("/api/auth/login", json={"password": "Correct-horse-battery-42!"})
        assert response.status_code == 200
        cookie = response.headers["set-cookie"]
        assert COOKIE_NAME in cookie and "httponly" in cookie.lower() and "samesite=strict" in cookie.lower()
        token = client.cookies.get(COOKIE_NAME)
        assert valid_session(token)
        assert client.get("/api/dataset/samples").status_code == 200
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/dataset/samples").status_code == 401


def test_login_rejects_unapproved_browser_origin(configured_auth):
    with TestClient(app) as client:
        response = client.post("/api/auth/login", headers={"Origin": "https://attacker.example"},
                               json={"password": "Correct-horse-battery-42!"})
        assert response.status_code == 403


def test_validation_errors_never_echo_a_submitted_password(configured_auth):
    secret = "p" * 1025
    with TestClient(app) as client:
        response = client.post("/api/auth/login", json={"password": secret})
    assert response.status_code == 422
    assert secret not in response.text


def test_cors_preflight_is_available_before_login(configured_auth):
    with TestClient(app) as client:
        response = client.options("/api/dataset/samples", headers={
            "Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET",
        })
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_session_signature_and_expiry_are_validated(configured_auth, monkeypatch):
    import app.core.auth as auth

    token = auth._make_session()
    assert auth.valid_session(token)
    assert not auth.valid_session(token + "x")
    monkeypatch.setattr(auth.time, "time", lambda: 4_000_000_000)
    assert not auth.valid_session(token)


def test_login_logout_and_revoked_session_rejection(configured_auth):
    from app.core import auth

    with TestClient(app) as client:
        response = client.post("/api/auth/login", json={"password": "Correct-horse-battery-42!"})
        assert response.status_code == 200
        token = client.cookies.get(COOKIE_NAME)
        assert token and auth.valid_session(token)
        logout = client.post("/api/auth/logout")
        assert logout.status_code == 200
        assert not auth.valid_session(token)
        assert client.get("/api/dataset/samples").status_code == 401


def test_revocation_survives_simulated_application_restart(configured_auth):
    import importlib
    from app.core import auth

    token = auth._make_session()
    claims = auth._session_claims(token)
    assert claims is not None
    auth._revoke_session(claims[0], claims[1], int(auth.time.time()))
    assert not auth.valid_session(token)

    # Reloading the module discards any process-local state. Revocation is
    # still found in the configured persistent SQLite database.
    importlib.reload(auth)
    assert not auth.valid_session(token)


def test_expired_session_rejected_and_expired_revocations_cleaned(configured_auth, monkeypatch):
    import sqlite3
    from app.core import auth, persistence

    token = auth._make_session()
    session_id, expires = auth._session_claims(token)
    auth._revoke_session(session_id, expires, int(auth.time.time()))
    monkeypatch.setattr(auth.time, "time", lambda: expires + 1)
    assert not auth.valid_session(token)
    with sqlite3.connect(persistence.DB_PATH) as conn:
        assert conn.execute(
            "SELECT 1 FROM revoked_sessions WHERE session_id = ?", (session_id,)
        ).fetchone() is None


def test_invalid_signature_is_rejected(configured_auth):
    from app.core import auth

    token = auth._make_session()
    parts = token.split(".")
    parts[-1] = ("A" if parts[-1][0] != "A" else "B") + parts[-1][1:]
    assert not auth.valid_session(".".join(parts))


def test_authenticated_write_still_rejects_unapproved_origin(configured_auth):
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"password": "Correct-horse-battery-42!"}).status_code == 200
        response = client.post(
            "/api/auth/logout", headers={"Origin": "https://attacker.example"}
        )
    assert response.status_code == 403


def test_new_ml_endpoints_require_login(configured_auth):
    body = {"dataset_id": "x", "rows": [{"a": 1}]}
    report = {"dataset_id": "x", "task": "classification", "target": "t", "features": ["a"],
              "model_type": "random_forest", "format": "html"}
    with TestClient(app) as client:
        assert client.post("/api/dataset/ml/predict", json=body).status_code == 401
        assert client.post("/api/dataset/ml/report", json=report).status_code == 401
        assert client.post("/api/auth/login", json={"password": "Correct-horse-battery-42!"}).status_code == 200
        assert client.post("/api/dataset/ml/predict", json=body).status_code == 404   # authenticated: reaches the handler


def test_two_accounts_isolate_dataset_reads_versions_mutations_models_copilot_and_reports(configured_multi_user):
    from app.core import persistence
    users = configured_multi_user
    with TestClient(app) as alice, TestClient(app) as bob:
        _login_account(alice, "alice", "Alice-secure-password-2026!")
        _login_account(bob, "bob", "Bob-secure-password-2026!")
        alice_id = _upload_csv(alice, "alice.csv")
        bob_id = _upload_csv(bob, "bob.csv")
        assert alice_id != bob_id
        assert alice.get(f"/api/dataset/{alice_id}/profile").status_code == 200
        assert bob.get(f"/api/dataset/{bob_id}/profile").status_code == 200
        with persistence._connect() as conn:
            assert conn.execute("SELECT owner_id FROM sessions WHERE dataset_id=?", (alice_id,)).fetchone()[0] == users["alice"]["user_id"]
            assert conn.execute("SELECT owner_id FROM sessions WHERE dataset_id=?", (bob_id,)).fetchone()[0] == users["bob"]["user_id"]

        assert bob.get(f"/api/dataset/{alice_id}/profile").status_code == 404
        assert bob.get(f"/api/dataset/{alice_id}/versions").status_code == 404
        assert bob.post(f"/api/dataset/{alice_id}/versions/1/restore").status_code == 404
        assert bob.delete(f"/api/dataset/{alice_id}").status_code == 404
        assert bob.post("/api/dataset/report", json={"dataset_id": alice_id}).status_code == 404
        assert bob.post("/api/dataset/ml/predict", json={"dataset_id": alice_id, "rows": [{"revenue": 1}]}).status_code == 404
        assert bob.post("/api/dataset/copilot/message", json={"dataset_id": alice_id, "message": "Summarize this dataset"}).status_code == 404
        assert alice.get(f"/api/dataset/{alice_id}/profile").status_code == 200

        # Logout revokes the account's signed session immediately.
        assert alice.post("/api/auth/logout").status_code == 200
        assert alice.get(f"/api/dataset/{alice_id}/profile").status_code == 401


def test_concurrent_accounts_do_not_share_request_owner_context(configured_multi_user):
    from concurrent.futures import ThreadPoolExecutor
    with TestClient(app) as alice, TestClient(app) as bob:
        _login_account(alice, "alice", "Alice-secure-password-2026!")
        _login_account(bob, "bob", "Bob-secure-password-2026!")
        alice_id = _upload_csv(alice, "alice.csv")
        bob_id = _upload_csv(bob, "bob.csv")

        def request(client, dataset_id):
            return client.get(f"/api/dataset/{dataset_id}/profile").status_code

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(request, alice, alice_id) if n % 4 == 0 else
                       pool.submit(request, alice, bob_id) if n % 4 == 1 else
                       pool.submit(request, bob, bob_id) if n % 4 == 2 else
                       pool.submit(request, bob, alice_id) for n in range(40)]
            statuses = [future.result() for future in futures]
        assert statuses == [200 if n % 4 in (0, 2) else 404 for n in range(40)]


def test_legacy_datasets_are_quarantined_until_explicit_mapping(configured_multi_user, monkeypatch):
    import uuid
    from app.core import persistence

    legacy_id = str(uuid.uuid4())
    with persistence._connect() as conn:
        conn.execute("""INSERT INTO sessions
            (dataset_id, owner_id, filename, investigation_goal, goal_keywords, pinned_charts, version_count, created_at)
            VALUES (?, NULL, 'legacy.csv', NULL, '[]', '[]', 1, '2025-01-01T00:00:00+00:00')""", (legacy_id,))

    def must_not_unpickle(_file):
        raise AssertionError("Unowned legacy versions must not be deserialized.")

    monkeypatch.setattr(persistence.pickle, "load", must_not_unpickle)
    assert persistence.list_unowned_sessions() == [legacy_id]
    assert persistence.load_session_data(legacy_id, owner_id=configured_multi_user["alice"]["user_id"]) is None
    assert persistence.assign_unowned_session(legacy_id, configured_multi_user["alice"]["user_id"])
    assert not persistence.assign_unowned_session(legacy_id, configured_multi_user["bob"]["user_id"])


def test_first_account_bootstrap_is_single_use_and_returns_scoped_session(configured_bootstrap):
    from app.core import auth
    with TestClient(app) as client:
        status = client.get("/api/auth/status").json()
        assert status["enabled"] and not status["authenticated"] and status["login_mode"] == "bootstrap"
        body = {"username": "firstadmin", "password": "First-admin-secure-password-2026!",
                "bootstrap_token": "one-time-bootstrap-token-keep-private-1234567890"}
        invalid = {**body, "bootstrap_token": "incorrect-bootstrap-token-long-enough"}
        assert client.post("/api/auth/bootstrap", json=invalid).status_code == 404
        created = client.post("/api/auth/bootstrap", json=body)
        assert created.status_code == 200
        token = client.cookies.get(COOKIE_NAME)
        assert token and auth.authenticated_user_id(token)
        assert "httponly" in created.headers["set-cookie"].lower()
        assert client.get("/api/auth/status").json()["username"] == "firstadmin"
        assert client.post("/api/auth/bootstrap", json=body).status_code == 404
        assert client.post("/api/auth/register", json=body).status_code == 404
