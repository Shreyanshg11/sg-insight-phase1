"""Prediction API, model cache, feature schema and ML reports (adapted from V7 to the current ml_engine API)."""
import io

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.core import model_cache
from app.core.session_store import store
from app.engines import ml_report
from app.engines.ml_engine import predict_rows, train_model
from app.main import app

client = TestClient(app)


def _df(n=400, seed=4):
    rng = np.random.default_rng(seed)
    x1, x2 = rng.normal(0, 1, n), rng.normal(0, 1, n)
    seg = rng.choice(["a", "b"], n)
    return pd.DataFrame({"x1": x1, "x2": x2, "seg": seg, "label": np.where(x1 + 0.3 * x2 > 0, "yes", "no"),
                         "y": 3 * x1 - x2 + rng.normal(0, 0.2, n)})


def _upload(df):
    r = client.post("/api/dataset/upload", files={"file": ("d.csv", df.to_csv(index=False).encode(), "text/csv")})
    return r.json()["dataset_id"]


def _train(did, task="classification", target="label", features=("x1", "x2", "seg"), model="random_forest"):
    r = client.post("/api/dataset/train-model", json={"dataset_id": did, "task": task, "target": target,
                                                      "features": list(features), "model_type": model})
    assert r.status_code == 200, r.text
    return r.json()


def _predict(did, rows):
    return client.post("/api/dataset/ml/predict", json={"dataset_id": did, "rows": rows})


def test_feature_schema_is_returned_for_building_forms():
    out = _train(_upload(_df()), features=("x1", "seg"))
    schema = {f["name"]: f for f in out["feature_schema"]}
    assert schema["x1"]["type"] == "numeric" and schema["x1"]["min"] < schema["x1"]["max"]
    assert schema["seg"] == {"name": "seg", "type": "categorical", "options": ["a", "b"]}


def test_classification_predictions_are_correct_and_have_probabilities():
    did = _upload(_df())
    _train(did)
    r = _predict(did, [{"x1": 2.0, "x2": 0.0, "seg": "a"}, {"x1": -2.0, "x2": 0.0, "seg": "b"}])
    assert r.status_code == 200, r.text
    preds = r.json()["predictions"]
    assert [p["predicted"] for p in preds] == ["yes", "no"]
    assert all(0.5 <= p["probability"] <= 1 for p in preds)


def test_regression_predictions_close_to_ground_truth_and_have_no_probability():
    did = _upload(_df())
    _train(did, "regression", "y", ("x1", "x2"), "linear_regression")
    pred = _predict(did, [{"x1": 1.0, "x2": 1.0}]).json()["predictions"][0]
    assert abs(pred["predicted"] - 2.0) < 0.5 and "probability" not in pred


def test_missing_values_are_imputed_not_crashed():
    did = _upload(_df())
    _train(did)
    r = _predict(did, [{"x1": 1.5, "seg": ""}])
    assert r.status_code == 200 and r.json()["predictions"][0]["predicted"] in ("yes", "no")


@pytest.mark.parametrize("rows,msg", [
    ([], "at least one"),
    ([{"nope": 1}], "Unknown feature"),
    ([{"x1": "abc"}], "must be numeric"),
    ([{}], "at least one feature"),
    ([{"x1": 1}] * 101, "At most"),
])
def test_invalid_prediction_input_is_rejected_clearly(rows, msg):
    did = _upload(_df())
    _train(did)
    r = _predict(did, rows)
    assert r.status_code == 400 and msg in r.json()["detail"]


def test_predict_requires_training_and_matching_dataset_version():
    did = _upload(_df())
    model_cache.clear()
    assert _predict(did, [{"x1": 1}]).status_code == 409
    _train(did)
    session = store.get(did)
    session.versions.append(session.current.iloc[:300].copy())     # a new dataset version makes the model stale
    r = _predict(did, [{"x1": 1}])
    assert r.status_code == 409 and "Retrain" in r.json()["detail"]
    assert _predict("missing", [{"x1": 1}]).status_code == 404


def test_prediction_does_not_modify_dataset_and_cache_is_bounded():
    did = _upload(_df())
    _train(did)
    before = store.get(did).current.copy()
    _predict(did, [{"x1": 1.0}])
    pd.testing.assert_frame_equal(before, store.get(did).current)
    for i in range(model_cache.MAX_MODELS + 5):
        model_cache.put(f"d{i}", 1, {})
    assert len(model_cache._models) == model_cache.MAX_MODELS


def test_retraining_replaces_the_cached_model():
    did = _upload(_df())
    _train(did)
    _train(did, "regression", "y", ("x1", "x2"), "linear_regression")
    assert model_cache.get(did)["model"]["task"] == "regression"


def test_train_model_without_return_model_keeps_the_original_return_shape():
    out = train_model(_df(), "classification", "label", ["x1", "x2"], "random_forest")
    assert isinstance(out, dict) and {"metrics", "limitations", "predictions"} <= set(out)


# ------------------------------------------------------------------ reports
_REPORT = {"dataset_id": None, "task": "classification", "target": "label", "features": ["x1", "x2", "seg"],
           "model_type": "random_forest"}


def test_html_report_is_deterministic_and_matches_the_training_numbers():
    did = _upload(_df())
    trained = _train(did)
    r = client.post("/api/dataset/ml/report", json={**_REPORT, "dataset_id": did, "format": "html"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert "attachment" in r.headers["content-disposition"]
    assert str(trained["metrics"]["accuracy"]) in r.text and "Confusion matrix" in r.text


def test_xlsx_report_has_expected_sheets():
    did = _upload(_df())
    r = client.post("/api/dataset/ml/report", json={**_REPORT, "dataset_id": did, "format": "xlsx"})
    assert r.status_code == 200 and r.content[:2] == b"PK"
    sheets = pd.ExcelFile(io.BytesIO(r.content)).sheet_names
    assert {"Summary", "Metrics", "Confusion", "Importance", "Predictions"} <= set(sheets)


def test_report_validation_and_html_escaping():
    did = _upload(_df())
    assert client.post("/api/dataset/ml/report", json={**_REPORT, "dataset_id": did, "format": "pdf"}).status_code == 400
    assert client.post("/api/dataset/ml/report", json={**_REPORT, "dataset_id": "missing"}).status_code == 404
    bad = client.post("/api/dataset/ml/report", json={**_REPORT, "dataset_id": did, "target": "nope"})
    assert bad.status_code == 400
    result = train_model(_df(), "classification", "label", ["x1", "x2"], "random_forest")
    assert "<script>" not in ml_report.to_html(result, "<script>alert(1)</script>")


def test_report_does_not_touch_the_prediction_cache_or_dataset():
    did = _upload(_df())
    before = store.get(did).current.copy()
    model_cache.pop(did)
    client.post("/api/dataset/ml/report", json={**_REPORT, "dataset_id": did, "format": "html"})
    assert model_cache.get(did) is None
    pd.testing.assert_frame_equal(before, store.get(did).current)


# ------------------------------------------------------------------ batch C: end-to-end invalidation paths
def test_cleaning_via_api_invalidates_the_model_and_retraining_restores_prediction():
    df = pd.concat([_df(), _df().iloc[:30]], ignore_index=True)      # 30 exact duplicates
    did = _upload(df)
    _train(did)
    assert _predict(did, [{"x1": 1.0}]).status_code == 200
    r = client.post("/api/dataset/apply-action", json={"dataset_id": did, "step": "duplicate_manager",
                                                       "action": "drop_duplicates", "params": {},
                                                       "reason": "qa", "confidence": 0.9})
    assert r.status_code == 200, r.text
    stale = _predict(did, [{"x1": 1.0}])
    assert stale.status_code == 409 and "Retrain" in stale.json()["detail"]
    _train(did)
    assert _predict(did, [{"x1": 1.0}]).status_code == 200


def test_model_trained_on_a_discarded_version_is_not_reused_after_undo_and_a_different_edit():
    """Version numbers get reused after undo; a model must never be matched to different data by number alone."""
    df = pd.concat([_df(), _df().iloc[:30]], ignore_index=True)
    did = _upload(df)
    client.post("/api/dataset/apply-action", json={"dataset_id": did, "step": "duplicate_manager",
                                                   "action": "drop_duplicates", "params": {},
                                                   "reason": "qa", "confidence": 0.9})
    _train(did)                                                       # trained on version 2
    assert _predict(did, [{"x1": 1.0}]).status_code == 200
    assert client.post(f"/api/dataset/{did}/undo").status_code == 200  # back to version 1
    session = store.get(did)
    session.versions.append(session.current.iloc[:200].copy())        # a different "version 2"
    r = _predict(did, [{"x1": 1.0}])
    assert r.status_code == 409 and "Retrain" in r.json()["detail"]


# ------------------------------------------------------------------ v1.1: boolean features
def _bool_df(n=300, seed=9):
    rng = np.random.default_rng(seed)
    x = rng.normal(0, 1, n)
    flag = rng.random(n) < 0.5
    noisy = np.where(rng.random(n) < 0.9, flag, ~flag)               # 10% label noise so 'flag' is not a leak
    return pd.DataFrame({"x": x, "flag": flag, "label": np.where(noisy, "yes", "no"),
                         "y": 2 * x + flag.astype(float) * 5 + rng.normal(0, 0.5, n)})


def test_boolean_feature_trains_and_predicts_consistently_for_every_accepted_spelling():
    outcome, model = train_model(_bool_df(), "classification", "label", ["x", "flag"], "random_forest", return_model=True)
    sch = {f["name"]: f for f in outcome["feature_schema"]}
    assert sch["flag"] == {"name": "flag", "type": "categorical", "options": ["false", "true"]}
    spellings = [True, "true", "TRUE", " True ", 1, "1"]
    out = predict_rows(model, [{"x": 0.0, "flag": v} for v in spellings])
    assert {p["predicted"] for p in out["predictions"]} == {"yes"}
    out = predict_rows(model, [{"x": 0.0, "flag": v} for v in (False, "false", 0, "0")])
    assert {p["predicted"] for p in out["predictions"]} == {"no"}


def test_boolean_feature_with_blanks_nullable_dtype_and_object_dtype():
    base = _bool_df()
    nullable = base.assign(flag=base["flag"].astype("boolean"))
    nullable.loc[:20, "flag"] = pd.NA
    obj = base.assign(flag=base["flag"].astype(object))
    obj.loc[:20, "flag"] = None                                       # what a CSV with blanks becomes
    for frame in (nullable, obj):
        outcome, model = train_model(frame, "classification", "label", ["x", "flag"], "random_forest", return_model=True)
        assert "flag" in model["boolean"]
        assert predict_rows(model, [{"x": 0.0, "flag": ""}])["predictions"][0]["predicted"] in ("yes", "no")  # missing imputed


def test_boolean_feature_works_for_regression_and_invalid_values_are_rejected():
    _, model = train_model(_bool_df(), "regression", "y", ["x", "flag"], "linear_regression", return_model=True)
    hi = predict_rows(model, [{"x": 0.0, "flag": True}])["predictions"][0]["predicted"]
    lo = predict_rows(model, [{"x": 0.0, "flag": False}])["predictions"][0]["predicted"]
    assert hi - lo > 4
    for bad in ("maybe", "2", 2, "yes"):
        with pytest.raises(ValueError, match="true or false"):
            predict_rows(model, [{"x": 0.0, "flag": bad}])


def test_boolean_feature_end_to_end_over_the_api_including_csv_roundtrip():
    did = _upload(_bool_df())                                         # CSV upload turns booleans into pandas bools
    _train(did, features=("x", "flag"))
    r = _predict(did, [{"x": 0.1, "flag": "true"}, {"x": 0.1, "flag": "banana"}])
    assert r.status_code == 400 and "true or false" in r.json()["detail"]
    ok = _predict(did, [{"x": 0.1, "flag": "true"}])
    assert ok.status_code == 200 and ok.json()["predictions"][0]["predicted"] == "yes"


def test_boolean_columns_are_offered_as_feature_candidates():
    from app.engines.ml_engine import recommend_models
    rec = recommend_models(_bool_df())
    assert all("flag" in r["feature_candidates"] for r in rec)


def test_report_reuses_the_cached_evaluation_only_for_identical_settings_and_current_data(monkeypatch):
    import app.routers.ml as ml_router
    did = _upload(_df())
    trained = _train(did)
    calls = []
    real = ml_router.train_model
    monkeypatch.setattr(ml_router, "train_model", lambda *a, **k: calls.append(a) or real(*a, **k))
    body = {**_REPORT, "dataset_id": did, "format": "html"}
    same = client.post("/api/dataset/ml/report", json=body)
    assert same.status_code == 200 and calls == [] and str(trained["metrics"]["accuracy"]) in same.text
    client.post("/api/dataset/ml/report", json={**body, "model_type": "logistic_regression"})        # different settings
    assert len(calls) == 1
    session = store.get(did)
    session.versions.append(session.current.iloc[:300].copy())                                        # data changed
    client.post("/api/dataset/ml/report", json=body)
    assert len(calls) == 2
