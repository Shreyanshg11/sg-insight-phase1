"""API-level regression tests for undo/redo/restore, session listing/reopening, branches and pinned-chart staleness.
Requires the real FastAPI stack (TestClient)."""
import pandas as pd
from fastapi.testclient import TestClient

from app.main import app

c = TestClient(app)


def _upload(df, name="orders.csv"):
    r = c.post("/api/dataset/upload", files={"file": (name, df.to_csv(index=False).encode(), "text/csv")})
    assert r.status_code == 200, r.text
    return r.json()["dataset_id"]


def _frame():
    return pd.DataFrame({"Order_ID": [101, 102, 102, 103, 104], "Sales": [5000, 7000, 7000, None, 9000]})


def _clean(did, step, action, column=None):
    r = c.post("/api/dataset/apply-action", json={"dataset_id": did, "step": step, "action": action, "column": column, "params": {}, "reason": "t", "confidence": 1.0})
    assert r.status_code == 200, r.text


def test_undo_restore_redo_roundtrip_keeps_every_version():
    did = _upload(_frame())
    _clean(did, "duplicate_manager", "drop_duplicates")
    _clean(did, "missing_value_center", "impute_median", "Sales")
    assert c.get(f"/api/dataset/{did}/versions").json()["current_version"] == 3
    assert c.post(f"/api/dataset/{did}/versions/1/restore").json()["success"] is True
    v = c.get(f"/api/dataset/{did}/versions").json()
    assert (v["current_version"], v["can_redo"], v["redo_count"]) == (1, True, 2)
    assert c.post(f"/api/dataset/{did}/redo").json()["version"] == 2
    assert c.post(f"/api/dataset/{did}/redo").json()["version"] == 3
    assert c.post(f"/api/dataset/{did}/redo").json()["success"] is False
    assert c.post(f"/api/dataset/{did}/undo").json()["can_redo"] is True


def test_session_list_and_reopen_by_id_are_available_after_refresh():
    did = _upload(_frame(), "same-name.csv")
    other = _upload(_frame(), "same-name.csv")
    ids = [s["dataset_id"] for s in c.get("/api/dataset/sessions").json()["sessions"]]
    assert did in ids and other in ids
    info = c.get(f"/api/dataset/{did}/info").json()
    assert info["dataset_id"] == did and info["filename"] == "same-name.csv" and info["rows"] == 5
    assert c.get("/api/dataset/00000000-0000-4000-8000-000000000000/info").status_code == 404


def test_pinned_chart_is_stale_by_content_not_by_version_number():
    did = _upload(pd.DataFrame({"Region": list("NNSSEW"), "Sales": [1.5, 2.5, 3.5, 4.5, 5.5, 6.5]}))
    c.post("/api/dataset/dashboard/pin", json={"dataset_id": did, "chart_type": "bar_chart", "columns": ["Region"], "title": "t"})
    assert c.get(f"/api/dataset/{did}/dashboard").json()["charts"][0]["stale"] is False
    c.post(f"/api/dataset/{did}/undo")                       # nothing to undo at V1: still not stale
    assert c.get(f"/api/dataset/{did}/dashboard").json()["charts"][0]["stale"] is False


def test_copilot_min_max_answer_comes_from_the_data(monkeypatch):
    """The (scripted) model only chooses the tools; the user-facing numbers and Order_IDs come from the DataFrame."""
    from app.engines import copilot_engine as ce
    df = pd.DataFrame({"Order_ID": range(101, 111), "Sales": [5000, 7000, 12000, 9000, 15000, 3200, 8000, 16000, 22000, 1800]})
    did = _upload(df, "sales.csv")
    script = [
        {"message": {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "get_column_aggregate", "arguments": {"column": "Sales", "operation": "min"}}},
            {"function": {"name": "get_column_aggregate", "arguments": {"column": "Sales", "operation": "max"}}}]}},
        {"message": {"role": "assistant", "content": "The minimum is 5,000 (Order_ID 101)."}},   # deliberately wrong prose
    ]

    async def scripted_model(messages, *, tools=None, json_mode=False, temperature=0.2, max_tokens=None):
        return script.pop(0)
    monkeypatch.setattr(ce, "ollama_chat", scripted_model)
    r = c.post("/api/dataset/copilot/message", json={"dataset_id": did, "message": "What are the minimum and maximum Sales?", "history": []})
    assert r.status_code == 200, r.text
    reply = r.json()["reply"]
    assert "1,800 (Order_ID 110)" in reply and "22,000 (Order_ID 109)" in reply and "sales.csv" in reply
    assert "5,000" not in reply and r.json()["grounded"] is True
