"""Production hardening: cached ML models are evicted together with their dataset (V7 hardening, adapted)."""
from datetime import datetime, timedelta, timezone

import pandas as pd
from fastapi.testclient import TestClient

from app.core import model_cache, persistence
from app.core.session_store import store
from app.main import app

client = TestClient(app)


def _upload(n=40):
    df = pd.DataFrame({"a": range(n), "b": [i % 3 for i in range(n)]})
    return client.post("/api/dataset/upload", files={"file": ("d.csv", df.to_csv(index=False).encode(), "text/csv")}).json()["dataset_id"]


def _age(did, hours):
    with persistence._connect() as conn:
        conn.execute("UPDATE sessions SET touched_at=? WHERE dataset_id=?",
                     ((datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(), did))


def test_ttl_purge_evicts_the_cached_model_but_keeps_fresh_ones():
    old, fresh = _upload(), _upload()
    _age(old, 100)
    model_cache.put(old, 1, {"x": 1})
    model_cache.put(fresh, 1, {"x": 1})
    assert store.purge(ttl_hours=72) >= 1
    assert model_cache.get(old) is None and model_cache.get(fresh) is not None


def test_store_delete_evicts_the_cached_model():
    did = _upload()
    model_cache.put(did, 1, {"x": 1})
    assert store.delete(did) is True
    assert model_cache.get(did) is None


def test_delete_endpoint_evicts_the_cached_model():
    did = _upload()
    model_cache.put(did, 1, {"x": 1})
    assert client.delete(f"/api/dataset/{did}").status_code == 200
    assert model_cache.get(did) is None
