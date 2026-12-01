"""ML prediction and report endpoints. Training itself stays in routers/analysis.py (POST /train-model),
which caches the fitted model here via app.core.model_cache."""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from app.core import model_cache
from app.core.rate_limit import limiter
from app.core.session_store import store
from app.engines import ml_report
from app.engines.ml_engine import predict_rows, train_model
from app.models.schemas import MLReportRequest, PredictRequest

router = APIRouter(prefix="/api/dataset", tags=["ml"])


def _session(dataset_id: str):
    session = store.get(dataset_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Dataset not found. Upload a dataset first.")
    return session


@router.post("/ml/report")
@limiter.limit("5/minute")
def ml_report_endpoint(request: Request, req: MLReportRequest):
    """Re-runs the deterministic evaluation and renders it as an HTML or XLSX report. Read-only."""
    if req.format not in ("html", "xlsx"):
        raise HTTPException(status_code=400, detail="format must be 'html' or 'xlsx'.")
    session = _session(req.dataset_id)
    params = (req.task, req.target, tuple(req.features), req.model_type, req.test_size)
    cached = model_cache.get(req.dataset_id)
    if cached and cached.get("result") is not None and cached.get("params") == params \
            and model_cache.is_current(cached, session.version_number, session.current):
        result = cached["result"]          # same data and settings: identical, deterministic evaluation, no retraining
    else:
        try:
            result = train_model(session.current, req.task, req.target, req.features, req.model_type, req.test_size)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    if req.format == "xlsx":
        return Response(ml_report.to_xlsx(result),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": 'attachment; filename="ml_evaluation_report.xlsx"'})
    return Response(ml_report.to_html(result, session.filename), media_type="text/html",
                    headers={"Content-Disposition": 'attachment; filename="ml_evaluation_report.html"'})


@router.post("/ml/predict")
@limiter.limit("30/minute")
def ml_predict(request: Request, req: PredictRequest):
    """Predict new rows with the model last trained on this dataset (valid only for the same dataset version)."""
    session = _session(req.dataset_id)
    cached = model_cache.get(req.dataset_id)
    if cached is None:
        raise HTTPException(status_code=409, detail="No trained model for this dataset. Train a model first.")
    if not model_cache.is_current(cached, session.version_number, session.current):
        raise HTTPException(status_code=409, detail="The dataset changed after training. Retrain before predicting.")
    try:
        return predict_rows(cached["model"], req.rows)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
