"""Real HTTP requests from two accounts, plus a migration seen through the API. Temporary storage only."""
import json
import uuid

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app.core import owner_migration as om  # noqa: E402
from app.core import persistence  # noqa: E402
from app.core.auth import hash_password  # noqa: E402
from app.core.session_store import store  # noqa: E402
from app.main import app  # noqa: E402

PASSWORDS = {"alice": "Alice-secure-password-2026!", "bob": "Bob-secure-password-2026!"}
CSV = b"region,revenue\nnorth,10\nnorth,10\nsouth,20\neast,35\n"


@pytest.fixture
def storage(monkeypatch, tmp_path):
    monkeypatch.delenv("SG_INSIGHT_AUTH_PASSWORD_HASH", raising=False)
    monkeypatch.delenv("SG_INSIGHT_BOOTSTRAP_TOKEN", raising=False)
    monkeypatch.delenv("SG_INSIGHT_COOKIE_SECURE", raising=False)
    monkeypatch.setenv("SG_INSIGHT_SESSION_SECRET", "test-only-session-secret-00000000000000000000000000000000")
    monkeypatch.setattr(persistence, "DATA_DIR", tmp_path)
    monkeypatch.setattr(persistence, "DB_PATH", tmp_path / "sessions.db")
    monkeypatch.setattr(persistence, "VERSIONS_DIR", tmp_path / "versions")
    persistence.init_db()
    return tmp_path


def _create_accounts():
    return {name: persistence.create_user(name, hash_password(pw)) for name, pw in PASSWORDS.items()}


def _login(name):
    client = TestClient(app)
    assert client.post("/api/auth/login", json={"username": name, "password": PASSWORDS[name]}).status_code == 200
    return client


def _workspace(client):
    """A dataset with a cleaning step, an undone step's snapshot and a pinned chart."""
    upload = client.post("/api/dataset/upload", files={"file": ("secret-sales.csv", CSV, "text/csv")})
    assert upload.status_code == 200, upload.text
    dataset_id = upload.json()["dataset_id"]
    action = {"dataset_id": dataset_id, "step": "duplicate_manager", "action": "drop_duplicates",
              "params": {}, "reason": "test", "confidence": 0.9}
    assert client.post("/api/dataset/apply-action", json=action).status_code == 200
    assert client.post(f"/api/dataset/{dataset_id}/undo").status_code == 200
    assert client.post(f"/api/dataset/{dataset_id}/redo").status_code == 200
    pin = client.post("/api/dataset/dashboard/pin", json={"dataset_id": dataset_id, "chart_type": "histogram",
                                                          "columns": ["revenue"], "title": "Revenue"})
    assert pin.status_code == 200, pin.text
    return dataset_id


def _sample(schema, spec, dataset_id):
    """The smallest value that satisfies an OpenAPI schema, so requests reach the ownership check."""
    if "$ref" in schema:
        schema = spec["components"]["schemas"][schema["$ref"].rsplit("/", 1)[1]]
    for key in ("anyOf", "allOf", "oneOf"):
        if key in schema:
            return _sample(schema[key][0], spec, dataset_id)
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    kind = schema.get("type")
    if kind == "object":
        properties = schema.get("properties", {})
        return {name: dataset_id if name == "dataset_id" else _sample(properties[name], spec, dataset_id)
                for name in schema.get("required", [])}
    if kind == "array":
        return [_sample(schema.get("items", {}), spec, dataset_id)] * max(schema.get("minItems", 1), 1)
    if kind in ("integer", "number"):
        return max(schema.get("minimum", 1), 1)
    if kind == "boolean":
        return False
    return "revenue"


def _dataset_operations():
    """Every operation the app declares that takes a dataset id, in the path or in the JSON body."""
    spec = app.openapi()
    for path, methods in spec["paths"].items():
        for method, operation in methods.items():
            body = operation.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema")
            if body and "$ref" in body:
                body = spec["components"]["schemas"][body["$ref"].rsplit("/", 1)[1]]
            in_body = bool(body) and "dataset_id" in body.get("properties", {})
            if "{dataset_id}" in path or in_body:
                yield method, path, operation, body, spec


def _call(client, operation, dataset_id):
    method, path, declared, body, spec = operation
    for name, value in (("dataset_id", dataset_id), ("version_number", "1"), ("rec_key", "x"), ("branch_id", "x")):
        path = path.replace("{%s}" % name, value)
    query = {p["name"]: _sample(p.get("schema", {}), spec, dataset_id)
             for p in declared.get("parameters", []) if p["in"] == "query" and p.get("required")}
    payload = None
    if body:
        payload = _sample(body, spec, dataset_id)
        if "dataset_id" in body.get("properties", {}):
            payload["dataset_id"] = dataset_id
    response = client.request(method.upper(), path, params=query, json=payload)
    return response.status_code, response.text.replace(dataset_id, "<id>")


def test_another_account_gets_nothing_from_any_dataset_endpoint(storage):
    _create_accounts()
    alice, bob = _login("alice"), _login("bob")
    dataset_id = _workspace(alice)
    before = [alice.get(f"/api/dataset/{dataset_id}/{p}").json() for p in ("versions", "history", "dashboard")]
    operations = list(_dataset_operations())
    assert len(operations) > 40
    for operation in operations:
        label = f"{operation[0].upper()} {operation[1]}"
        status, text = _call(bob, operation, dataset_id)
        # Indistinguishable from a dataset that does not exist: no access and no existence oracle.
        assert (status, text) == _call(bob, operation, str(uuid.uuid4())), label
        assert 400 <= status < 500, f"{label}: {status}"
        assert "secret-sales" not in text and "north" not in text, label
        if operation[0] in ("get", "delete"):
            assert status == 404, f"{label}: {status}"
    after = [alice.get(f"/api/dataset/{dataset_id}/{p}").json() for p in ("versions", "history", "dashboard")]
    assert after == before
    assert dataset_id not in json.dumps(bob.get("/api/dataset/sessions").json())


def test_copilot_and_export_are_private_on_their_real_paths(storage):
    _create_accounts()
    alice, bob = _login("alice"), _login("bob")
    dataset_id = _workspace(alice)
    assert alice.get(f"/api/dataset/{dataset_id}/versions/1/export").status_code == 200
    assert bob.get(f"/api/dataset/{dataset_id}/versions/1/export").status_code == 404
    message = {"dataset_id": dataset_id, "message": "Summarize this dataset"}
    assert bob.post("/api/dataset/copilot/message", json=message).status_code == 404


def test_migrated_workspace_is_visible_only_to_the_mapped_account_and_rolls_back(storage):
    anonymous = TestClient(app)          # no accounts yet: data belongs to `local`
    dataset_id = _workspace(anonymous)
    pages = ("info", "versions", "history", "dashboard")
    before = {p: anonymous.get(f"/api/dataset/{dataset_id}/{p}").json() for p in pages}
    _create_accounts()
    alice, bob = _login("alice"), _login("bob")
    assert alice.get(f"/api/dataset/{dataset_id}/info").status_code == 404     # never assigned automatically

    plan = om.preview("local", "alice")
    done = om.apply("local", "alice", plan["plan_id"], "alice")
    store._sessions.clear()              # stands in for the required restart
    assert {p: alice.get(f"/api/dataset/{dataset_id}/{p}").json() for p in pages} == before
    assert bob.get(f"/api/dataset/{dataset_id}/info").status_code == 404

    om.rollback(done["migration_id"])
    store._sessions.clear()
    assert alice.get(f"/api/dataset/{dataset_id}/info").status_code == 404
    assert persistence.load_session_data(dataset_id, owner_id="local") is not None
