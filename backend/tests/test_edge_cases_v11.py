"""v1.1 edge cases: empty/tiny/degenerate datasets must give clean 4xx or valid output, never a 500."""
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app, raise_server_exceptions=False)


def _upload(csv: bytes):
    return client.post("/api/dataset/upload", files={"file": ("e.csv", csv, "text/csv")})


@pytest.mark.parametrize("csv", [b"", b"a,b\n", b"\n\n", b"a\n"])
def test_empty_or_header_only_files_are_rejected_cleanly(csv):
    assert 400 <= _upload(csv).status_code < 500


@pytest.mark.parametrize("csv", [b"a,b\n1,2\n", b"a,b\n,\n,\n", b"a,a\n1,2\n3,4\n"])
def test_degenerate_but_parseable_datasets_never_crash_any_read_endpoint(csv):
    r = _upload(csv)
    if r.status_code != 200:
        assert 400 <= r.status_code < 500
        return
    did = r.json()["dataset_id"]
    for path in ("profile", "chart-recommendations", "quality", "health", "eda/overview", "ml/recommendations"):
        resp = client.get(f"/api/dataset/{did}/{path}")
        assert resp.status_code < 500, (path, resp.status_code, resp.text[:200])
    for fmt in ("html", "markdown", "pdf", "notebook"):
        assert client.post("/api/dataset/report", json={"dataset_id": did, "format": fmt}).status_code < 500, fmt


def test_ml_on_tiny_constant_and_all_missing_columns_gives_clear_errors():
    df = pd.DataFrame({"x": range(10), "label": ["a", "b"] * 5})
    did = _upload(df.to_csv(index=False).encode()).json()["dataset_id"]
    r = client.post("/api/dataset/train-model", json={"dataset_id": did, "task": "classification", "target": "label",
                                                      "features": ["x"], "model_type": "random_forest"})
    assert r.status_code == 400 and "30 rows" in r.json()["detail"]
    big = pd.DataFrame({"x": np.arange(60.0), "const": 1.0, "empty": np.nan, "label": ["a", "b", "c"] * 20})
    did = _upload(big.to_csv(index=False).encode()).json()["dataset_id"]
    for feats in (["const"], ["empty"], ["const", "empty", "x"]):
        r = client.post("/api/dataset/train-model", json={"dataset_id": did, "task": "classification", "target": "label",
                                                          "features": feats, "model_type": "random_forest"})
        assert r.status_code in (200, 400), (feats, r.status_code, r.text[:200])


def test_pie_chart_edge_cases_single_category_all_missing_and_numeric_codes():
    df = pd.DataFrame({"one": ["a"] * 20, "none": [None] * 20, "code": [1, 2, 3, 1, 2, 3] * 3 + [1, 2]})
    did = _upload(df.to_csv(index=False).encode()).json()["dataset_id"]
    for col in ("one", "code"):
        r = client.post("/api/dataset/chart-preview", json={"dataset_id": did, "chart_type": "pie_chart", "columns": [col]})
        assert r.status_code == 200 and sum(s["pct"] for s in r.json()["data"]["slices"]) == pytest.approx(100, abs=0.1)
    assert client.post("/api/dataset/chart-preview", json={"dataset_id": did, "chart_type": "pie_chart", "columns": ["none"]}).status_code in (200, 400)


def test_wide_and_long_inputs_are_bounded_not_crashing():
    wide = pd.DataFrame(np.random.default_rng(0).normal(size=(40, 150)), columns=[f"c{i}" for i in range(150)])
    r = _upload(wide.to_csv(index=False).encode())
    assert r.status_code < 500
    long_df = pd.DataFrame({"x": np.arange(120_000, dtype=float), "label": np.arange(120_000) % 2})
    did = _upload(long_df.to_csv(index=False).encode())
    assert did.status_code < 500
    if did.status_code == 200:
        r = client.post("/api/dataset/train-model", json={"dataset_id": did.json()["dataset_id"], "task": "classification",
                        "target": "label", "features": ["x"], "model_type": "logistic_regression"})
        assert r.status_code in (200, 400)
